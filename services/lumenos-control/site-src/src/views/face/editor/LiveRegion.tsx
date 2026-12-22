// Screen-reader announcements ("Undone", a box's new position…). A fresh text node per
// announcement, so the same words are announced again.
import { useFaceEditor } from './useFaceEditor';

export function LiveRegion() {
  const { live } = useFaceEditor();
  return (
    <p className="fe-sr" aria-live="polite">
      <span key={live.seq}>{live.text}</span>
    </p>
  );
}
