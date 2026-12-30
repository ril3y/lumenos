"""Native display proof state. Pure clock-injected state; no device or IPC calls.

Only the control Indicator owns this object. Effects are snapshots for its custody actor to
dispatch outside the Indicator's state step; neither renderer ACKs nor apps call begin/retired.
Production stage admission remains disabled until that credentialled actor is wired.
"""
import math
import re
import secrets
import time

HEX32 = re.compile(r'[0-9a-f]{32}\Z')
INSTANCE = re.compile(r'[0-9a-f]{16}\Z')
RUN = re.compile(r'app-[0-9a-f]{32}\Z')
BOOT = re.compile(r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\Z')
BINDING = {'boot', 'control_generation', 'own_epoch', 'run', 'instance'}
RECEIPT = {'run', 'instance', 'own_epoch', 'pseq', 'pts_ns', 'ind_seq', 'state'}
STATES = ('none', 'mic-listening', 'mic-recording')
MAX_INT = 2 ** 53 - 1
FRESH_S = 0.5
DOM_FRESH_S = 2.0
START_S = 2.0
QUARANTINE_S = 10.0


class OwnershipError(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise OwnershipError(code)


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def binding_valid(value):
    return (type(value) is dict and set(value) == BINDING
            and type(value['boot']) is str and BOOT.fullmatch(value['boot']) is not None
            and all(type(value[k]) is str and HEX32.fullmatch(value[k]) is not None
                    for k in ('control_generation', 'own_epoch'))
            and type(value['run']) is str and RUN.fullmatch(value['run']) is not None
            and type(value['instance']) is str and INSTANCE.fullmatch(value['instance']) is not None)


class NativeOwnership:
    def __init__(self, *, boot, generation, clock=time.monotonic, epoch=lambda: secrets.token_hex(16), enabled=False):
        self.boot, self.generation, self.clock, self.epoch = boot, generation, clock, epoch
        self.enabled = enabled is True
        self.phase = 'reconciling' if self.enabled else 'software'
        self.paint_epoch = self._epoch()
        self.dom_at = -math.inf
        self.binding = None
        self.started = self.stopped = None
        self.restoring_at = None
        self.last = None
        self.seen = None
        self.ind_seq, self.state = 0, 'none'
        self.reason = 'native_owner_unconfirmed' if self.enabled else None
        self.effects = []
        self.loss = False

    def require_reconciliation(self):
        """A negative authority transition, before enabling a native custody provider.

        A new control process cannot infer software ownership from its empty memory.
        The privileged actor must obtain fresh independent observations before reconcile.
        """
        self.enabled = True
        if self.phase in ('entering', 'native'):
            self.stop('native_reconcile_required')
        if self.phase == 'software':
            self.phase, self.reason, self.loss = 'reconciling', 'native_owner_unconfirmed', True
            self.dom_at = -math.inf

    def reconcile_software(self, proof):
        """Internal actor facts, never public JSON or a local type standing in for IPC auth."""
        keys = {'boot', 'control_generation', 'manager_instance', 'manager_idle',
                'latch_clear', 'cog_active', 'observed_ns'}
        require(self.enabled and self.phase in ('reconciling', 'quarantined'), 'native_not_reconciling')
        require(type(proof) is dict and set(proof) == keys
                and type(self.boot) is str and BOOT.fullmatch(self.boot) is not None
                and type(self.generation) is str and HEX32.fullmatch(self.generation) is not None
                and proof['boot'] == self.boot and proof['control_generation'] == self.generation
                and type(proof['manager_instance']) is str and INSTANCE.fullmatch(proof['manager_instance']) is not None
                and all(proof[k] is True for k in ('manager_idle', 'latch_clear', 'cog_active'))
                and integer(proof['observed_ns'], 1, 2 ** 63 - 1)
                and 0 <= self.clock() - proof['observed_ns'] / 1_000_000_000 <= FRESH_S,
                'native_reconciliation_unproven')
        self.dom_at, self.last, self.seen = -math.inf, None, None
        self.reason, self.effects, self.loss = None, [], True
        if self.binding is not None:
            self._restoring()
        else:
            self.phase = 'software'  # Positively idle/current Cog: old UI may still use legacy ACKs.
        return True

    def _epoch(self):
        value = self.epoch()
        require(type(value) is str and HEX32.fullmatch(value) is not None, 'native_epoch_invalid')
        return value

    def _matches(self, binding):
        return binding_valid(binding) and self.binding is not None and binding == self.binding

    def set_indicator(self, seq, state):
        require(integer(seq, 0, MAX_INT) and state in STATES, 'native_indicator_invalid')
        changed = (seq, state) != (self.ind_seq, self.state)
        self.ind_seq, self.state = seq, state
        if changed and self.phase in ('entering', 'native'):
            if len(self.effects) >= 16:
                self.stop('native_overlay_backpressure')
                return
            self.effects.append({'op': 'overlay', 'binding': dict(self.binding),
                                 'ind_seq': seq, 'state': state})

    def observe_dom(self, epoch, *, applied=True):
        # A missing/withdrawn epoch removes takeover capability but legacy software ACKs still
        # work in the Indicator. Only a new exact painted epoch may leave restoring.
        if epoch != self.paint_epoch:
            self.dom_at = -math.inf
            if self.phase in ('entering', 'native'):
                self.stop('native_epoch_withdrawn')
            return False
        if self.phase not in ('software', 'restoring'):
            return False
        if applied is not True:
            self.dom_at = -math.inf
            return False
        self.dom_at = self.clock()
        if self.phase == 'restoring':
            self.phase = 'software'
            self.reason = None
            self.binding = self.last = None
            self.seen = None
            self.started = self.stopped = None
            self.restoring_at = None
        return True

    def can_begin(self):
        return (self.enabled and self.phase == 'software' and 0 <= self.clock() - self.dom_at <= DOM_FRESH_S
                and type(self.boot) is str and BOOT.fullmatch(self.boot) is not None
                and type(self.generation) is str and HEX32.fullmatch(self.generation) is not None)

    def begin(self, binding):
        require(self.can_begin(), 'native_epoch_unconfirmed')
        require(binding_valid(binding) and binding['boot'] == self.boot
                and binding['control_generation'] == self.generation, 'native_binding_invalid')
        self.binding = dict(binding)
        self.effects = []  # Prior cycle is already retired; never dispatch its queued overlay now.
        self.phase, self.reason, self.loss = 'entering', None, False
        self.started, self.stopped, self.last, self.seen = self.clock(), None, None, None
        self.dom_at = -math.inf
        return {'own_epoch': binding['own_epoch'], 'ind_seq': self.ind_seq, 'state': self.state}

    def stop(self, reason):
        if self.phase not in ('entering', 'native'):
            return False
        self.phase, self.reason, self.stopped = 'retiring', reason, self.clock()
        self.loss = True
        self.effects = [e for e in self.effects if e.get('binding') != self.binding]
        self.effects.append({'op': 'stop', 'binding': dict(self.binding), 'reason': reason})
        return True

    def receipt(self, binding, value):
        # Late replies for another run must never change or stop the current run.
        if not self._matches(binding):
            return False
        if self.phase not in ('entering', 'native'):
            return False
        now = self.clock()
        if self.phase == 'entering' and now - self.started >= START_S:
            self.stop('native_start_timeout')
            return False
        if self.phase == 'native' and now - self.last['pts_ns'] / 1_000_000_000 > FRESH_S:
            self.stop('native_proof_lost')
            return False
        valid = (type(value) is dict and set(value) == RECEIPT
                 and all(value[k] == binding[k] for k in ('run', 'instance', 'own_epoch'))
                 and integer(value['pseq'], 1, MAX_INT)
                 and integer(value['pts_ns'], 1, 2 ** 63 - 1)
                 and integer(value['ind_seq'], 0, MAX_INT) and value['state'] in STATES)
        if not valid:
            self.stop('native_receipt_invalid')
            return False
        if self.seen and (value['pseq'] <= self.seen['pseq'] or value['pts_ns'] <= self.seen['pts_ns']):
            # Repeated status snapshots are not new proof; do not refresh their timestamp.
            if value == self.seen:
                return self.visible()
            self.stop('native_receipt_nonmonotonic')
            return False
        age = self.clock() - value['pts_ns'] / 1_000_000_000
        if not 0 <= age <= FRESH_S:
            self.stop('native_receipt_stale')
            return False
        self.seen = dict(value)
        # An old queued buffer may still be presented after a kind change. It is never
        # current-state proof and cannot keep a native grant alive by its newer timestamp.
        if value['ind_seq'] < self.ind_seq:
            return False
        if value['ind_seq'] != self.ind_seq or value['state'] != self.state:
            self.stop('native_receipt_tag_invalid')
            return False
        self.last = dict(value)
        self.phase = 'native'
        return self.visible()

    def visible(self):
        return bool(self.phase == 'native' and self.last
                    and 0 <= self.clock() - self.last['pts_ns'] / 1_000_000_000 <= FRESH_S
                    and self.last['ind_seq'] == self.ind_seq and self.last['state'] == self.state)

    def tick(self):
        now = self.clock()
        if self.phase == 'entering' and now - self.started >= START_S:
            self.stop('native_start_timeout')
        elif self.phase == 'native' and now - self.last['pts_ns'] / 1_000_000_000 > FRESH_S:
            self.stop('native_proof_lost')
        if self.phase == 'retiring' and now - self.stopped >= QUARANTINE_S:
            self.phase, self.reason = 'quarantined', 'native_retirement_uncertain'
        if self.phase == 'restoring' and now - self.restoring_at >= QUARANTINE_S:
            self.phase, self.reason = 'quarantined', 'native_restore_timeout'
        loss, self.loss = self.loss, False
        return loss

    def retired(self, binding, *, children_reaped, inputs_closed, native_retired, cog_active):
        if not self._matches(binding):
            return False
        if self.phase == 'quarantined':
            return False
        if self.phase in ('restoring', 'software'):
            return False
        if self.phase == 'retiring' and self.clock() - self.stopped >= QUARANTINE_S:
            self.phase, self.reason = 'quarantined', 'native_retirement_uncertain'
            return False
        require(self.phase in ('entering', 'native', 'retiring'), 'native_not_retiring')
        require(all(v is True for v in (children_reaped, inputs_closed, native_retired, cog_active)),
                'native_retirement_unproven')
        self.effects = []
        self._restoring()
        return True

    def _restoring(self):
        previous = self.paint_epoch
        next_epoch = self._epoch()
        if next_epoch == previous:
            self.phase, self.reason, self.loss = 'quarantined', 'native_epoch_reused', True
            raise OwnershipError('native_epoch_reused')
        self.phase, self.reason, self.loss = 'restoring', 'native_waiting_for_paint', True
        self.restoring_at = self.clock()
        self.paint_epoch = next_epoch
        self.dom_at, self.last, self.seen = -math.inf, None, None

    def take_effects(self):
        effects, self.effects = self.effects, []
        return effects

    def snapshot(self):
        return {'phase': self.phase, 'paint_epoch': self.paint_epoch,
                'native_enabled': self.enabled,
                'binding': dict(self.binding) if self.binding else None, 'reason': self.reason,
                'last_presented': dict(self.last) if self.last else None,
                'takeover_supported': self.can_begin()}
