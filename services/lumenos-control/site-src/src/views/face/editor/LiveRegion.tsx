// Screen-reader announcements ("Undone", a box's new position…). A fresh text node per
// announcement, so the same words are announced again.
import { useFaceEditor } from './useFaceEditor';

export function LiveRegion() {
  const { announcement } = useFaceEditor();
  return (
    <p className="fe-sr" aria-live="polite">
      <span key={announcement.seq}>{announcement.text}</span>
    </p>
  );
}
