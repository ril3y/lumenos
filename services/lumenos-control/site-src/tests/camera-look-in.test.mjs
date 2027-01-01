// node --experimental-strip-types --test tests/camera-look-in.test.mjs
// The Look in state machine and its text are pure TypeScript with no imports, so Node runs them
// directly. The server, the timers and the clock are fakes.
import assert from 'node:assert/strict';
import test from 'node:test';
import * as L from '../src/views/camera/lookIn.ts';
import * as T from '../src/views/camera/messages.ts';

const VIEW = '0123456789abcdef0123456789abcdef';
const OK = { status: 200, body: { view: VIEW, lease_s: 6, max_s: 600 } };
const refusal = (error, status = 409) => ({ status, body: { error } });
const settle = () => new Promise((resolve) => setImmediate(resolve));

/** A controller on a fake clock and a scripted server; `calls` lists every request in order. */
function rig({ start = OK, renew = { status: 200, body: { lease_s: 6 } } } = {}) {
  const calls = [];
  const states = [];
  let clock = 0;
  let timers = [];
  const script = { start, renew };
  const add = (fn, ms, repeat) => {
    const timer = { fn, ms, at: clock + ms, repeat };
    timers.push(timer);
    return () => {
      timers = timers.filter((other) => other !== timer);
    };
  };
  const answer = (value) => (typeof value === 'function' ? value() : value);
  const look = L.createLookIn({
    start: async () => {
      calls.push('POST /owner/camera/view');
      return answer(script.start);
    },
    renew: async (view) => {
      calls.push('POST /owner/camera/view/' + view + '/renew');
      return answer(script.renew);
    },
    stop: async (view, keepalive) => {
      calls.push('POST /owner/camera/view/' + view + '/stop' + (keepalive ? ' keepalive' : ''));
      return { status: 200, body: { stopped: true } };
    },
    every: (fn, ms) => add(fn, ms, true),
    after: (fn, ms) => add(fn, ms, false),
    now: () => clock,
    onChange: (state) => states.push(state),
  });
  /** Move the clock on, firing due timers in order and letting each answer land. */
  const advance = async (ms) => {
    const end = clock + ms;
    for (;;) {
      const due = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
      if (!due) break;
      clock = due.at;
      if (due.repeat) due.at += due.ms;
      else timers = timers.filter((other) => other !== due);
      due.fn();
      await settle();
    }
    clock = end;
    await settle();
  };
  const count = (suffix) => calls.filter((call) => call.endsWith(suffix)).length;
  return { look, calls, states, script, advance, count, timers: () => timers.length };
}

async function live(options) {
  const r = rig(options);
  await r.look.start();
  assert.equal(r.look.state().phase, 'live');
  return r;
}

test('start: starting, then live with the stream address and the time left', async () => {
  const r = rig();
  const started = r.look.start();
  assert.equal(r.look.state().phase, 'starting');
  await started;
  assert.deepEqual(r.calls, ['POST /owner/camera/view']);
  assert.deepEqual(r.look.state(), {
    phase: 'live',
    view: VIEW,
    src: '/owner/camera/view/' + VIEW + '/stream',
    left_s: 600,
    max_s: 600,
    reason: '',
    text: '',
    status: 0,
  });
  assert.deepEqual(
    r.states.map((s) => s.phase),
    ['starting', 'live'],
  );
});

test('a second press while starting or live sends nothing more', async () => {
  const r = rig();
  const first = r.look.start();
  await r.look.start();
  await first;
  await r.look.start();
  assert.equal(r.count('/owner/camera/view'), 1);
});

for (const code of [
  'privacy_camera_blocked',
  'camera_sign_not_visible',
  'display_asleep',
  'camera_unavailable',
  'camera_view_busy',
]) {
  test('refusal ' + code + ': ended with its own sentence, no stream, no timers', async () => {
    const r = rig({ start: refusal(code) });
    await r.look.start();
    const state = r.look.state();
    assert.equal(state.phase, 'ended');
    assert.equal(state.reason, code);
    assert.equal(state.src, '');
    assert.equal(r.timers(), 0);
    await r.advance(10000);
    assert.deepEqual(r.calls, ['POST /owner/camera/view']);
    const text = T.endedText(state.reason, state.text, state.max_s);
    assert.notEqual(text, T.endedText('failed'));
    assert.doesNotMatch(text, /[—–_]|camera_/);
  });
}

