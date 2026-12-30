// The view's primary action when a part offers an update: the accent ActionTile is the install
// button itself. It asks for the Mirror password (useUpdates); when root says it may not install
// now, the tile stays in place, plainly disabled, and says why.
import { ActionTile } from '../../components/Tile';

interface Props {
  name: 'ui' | 'os';
  /** "install 0.4.0", or "finish recovery". */
  title: string;
  disabled: boolean;
  /** Why it is disabled, shown in place of the password line. */
  why: string;
  onInstall: () => void;
}

export function InstallTile({ name, title, disabled, why, onInstall }: Props) {
  return (
    <ActionTile
      className={'upd-install upd-install-' + name}
      title={title}
      hint={disabled ? why : 'Asks for the Mirror password'}
      icon="lock"
      disabled={disabled}
      onClick={onInstall}
    />
  );
}
