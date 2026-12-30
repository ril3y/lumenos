// Flat live tiles. A Tile groups settings under a lowercase light title; an ActionTile is a view's
// primary action, accent-filled, and is itself the link (href) or button (onClick).
import type { ReactNode } from 'react';
import { Icon, type IconName } from './Icon';

interface TileProps {
  title: string;
  /** id for the title, so the tile's region can be named by it. */
  titleId?: string;
  className?: string;
  children?: ReactNode;
}

export function Tile({ title, titleId, className, children }: TileProps) {
  return (
    <section className={className ? 'tile ' + className : 'tile'} aria-labelledby={titleId}>
      <h3 id={titleId} className="tile-title">
        {title}
      </h3>
      {children}
    </section>
  );
}

interface ActionTileProps {
  title: string;
  /** One line under the title saying what happens. */
  hint?: string;
  icon?: IconName;
  className?: string;
  href?: string;
  onClick?: () => void;
  disabled?: boolean;
}

export function ActionTile({
  title,
  hint,
  icon,
  className,
  href,
  onClick,
  disabled,
}: ActionTileProps) {
  const classes = className ? 'tile tile-action ' + className : 'tile tile-action';
  const body = (
    <>
      {icon ? <Icon name={icon} /> : null}
      <span className="tile-title">{title}</span>
      {hint ? <span className="tile-hint">{hint}</span> : null}
    </>
  );
  if (href !== undefined) {
    return (
      <a className={classes} href={href} onClick={onClick}>
        {body}
      </a>
    );
  }
  return (
    <button type="button" className={classes} onClick={onClick} disabled={disabled}>
      {body}
    </button>
  );
}
