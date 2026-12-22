// The left rail (a top bar with scrolling tabs on phones; see owner.css).
import type { MouseEvent } from 'react';
import { Icon } from '../components/Icon';
import { useSession } from '../hooks/useSession';
import { VIEWS } from '../views/registry';
import type { ViewId } from './routes';

interface Props {
  current: ViewId;
  onNavigate: (view: ViewId) => void;
  /** Ref callback for each section link (the shell scrolls the shown one into view). */
  registerLink: (view: ViewId, link: HTMLAnchorElement | null) => void;
}

export function Rail({ current, onNavigate, registerLink }: Props) {
  const { logout } = useSession();

  const onClick = (event: MouseEvent<HTMLAnchorElement>, view: ViewId) => {
    event.preventDefault();
    history.replaceState(null, '', '#' + view);
    onNavigate(view);
  };

  return (
    <aside className="rail">
      <div className="brand">
        <Icon name="mirror" />
        <span>LumenOS</span>
      </div>
      <nav aria-label="Sections">
        {VIEWS.map((view) => (
          <a
            key={view.id}
            ref={(link) => registerLink(view.id, link)}
            href={'#' + view.id}
            data-view={view.id}
            aria-current={view.id === current ? 'page' : undefined}
            onClick={(event) => onClick(event, view.id)}
          >
            <Icon name={view.icon} />
            {view.label}
          </a>
        ))}
        <p className="rail-group" id="planned-label">
          Planned
        </p>
        <ul className="planned" aria-labelledby="planned-label">
          <li>
            <Icon name="apps" />
            Apps
          </li>
        </ul>
      </nav>
      <button id="logout" className="ghost" onClick={() => void logout()}>
        <Icon name="out" />
        Sign out
      </button>
    </aside>
  );
}
