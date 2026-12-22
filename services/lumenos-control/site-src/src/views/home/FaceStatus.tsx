// The display heartbeat dot. `connected` is the renderer's software heartbeat, not proof the
// glass is awake or that anyone sees it.
export function FaceStatus({ connected }: { connected: boolean }) {
  return (
    <p className="face-state" id="face-state" data-live={String(connected)}>
      <i></i>
      <span>{connected ? 'Mirror display connected' : 'Mirror display not reporting'}</span>
    </p>
  );
}