test('refusal text is the agreed wording', () => {
  assert.match(T.endedText('privacy_camera_blocked'), /turned off in Privacy.*nobody can look in/);
  assert.match(T.endedText('camera_sign_not_visible'), /could not show its sign.*stayed off/);
  // Sleep hours are not a refusal: the screen is woken for the sign. This is only "it never came on".
  assert.equal(
    T.endedText('display_asleep'),
    'The Mirror’s screen did not come on to show its sign, so the camera stayed off. Try again.',
  );
  assert.doesNotMatch(T.endedText('display_asleep'), /Sleep hours|stays off/);
  assert.match(T.endedText('camera_unavailable'), /not answering/);
  assert.match(T.endedText('camera_view_busy'), /already looking in.*few seconds/);
  assert.equal(
    T.endedText('lost'),
    'The view ended. The Mirror stops sending pictures whenever its sign is not on screen.',
  );
  assert.equal(T.endedText('camera_view_gone'), T.endedText('lost'));
  assert.equal(
    T.SIGN_RULE,
    'While you look in, the Mirror shows “Camera is being viewed”. If its screen is off or asleep, it wakes to show the sign. This cannot be turned off.',
  );
  assert.equal(T.STARTING, 'Turning the Mirror’s sign on…');
  // A lit screen shows the sign within about a second; a wait of two means it is being woken.
  assert.equal(T.startingText(0), T.STARTING);
  assert.equal(T.startingText(1999), T.STARTING);
  assert.equal(T.startingText(2000), 'Waking the Mirror’s screen to show its sign…');
  assert.equal(T.startingText(9000), T.WAKING);
  // The Mirror said beforehand that its screen is asleep: the start says so at once.
  assert.equal(T.startingText(0, true), T.WAKING);
  assert.equal(T.startingText(0, false), T.STARTING);
  assert.equal(
    T.ASLEEP_NOTICE,
    'The Mirror’s screen is asleep. Looking in wakes it to show its sign, and it goes back to sleep when you stop.',
  );
  // Only an exact true is "asleep"; anything else (older Mirror, odd reply) shows no notice.
  assert.equal(T.saysAsleep({ display_sleep_hours: true }), true);
  for (const value of [
    {},
    { display_sleep_hours: false },
    { display_sleep_hours: 1 },
    { display_sleep_hours: 'true' },
    { display_awake: false },
    null,
    undefined,
    'x',
    [],
  ])
    assert.equal(T.saysAsleep(value), false);
  assert.equal(T.PICTURE_ALT, 'Live picture from the Mirror’s camera');
  assert.match(T.endedText('time_up', '', 600), /after 10 minutes/);
  assert.equal(T.timeLeftText(582, 600), '9:42 left of 10 minutes');
});

test('a start with no answer, a bad view id or an unknown refusal ends plainly', async () => {
  for (const start of [
    { status: 0, body: null },
    { status: 200, body: { view: '../../owner/state' } },
    { status: 200, body: {} },
    () => {
      throw new Error('offline');
    },
  ]) {
    const r = rig({ start });
    await r.look.start();
    assert.equal(r.look.state().phase, 'ended');
    assert.equal(r.look.state().reason, 'failed');
    assert.equal(r.look.state().src, '');
  }
  const r = rig({ start: { ...refusal('owner_login_required', 401), message: 'Please sign in.' } });
  await r.look.start();
  assert.equal(r.look.state().status, 401);
  assert.equal(T.endedText(r.look.state().reason, r.look.state().text), 'Please sign in.');
});

test('renew goes out every 2 s while live, and the time left counts down', async () => {
  const r = await live();
  await r.advance(1999);
  assert.equal(r.count('/renew'), 0);
  await r.advance(1);
  assert.equal(r.count('/renew'), 1);
  await r.advance(8000);
  assert.equal(r.count('/renew'), 5);
  assert.equal(r.calls.at(-1), 'POST /owner/camera/view/' + VIEW + '/renew');
  assert.equal(r.look.state().left_s, 590);
  assert.equal(r.look.state().phase, 'live');
});

