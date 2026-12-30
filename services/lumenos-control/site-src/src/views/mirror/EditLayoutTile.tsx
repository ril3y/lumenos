// The Mirror page's primary action: open the full layout editor (#mirror/edit).
import { ActionTile } from '../../components/Tile';

export function EditLayoutTile() {
  return (
    <ActionTile
      className="edit-layout"
      href="#mirror/edit"
      icon="edit"
      title="edit layout"
      hint="Opens the layout editor"
    />
  );
}
