// The signed-in app: rail + every view (only the routed one visible). Mounted once the first
// /owner/state arrives and then kept mounted, hidden while signed out, so view state survives.
import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useLatest } from '../hooks/useLatest';
import { useListeners } from '../hooks/useListeners';
import { useSession } from '../hooks/useSession';
import { useSignedIn } from '../hooks/useSignedIn';
import { VIEWS } from '../views/registry';
import { ViewProviders } from '../views/ViewProviders';
import { Rail } from './Rail';
import { viewFromHash, type ViewId } from './routes';
import type { ShowEvent } from './ViewContext';
import { ViewScope } from './ViewScope';

export function Shell() {
  const { mode } = useSession();
  const ownerVisible = mode === 'owner';
  const ownerVisibleRef = useLatest(ownerVisible);
  const [current, setCurrent] = useState<ViewId>(() => viewFromHash(location.hash));
  const shownView = useRef(current);
  const links = useRef(new Map<ViewId, HTMLAnchorElement>());
  const [onShow, emitShow] = useListeners<ShowEvent>();

  /** Scroll to the top and keep the shown view's tab in view on the phone top bar. */
  const scrollToShown = useCallback(
    (view: ViewId) => {
      scrollTo(0, 0);
      document.querySelector('.content')?.scrollTo(0, 0);
      if (!ownerVisibleRef.current) return;
      requestAnimationFrame(() => {
        links.current.get(view)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      });
    },
    [ownerVisibleRef],
  );

  /**
   * Show `view` (the old show()): put it on screen first (flushSync), so the views' listeners
   * see it visible, then tell them and scroll.
   */
  const show = useCallback(
    (view: ViewId) => {
      const wasHidden = shownView.current !== view;
      shownView.current = view;
      flushSync(() => setCurrent(view));
      emitShow({ view, wasHidden });
      scrollToShown(view);
    },
    [emitShow, scrollToShown],
  );

  useEffect(() => {
    const onHash = () => show(viewFromHash(location.hash));
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [show]);

  useSignedIn(() => show(viewFromHash(location.hash)));

  // The routed section is on screen from the start (as the old page showed it at load, before the
  // session was restored), so the first show the views see is a re-show of a visible section.
  useEffect(() => {
    emitShow({ view: shownView.current, wasHidden: false });
    scrollToShown(shownView.current);
  }, [emitShow, scrollToShown]);

  const registerLink = useCallback((view: ViewId, link: HTMLAnchorElement | null) => {
    if (link) links.current.set(view, link);
    else links.current.delete(view);
  }, []);

  return (
    <div id="owner" className="app" hidden={!ownerVisible}>
      <Rail current={current} onNavigate={show} registerLink={registerLink} />
      <main className="content">
        <ViewProviders>
          {VIEWS.map(({ id, Component }) => (
            <ViewScope
              key={id}
              id={id}
              current={current}
              ownerVisible={ownerVisible}
              onShow={onShow}
            >
              <Component />
            </ViewScope>
          ))}
        </ViewProviders>
      </main>
    </div>
  );
}
