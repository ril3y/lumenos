# Display regions v2 — implementation contract

Direction from Riley, 2026-12-21. Implemented in the next coordinated core/renderer build; the installed version
remains unchanged until owner-approved deployment.

## One foreground, separate toasts

Header keeps the clock/weather. Normal Main is the image-owned middle field
x60–1020, y440–1440. Footer keeps forecast/tides at y1440–1860. A normal card is
unboxed, content-sized within Main; it never displaces the ambient Footer/Header.

Choose **newest wins, with retirement**, rather than queue/rotation: accepting a
new foreground message retires the previous foreground. Clearing/expiring the new
one never brings back an old answer or private summary. Paging within one message
is separate and can follow the reviewed renderer cadence. Toasts have their own
lane, at most three, oldest retired on overflow; they do not replace foreground.
The renderer reserves a non-overlapping top-right toast lane at x470–1020,
y460–700 on the physical canvas; at larger type scales fewer than three notices
may fit, so the oldest retires before the lane overflows. It may reduce Main space
while active, but never mask clock/weather or system indicators. TTL remains
authoritative across paging, scale, font readiness and geometry.

## Compatible request names, explicit effective layout

Keep /v1/show and the typed Display v1 envelope. Keep placements toast/card/stage.
Accept half as a deprecated compatibility alias for card, and normalize the accepted
response/frame to placement:card. No agent coordinates, new HTML or custom styles.
size and the four owner scales stay unchanged; paginate/clamp, never shrink text.

stage is a foreground view/app: it uses Main+Footer while Header becomes a compact
image-owned strip with clock/weather. System privacy/action indicators are above
both, never hidden. Strip geometry derives from scale and the brief, not agent
input. Entering stage retires the old foreground; a newer card/stage replaces it.
To add a noninterrupting notice during stage, send a toast. Exiting stage returns
ambient Footer and an empty Main, not the retired foreground.

priority cannot pin an old Main against a newer request. It may order the toast
lane, but does not grant stage authority or supersede system alerts. Existing
cards:write currently permits stage; any later native-app sensitive tier is a
separate versioned permission decision, not silently implied by this layout work.
Assets/native video/audio remain unavailable until their own capability is qualified.
A future native player must honor the strip/indicator rectangle and retire with
its foreground; an unrestricted fullscreen hardware plane is not this contract.

## Server and renderer implementation seam

The core retires the old foreground atomically with acceptance/audit and
publish a single authoritative foreground, rather than relying on delayed kiosk
cleanup. Foreground replacement is owner-defined display policy, not an agent
DELETE permission over another publisher. Caller clear remains own-namespace only.
Idempotent retries do not steal the slot again or refresh expiry. Readiness/state
can advertise layout:regions-v2 only when the matching renderer is installed;
placement list is toast/card/stage with half named as an accepted alias in docs.

Update the schema/normalizer, acceptance response, MCP description, skill, OpenAPI
and tests together when implementing this policy. Until that release, public docs
continue describing the current layout. No HTTP version bump is needed for the
unchanged typed envelope; the effective-layout capability makes the semantic change
visible. If the image cannot attest a matching renderer, do not advertise it.

## Required behavior tests

- Main A -> B -> clear/expire B leaves Main empty; A never resurfaces, including
  across another publisher, delayed polling, reconnect or scale changes.
- Retried A request after B is idempotent and cannot reclaim foreground.
- Main and stage replace each other; Header remains visible/compacted as appropriate,
  Footer hidden only for stage; system indicators remain above all content.
- Toasts keep a separate three-entry bound and cannot displace Header or foreground.
- half normalizes to card; no stack/eviction geometry remains in Main.
- All scales and maximum content: valid bounds, no overlap, visible bounded pager,
  real keyboard dismissal, monotonic TTL, font-ready measurement.

This contract is implemented offline with core, schema, renderer and browser
regressions. No device action has been performed by code-lulu.
