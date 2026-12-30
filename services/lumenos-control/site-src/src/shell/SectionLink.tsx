// One nav link to a section (rail, phone bar and More sheet share it).
import { Icon } from '../components/Icon';
import { followLink } from './navigate';
import type { SectionId } from './routes';
import type { SectionDefinition } from './sections';

interface Props {
  section: SectionDefinition;
  current: SectionId;
  onNavigate: (hash: string) => void;
}

export function SectionLink({ section, current, onNavigate }: Props) {
  const hash = '#' + section.id;
  return (
    <a
      href={hash}
      data-view={section.id}
      aria-current={section.id === current ? 'page' : undefined}
      onClick={(event) => followLink(event, hash, () => onNavigate(hash))}
    >
      <Icon name={section.icon} />
      <span>{section.label}</span>
    </a>
  );
}