const GENERIC =
  'The view ended. The Mirror stops sending pictures whenever its sign is not on screen.';
const ENDED = {
  max_time: 'Looking in stops by itself after 10 minutes. Look in again to keep watching.',
  privacy_camera_blocked: 'The camera was turned off in Privacy, so the view ended.',
  display_asleep: 'The Mirror could no longer confirm its screen was on, so the view ended.',
  camera_sign_not_visible: 'The Mirror could not keep its sign on screen, so the view ended.',
  camera_unavailable: 'The camera stopped answering, so the view ended.',
  session_ended: 'You were signed out, so the view ended.',
  stopped: 'Looking in was stopped from another place.',
  lease_lapsed: 'This page lost touch with the Mirror for a few seconds, so the view ended.',
  stream_disconnected: 'The live picture stopped reaching this page, so the view ended.',
  stream_stalled: 'The live picture stopped reaching this page, so the view ended.',
  stream_not_attached: 'The live picture stopped reaching this page, so the view ended.',
  shutdown: GENERIC,
  something_new: GENERIC,
};

for (const [reason, sentence] of Object.entries(ENDED)) {
  test('renew 404 with reason ' + reason + ': ended with the true sentence', async () => {
    const r = await live();
    r.script.renew = { status: 404, body: { error: 'camera_view_gone', reason } };
    await r.advance(2000);
    const state = r.look.state();
    assert.equal(state.phase, 'ended');
    assert.equal(state.reason, 'ended:' + reason);
    assert.equal(state.src, '');
    const text = T.endedText(state.reason, state.text, state.max_s);
    assert.equal(text, sentence);
    assert.doesNotMatch(text, /[—–_"']|camera_/);
    assert.equal(r.count('/stop'), 0);
    assert.equal(r.timers(), 0);
  });
}

test('a reason that is not a plain code is not used', async () => {
  for (const reason of [7, null, '', '<b>', 'x'.repeat(41), 'Max Time', { a: 1 }]) {
    const r = await live();
    r.script.renew = { status: 404, body: { error: 'camera_view_gone', reason } };
    await r.advance(2000);
    assert.equal(r.look.state().reason, 'lost');
  }
});

test('the picture breaking off is cleared at once, then the Mirror is asked why', async () => {
  let release;
  const r = await live({ renew: () => new Promise((resolve) => (release = resolve)) });
  r.look.pictureFailed();
  // Before any answer: no picture is left on the page.
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().src, '');
  assert.equal(r.look.state().reason, 'lost');
  assert.equal(r.timers(), 0);
  r.look.pictureFailed();
  await settle();
  release({ status: 404, body: { error: 'camera_view_gone', reason: 'privacy_camera_blocked' } });
  await settle();
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'ended:privacy_camera_blocked');
  assert.equal(r.look.state().max_s, 600);
  assert.equal(r.count('/renew'), 1);
  assert.equal(r.count('/stop'), 0);

  const out = await live({ renew: refusal('owner_login_required', 401) });
  out.look.pictureFailed();
  await settle();
  assert.equal(T.endedText(out.look.state().reason), ENDED.session_ended);

  // Look in again pressed while the answer is on its way: the late answer changes nothing.
  const late = await live({ renew: () => new Promise((resolve) => (release = resolve)) });
  late.look.pictureFailed();
  await settle();
  const old = release;
  await late.look.start();
  old({ status: 404, body: { error: 'camera_view_gone', reason: 'max_time' } });
  await settle();
  assert.equal(late.look.state().phase, 'live');
  assert.equal(late.look.state().reason, '');
});

test('renew 404 camera_view_gone: ended, renewing stops, no stop is sent', async () => {
  const r = await live();
  await r.advance(2000);
  r.script.renew = refusal('camera_view_gone', 404);
  await r.advance(2000);
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'lost');
  assert.equal(r.look.state().src, '');
  const sent = r.calls.length;
  await r.advance(20000);
  assert.equal(r.calls.length, sent);
  assert.equal(r.count('/stop'), 0);
});

