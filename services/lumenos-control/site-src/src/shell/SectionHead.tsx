// The shown section's giant title, with its sub-tabs (Schedule, System) or, in the face editor,
// the way back to the Mirror page.
import { Icon } from '../components/Icon';
import { ViewTitle } from '../components/ViewTitle';
import { followLink } from './navigate';
import { SECTION_IDS, type Route } from './routes';
import { SectionTabs } from './SectionTabs';
import { sectionLabel } from './sections';

/** Sections whose views are sub-tabs (the Mirror's editor is reached from its edit tile). */
const TABBED = new Set(['schedule', 'system']);

interface Props {
  route: Route;
  onNavigate: (hash: string) => void;
}

export function SectionHead({ route, onNavigate }: Props) {
  const next = SECTION_IDS[SECTION_IDS.indexOf(route.section) + 1];
  // The layout editor needs the height for the glass, so its title steps down to one line.
  const editor = route.view === 'face';
  return (
    <header className={editor ? 'section-head compact' : 'section-head'}>
      <ViewTitle
        id="section-title"
        peek={next && !editor ? sectionLabel(next).toLowerCase() : undefined}
      >
        {sectionLabel(route.section).toLowerCase()}
      </ViewTitle>
      {TABBED.has(route.section) ? <SectionTabs route={route} onNavigate={onNavigate} /> : null}
      {editor ? (
        <a
          className="section-back"
          href="#mirror"
          onClick={(event) => followLink(event, '#mirror', () => onNavigate('#mirror'))}
        >
          <Icon name="back" />
          Back to mirror settings
        </a>
      ) : null}
    </header>
  );
}
