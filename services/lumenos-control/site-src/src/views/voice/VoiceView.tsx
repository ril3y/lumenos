// Voice: the "Hey Lumen" wake word. On/off (password to turn on), the agent it talks to, and
// timing. The microphone master in Camera & microphone must allow it first. Two tiles: its state
// and its settings (a two-column form on laptops, scrolling inside its tile if it must).
import { useRef, useState, type FormEvent } from 'react';
import { useSessionEnd } from '../../hooks/useSessionEnd';
import { Chip } from '../../components/Chip';
import { Tile } from '../../components/Tile';
import { ViewIntro } from '../../components/ViewIntro';
import { ViewSection } from '../../shell/ViewSection';
import { STATE_TEXT, resultText, voiceMayBeOn } from './messages';
import type { VoiceState } from './types';
import { useVoice, type VoiceEnable } from './useVoice';

export function VoiceView() {
  const { value, generation, locked, refreshLocked, unchecked, result, read, enable, disable } =
    useVoice();
  return (
    <ViewSection aria-label="Voice" aria-busy={locked || undefined} className="fit voice-view">
      <h2 className="view-name">Voice</h2>
      <ViewIntro
        actions={
          <button
            type="button"
            className="secondary"
            disabled={refreshLocked}
            onClick={() => void read()}
          >
            Refresh voice status
          </button>
        }
      >
        Say “Hey Lumen” and ask. The Mirror shows a listening card, sends what you said to your
        agent, and the agent answers on the Mirror.
      </ViewIntro>
      <p className="view-result voice-result" role="status" data-tone={result.tone}>
        {result.text}
      </p>
      {value ? (
        <VoiceForm
          key={generation}
          value={value}
          locked={locked}
          unchecked={unchecked}
          onEnable={(body) => void enable(body)}
          onDisable={() => void disable()}
        />
      ) : (
        <p className="view-result" role="status">
          Checking voice status…
        </p>
      )}
    </ViewSection>
  );
}

interface FormProps {
  value: VoiceState;
  locked: boolean;
  unchecked: boolean;
  onEnable: (body: VoiceEnable) => void;
  onDisable: () => void;
}

