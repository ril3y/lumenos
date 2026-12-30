// A Home status tile that is itself the link to its view. Status only: no controls inside.
import type { ReactNode } from 'react';
import { Icon } from '../../components/Icon';

interface Props {
  href: string;
  title: string;
  /** The one line that answers "how is it?"; left out while nothing is known. */
  value?: string;
  tone?: 'live' | 'danger' | 'quiet';
  children?: ReactNode;
}

export function HomeTile({ href, title, value, tone, children }: Props) {
  return (
    <a className="tile home-tile" href={href}>
      <span className="home-tile-head">
        <span className="tile-title">{title}</span>
        <Icon name="next" />
      </span>
      {value ? (
        <span className="home-value" data-tone={tone}>
          {value}
        </span>
      ) : null}
      {children}
    </a>
  );
}
