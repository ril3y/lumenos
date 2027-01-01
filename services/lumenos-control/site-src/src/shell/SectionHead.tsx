// The shown section's giant title, with its sub-tabs (Schedule, System) or, on the Mirror's two
// inner pages (the face editor and Look in), the way back to the Mirror page.
import { Icon } from '../components/Icon';
import { ViewTitle } from '../components/ViewTitle';
import { followLink } from './navigate';
import { SECTION_IDS, type Route, type ViewId } from './routes';
import { SectionTabs } from './SectionTabs';
import { sectionLabel } from './sections';

/** Sections whose views are sub-tabs (the Mirror's editor is reached from its edit tile). */
const TABBED = new Set(['schedule', 'system']);

/** Pages inside the Mirror section: a one-line title (their own, if named) and a way back. */
const INNER: Partial<Record<ViewId, { title?: string; back: string }>> = {
  // The layout editor needs the height for the glass, and Look in for the picture.
  face: { back: 'Back to mirror settings' },
  camera: { title: 'look in', back: 'Back to the Mirror page' },
};

interface Props {
  route: Route;
  onNavigate: (hash: string) => void;
}

export function SectionHead({ route, onNavigate }: Props) {
  const next = SECTION_IDS[SECTION_IDS.indexOf(route.section) + 1];
  const inner = INNER[route.view];
  return (
    <header className={inner ? 'section-head compact' : 'section-head'}>
      <ViewTitle
        id="section-title"
        peek={next && !inner ? sectionLabel(next).toLowerCase() : undefined}
      >
        {inner?.title ?? sectionLabel(route.section).toLowerCase()}
      </ViewTitle>
      {TABBED.has(route.section) ? <SectionTabs route={route} onNavigate={onNavigate} /> : null}
      {inner ? (
        <a
          className="section-back"
          href="#mirror"
          onClick={(event) => followLink(event, '#mirror', () => onNavigate('#mirror'))}
        >
          <Icon name="back" />
          {inner.back}
        </a>
      ) : null}
    </header>
  );
}
