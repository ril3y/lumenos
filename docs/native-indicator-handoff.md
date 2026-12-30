# Native indicator proof and paint barrier

This component supplies the control-side state machine, epoch negotiation and deterministic platform
atlas for native stage playback. It does **not** enable stage admission: the credentialled custody
actor, manager authority/restoration provider and hardware qualification must be integrated first.
The existing software glyph and its legacy ACK remain supported.

Native support defaults to disabled. Enabling the internal provider first enters `reconciling`,
including after a control restart; plain DOM ACKs cannot grant microphone leases there. Only the
trusted custodian's fresh boot/generation-bound idle, latch-clear and compositor observations may
reconcile it. These are internal facts, not an owner JSON operation. No such provider is wired here.
The owner voice status exposes reconciling, restoring and quarantined phases and their reason.

`native_ownership.py` is a pure monotonic-clock state machine owned by `Indicator`. Its cycle is
software → entering → native → retiring → restoring → software, with quarantine for uncertainty.
An ownership binding is boot, control_generation, own_epoch, run and manager instance. Late replies
for a prior binding neither stop nor confirm a new one. `own_epoch` is fixed through restoration;
the unrelated `paint_epoch` changes when restoration starts.

The kiosk feed advertises `ack.epoch: true` and carries `display.paint_epoch`. A renderer echoes that
32-hex epoch only after a fresh double animation-frame paint, including an epoch-only change. New UI
on old control omits the field; old UI on new control keeps software indication working and cannot
authorize native takeover. The private Unix listener and kiosk proxy validate the optional field.
An idle negotiated renderer needs a 1-second epoch heartbeat so a takeover can use a fresh receipt.

Internal custody calls:

- `Indicator.begin_native(run, instance, protected=...)` requires fresh epoch support, awake display
  and no protected surface. It creates the per-cycle binding and returns the held indicator kind/seq.
  This method is never an owner/app JSON operation.
- `Indicator.native_receipt(binding, receipt)` consumes the manager's exact last_presented snapshot.
  It checks binding, monotonic counters, current kind/seq and actual presentation timestamp age ≤0.5s.
  Repeated snapshots do not refresh proof, queued older tags do not prove a new kind, and late frames
  cannot revive expired proof. First proof has a terminal 2-second startup allowance.
- `Indicator.native.take_effects()` returns bounded overlay/stop snapshots. A custody actor dispatches
  them outside the Indicator state step, then rechecks the binding before applying any response. Stop
  drops queued overlays and has priority. No manager RPC occurs inside the Indicator state machine.
- `Indicator.native_retired(binding, children_reaped=..., inputs_closed=..., native_retired=...,
  cog_active=...)` requires trusted positive evidence for every item. These parameters are internal
  facts verified by the actor, never client-supplied booleans. It issues the new paint epoch; only its
  fresh matching DOM ACK completes restoration. A naturally ending video also revokes old capture
  grants during this barrier. A reused epoch or uncertainty quarantines.

Native proof loss revokes microphone leases and queues fenced stop in the same step. The existing
server expiry +3.5-second glyph hold is preserved while revoked consumers stop; restoring DOM proof
does not revive their old grants. The voice modal preempts native playback before its DOM ACK may
count. Native card ACKs cannot replace presentation proof. Ownership state and uncertainty are
exposed in owner indicator status without transcript text.

The remaining custody integration must explicitly preempt for clock rings as well as voice, poll
manager proof with the contract's bounded deadlines, check Cog active independently of process-alive
or a player claim, and dispatch stops on invalidation/control shutdown. On control restart it MUST
reconcile the manager's active latch/native ownership before granting microphone capture; a newly
constructed software-state object is not evidence that no native surface survived. No provider may
be enabled using a `ready` flag or a local opaque object as cross-process authentication.

`image/prepare-indicator-atlas.py` draws three premultiplied BGRA 1080×84 planes (none, mic-listening,
mic-recording). The icon capsule/arc/stem follows the UI's platform mic, with a fixed opaque dark plate
and light outline; recording fills the capsule in the accent colour. Native v1 intentionally has no
app-controlled text or dynamic wake phrase. All pixels lie inside the padded bottom protected band.
The output and its exact SHA256/size metadata live under `/usr/share/lumenos/gc520`; all three image
construction paths regenerate them from integer-only geometry. `build/locks/indicator-atlas.json`
commits the golden byte hash; generation and image-profile checks independently require it, rather
than trusting metadata generated alongside the pixels. This is new artwork/geometry requiring on-glass
qualification with the new OVER path; deterministic host pixel checks are not that qualification.

Tests cover legacy indication, wrong/withdrawn epoch, stale/future/malformed native proof, first-frame
timeout, queued old tags, late run-A events, stop backpressure, voice preemption, natural EOS, held
glyph timing, fresh restoration and uncertain retirement. Atlas tests check geometry, premultiplication,
distinct states, deterministic pins and refusal of symlinked output. Activation stays fail-closed until
the remaining integration and target checks pass.