function VoiceForm({ value, locked, unchecked, onEnable, onDisable }: FormProps) {
  const [threshold, setThreshold] = useState(value.settings.threshold);
  // A half-typed agent token is a credential: it does not outlive the session.
  const tokenField = useRef<HTMLInputElement>(null);
  useSessionEnd(() => {
    if (tokenField.current) tokenField.current.value = '';
  });
  const blocked = !value.microphone_allowed;
  const configurationFailed = value.runtime_check?.reason === 'configuration-invalid';
  const runtimeFailed = value.runtime_check?.state === 'failed' && !configurationFailed;
  const needsStop = voiceMayBeOn(value);
  const [tLow, tHigh] = value.limits.threshold;
  const [sLow, sHigh] = value.limits.start_timeout_s;
  const [pLow, pHigh] = value.limits.silence_ms;

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const fields = event.currentTarget.elements;
    const text = (name: string) => (fields.namedItem(name) as HTMLInputElement).value.trim();
    const checked = (name: string) =>
      (fields.namedItem(name) as HTMLInputElement | null)?.checked === true;
    const body: VoiceEnable = {
      settings: {
        threshold,
        bridge_url: text('bridge_url') || null,
        start_timeout_s: Number(text('start_timeout_s')),
        silence_ms: Math.round(Number(text('silence_ms'))),
      },
    };
    const token = text('token');
    if (token) body.token = token;
    else if (checked('clear_token')) body.clear_token = true;
    onEnable(body);
  };

  return (
    <div className="voice-grid">
      <article className="tile voice-card voice-status" data-state={value.state}>
        <h3 className="tile-title">hey lumen</h3>
        <p className="voice-state">
          <Chip state={unchecked ? 'unknown' : value.state}>
            {unchecked
              ? 'Not checked'
              : value.state === 'off' && value.service.active === 'failed'
                ? 'Off · last start failed'
                : value.state === 'off' && value.enabled
                  ? 'Stopped · enabled at startup'
                  : STATE_TEXT[value.state]}
          </Chip>
        </p>
        <p className="hint">
          {unchecked ? 'Refresh to check the current voice state.' : resultText(value)}
        </p>
        {value.state === 'paused' ? (
          <p className="voice-warning">
            {value.pause_reason === 'microphone_blocked'
              ? 'Hey Lumen is paused because microphone access is blocked.'
              : value.pause_reason === 'native_display_unconfirmed'
                ? 'The Mirror has not confirmed that its face and microphone sign are visible after playback. Microphone capture stays paused until display recovery is confirmed.'
                : 'Hey Lumen is paused because the display is asleep or is not reporting that it is lit. It only listens while the display is confirmed lit; saying the wake word does not wake a dark screen.'}
          </p>
        ) : null}
        {value.display_owner?.phase === 'quarantined' ? (
          <p className="voice-warning">
            Playback could not confirm a safe return to the Mirror face. Restart the Mirror if this
            does not clear.
          </p>
        ) : null}
        {value.state === 'starting' && !value.renderer_ack_fresh ? (
          <p className="hint">
            The Mirror face is not confirming the microphone sign, so the wake word waits. Check
            that the Mirror is showing its face.
          </p>
        ) : null}
        {value.config_error || configurationFailed ? (
          <p className="voice-warning">
            The saved wake word settings are invalid. Save them again.
          </p>
        ) : null}
        {blocked ? (
          <p className="voice-warning">
            The microphone is blocked. <a href="#privacy">Allow it in Camera & microphone</a> to use
            Hey Lumen.
          </p>
        ) : null}
        {runtimeFailed ? (
          <p className="voice-warning" role="alert">
            Voice unavailable on this build: the runtime failed its self-check
            {value.runtime_check?.reason === 'illegal-instruction' ? ' (illegal instruction)' : ''}.
            Your settings and token remain saved. <a href="#updates">Check for software updates</a>,
            or ask the administrator to check the installed voice component. This page cannot repair
            or re-check the runtime.
          </p>
        ) : null}
        {value.state === 'error' && !runtimeFailed && !configurationFailed ? (
          <p className="voice-warning">
            {needsStop
              ? 'Hey Lumen is not running correctly. Use Stop Hey Lumen, then check Services before trying again.'
              : 'Hey Lumen is off. The last start failed. Check Services before trying again.'}
          </p>
        ) : null}
        {needsStop ? (
          <div className="voice-actions">
            <button type="button" className="secondary" disabled={locked} onClick={onDisable}>
              {value.state === 'error' || !value.enabled
                ? 'Stop Hey Lumen'
                : value.state === 'off'
                  ? 'Disable automatic start'
                  : 'Turn off'}
            </button>
          </div>
        ) : (
          <p className="hint">
            {runtimeFailed
              ? 'Hey Lumen is off until its runtime is repaired.'
              : value.service.active === 'failed'
                ? 'Hey Lumen is off. Its last start failed; your settings are kept below.'
                : 'Hey Lumen is off. Enter its settings below to turn it on.'}
          </p>
        )}
        <p className="hint voice-privacy">
          Speech is sent to this agent only after the wake word, while the Mirror shows the
          listening card. Nothing you say is stored on the Mirror.
        </p>
      </article>
      <Tile title="Settings" titleId="voice-settings-title" className="voice-card voice-settings">
        <form
          className="voice-form tile-scroll"
          onSubmit={onSubmit}
          aria-label="Hey Lumen settings"
        >
          <label className="field voice-threshold">
            Sensitivity threshold: {threshold.toFixed(2)}
            <input
              name="threshold"
              type="range"
              min={tLow}
              max={tHigh}
              step="0.05"
              value={threshold}
              onChange={(e) => setThreshold(Number(e.currentTarget.value))}
            />
            <small className="hint">
              Lower wakes more easily (and by mistake more often). Default{' '}
              {value.defaults.threshold}.
            </small>
          </label>
          <label className="field">
            Agent address (voice bridge)
            <input
              name="bridge_url"
              type="url"
              maxLength={256}
              required
              placeholder="http://192.168.1.20:8765/voice"
              defaultValue={value.settings.bridge_url ?? ''}
            />
            <small className="hint">
              https:// to an IP address, or http:// to an IP address on your home network.
            </small>
          </label>
          <div className="voice-token">
            <label className="field">
              Agent token
              <input
                ref={tokenField}
                name="token"
                type="password"
                autoComplete="off"
                maxLength={512}
                placeholder={value.token_set ? 'Stored — leave blank to keep it' : 'Optional'}
              />
              <small className="hint">
                Stored on the Mirror as a credential. It is never shown again.
              </small>
            </label>
            {value.token_set ? (
              <label className="check">
                <input type="checkbox" name="clear_token" />
                <span>
                  <b>Remove the stored token</b>
                </span>
              </label>
            ) : null}
          </div>
          <div className="pair voice-timing">
            <label className="field">
              Wait for speech (seconds)
              <input
                name="start_timeout_s"
                type="number"
                min={sLow}
                max={sHigh}
                step="0.5"
                required
                defaultValue={value.settings.start_timeout_s}
              />
              <small className="hint">How long after “Hey Lumen” it waits for you to start.</small>
            </label>
            <label className="field">
              End-of-speech pause (ms)
              <input
                name="silence_ms"
                type="number"
                min={pLow}
                max={pHigh}
                step="100"
                required
                defaultValue={value.settings.silence_ms}
              />
              <small className="hint">This much quiet ends your request.</small>
            </label>
          </div>
          <div className="voice-actions">
            <button className="primary" disabled={locked || blocked || runtimeFailed}>
              {needsStop ? 'Save and restart' : 'Turn on Hey Lumen'}
            </button>
          </div>
        </form>
      </Tile>
    </div>
  );
}
