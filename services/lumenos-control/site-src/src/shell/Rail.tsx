// The left rail on laptops: brand, the eight sections and Sign out. Hidden on phones, where the
// bottom bar and its More sheet take over (PhoneBar).
import { Icon } from '../components/Icon';
import { useSession } from '../hooks/useSession';
import type { SectionId } from './routes';
import { SectionLink } from './SectionLink';
import { SECTIONS } from './sections';

interface Props {
  current: SectionId;
  onNavigate: (hash: string) => void;
}

export function Rail({ current, onNavigate }: Props) {
  const { logout } = useSession();
  return (
    <aside className="rail">
      <div className="brand">lumenos</div>
      <nav aria-label="Sections">
        {SECTIONS.map((section) => (
          <SectionLink
            key={section.id}
            section={section}
            current={current}
            onNavigate={onNavigate}
          />
        ))}
      </nav>
      <button id="logout" type="button" className="ghost" onClick={() => void logout()}>
        <Icon name="out" />
        Sign out
      </button>
    </aside>
  );
}
