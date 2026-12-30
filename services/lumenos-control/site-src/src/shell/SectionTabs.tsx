// Sub-tabs of a section that hosts several views (Schedule, System). They are links, so each tab
// has its own hash (#system/ssh) and the shown one is aria-current, scrolled into view when the
// strip is wider than a phone.
import { useEffect, useRef } from 'react';
import { VIEWS } from '../views/registry';
import { followLink } from './navigate';
import { hashForView, SECTION_TABS, type Route } from './routes';
import { sectionLabel } from './sections';

interface Props {
  route: Route;
  onNavigate: (hash: string) => void;
}

export function SectionTabs({ route, onNavigate }: Props) {
  const tabs = SECTION_TABS[route.section];
  const strip = useRef<HTMLElement>(null);

  useEffect(() => {
    const shown = strip.current?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!shown || !strip.current) return;
    const { offsetLeft, offsetWidth } = shown;
    const { scrollLeft, clientWidth } = strip.current;
    if (offsetLeft < scrollLeft) strip.current.scrollLeft = offsetLeft;
    else if (offsetLeft + offsetWidth > scrollLeft + clientWidth) {
      strip.current.scrollLeft = offsetLeft + offsetWidth - clientWidth;
    }
  }, [route.view]);

  return (
    <nav ref={strip} className="subtabs" aria-label={sectionLabel(route.section) + ' sections'}>
      {tabs.map(({ view }) => {
        const hash = hashForView(view);
        return (
          <a
            key={view}
            href={hash}
            data-tab={view}
            aria-current={view === route.view ? 'page' : undefined}
            onClick={(event) => followLink(event, hash, () => onNavigate(hash))}
          >
            {VIEWS.find((entry) => entry.id === view)?.label}
          </a>
        );
      })}
    </nav>
  );
}