test('renew 401 ends the view; three unanswered renews end it and send stop', async () => {
  const gone = await live({ renew: refusal('owner_login_required', 401) });
  await gone.advance(2000);
  assert.equal(gone.look.state().reason, 'ended:session_ended');
  const forbidden = await live({ renew: refusal('csrf_required', 403) });
  await forbidden.advance(2000);
  assert.equal(forbidden.look.state().reason, 'lost');

  const r = await live({ renew: { status: 0, body: null } });
  await r.advance(4000);
  assert.equal(r.look.state().phase, 'live');
  await r.advance(2000);
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'lost');
  assert.equal(r.count('/stop'), 1);

  const flaky = await live({ renew: { status: 0, body: null } });
  await flaky.advance(4000);
  flaky.script.renew = { status: 200, body: { lease_s: 6 } };
  await flaky.advance(2000);
  flaky.script.renew = { status: 0, body: null };
  await flaky.advance(4000);
  assert.equal(flaky.look.state().phase, 'live');
});

test('the picture failing while the Mirror still holds the view ends it and sends stop', async () => {
  const r = await live();
  r.look.pictureFailed();
  await settle();
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'lost');
  assert.equal(r.look.state().src, '');
  assert.equal(r.calls.at(-1), 'POST /owner/camera/view/' + VIEW + '/stop');
  assert.equal(r.count('/renew'), 1);
  assert.equal(r.timers(), 0);
  r.look.pictureFailed();
  await settle();
  assert.equal(r.count('/stop'), 1);
});

test('Stop sends stop, closes the picture and stops renewing', async () => {
  const r = await live();
  await r.advance(2000);
  r.look.stop();
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'stopped');
  assert.equal(r.look.state().src, '');
  await r.advance(10000);
  assert.equal(r.count('/stop'), 1);
  assert.equal(r.count('/renew'), 1);
  await r.look.start();
  assert.equal(r.look.state().phase, 'live');
});

test('leaving (route change, unmount, pagehide) sends a keepalive stop and returns to idle', async () => {
  const r = await live();
  r.look.leave();
  assert.deepEqual(r.look.state(), L.IDLE);
  await r.advance(10000);
  assert.equal(r.calls.at(-1), 'POST /owner/camera/view/' + VIEW + '/stop keepalive');
  assert.equal(r.count('/renew'), 0);
  r.look.leave();
  await settle();
  assert.equal(r.count('keepalive'), 1);
});

test('leaving or cancelling while starting gives the view back as soon as it arrives', async () => {
  for (const act of ['leave', 'stop']) {
    let release;
    const r = rig({ start: () => new Promise((resolve) => (release = resolve)) });
    const started = r.look.start();
    await settle();
    r.look[act]();
    assert.equal(r.look.state().phase, 'idle');
    release(OK);
    await started;
    await settle();
    assert.equal(r.look.state().phase, 'idle');
    assert.equal(r.calls.at(-1), 'POST /owner/camera/view/' + VIEW + '/stop keepalive');
    assert.equal(r.timers(), 0);
  }
});

test('hidden for more than a few seconds stops the view; a short glance away does not', async () => {
  const r = await live();
  r.look.hidden(true);
  await r.advance(3000);
  r.look.hidden(false);
  await r.advance(10000);
  assert.equal(r.look.state().phase, 'live');
  r.look.hidden(true);
  await r.advance(L.HIDDEN_MS);
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'hidden');
  assert.equal(r.look.state().src, '');
  assert.equal(r.calls.at(-1), 'POST /owner/camera/view/' + VIEW + '/stop keepalive');
});

test('the view stops by itself when its time is up', async () => {
  const r = await live({ start: { status: 200, body: { view: VIEW, lease_s: 6, max_s: 10 } } });
  await r.advance(9000);
  assert.equal(r.look.state().left_s, 1);
  await r.advance(1000);
  assert.equal(r.look.state().phase, 'ended');
  assert.equal(r.look.state().reason, 'time_up');
  assert.equal(r.count('/stop'), 1);
});

test('hidden entirely unless the Mirror reports the capability as true', () => {
  assert.equal(L.canLookIn({ camera_view: true }), true);
  for (const capabilities of [
    undefined,
    null,
    {},
    { camera_view: false },
    { camera_view: 'true' },
    { camera_view: 1 },
  ])
    assert.equal(L.canLookIn(capabilities), false);
});
