// The signed-in app: nav (rail on laptops, bottom bar on phones), the shown section's title and
// tabs, and every view (only the routed one visible). Mounted once the first /owner/state arrives
// and then kept mounted, hidden while signed out, so view state survives. Its dialogs do not:
// they close when the session ends (useOwnerDialog), or the sign-in form would be inert.
import { useCallback, useEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useListeners } from '../hooks/useListeners';
import { useSession } from '../hooks/useSession';
import { useSignedIn } from '../hooks/useSignedIn';
import { VIEWS } from '../views/registry';
import { ViewProviders } from '../views/ViewProviders';
import { PhoneBar } from './PhoneBar';
import { Rail } from './Rail';
import { canonicalRoute, routeFromHash, type Route } from './routes';
import { SectionHead } from './SectionHead';
import type { ShowEvent } from './ViewContext';
import { ViewScope } from './ViewScope';

/** The route for the address bar's hash, first rewriting an old alias (#ssh) to its hash now. */
function currentRoute(): Route {
  const canonical = canonicalRoute(location.hash);
  if (location.hash && '#' + canonical !== location.hash) {
    history.replaceState(null, '', '#' + canonical);
  }
  return routeFromHash(location.hash);
}

export function Shell() {
  const { mode } = useSession();
  const ownerVisible = mode === 'owner';
  const [route, setRoute] = useState<Route>(currentRoute);
  const shownView = useRef(route.view);
  const [onShow, emitShow] = useListeners<ShowEvent>();

  /**
   * Show the hash's route (the old show()): put it on screen first (flushSync), so the views'
   * listeners see it visible, then tell them and scroll to the top.
   */
  const show = useCallback(() => {
    const next = currentRoute();
    const wasHidden = shownView.current !== next.view;
    shownView.current = next.view;
    flushSync(() => setRoute(next));
    emitShow({ view: next.view, wasHidden });
    scrollTo(0, 0);
    document.querySelector('.content')?.scrollTo(0, 0);
  }, [emitShow]);

  useEffect(() => {
    window.addEventListener('hashchange', show);
    return () => window.removeEventListener('hashchange', show);
  }, [show]);

  useSignedIn(show);

  // The routed view is on screen from the start (as the old page showed it at load, before the
  // session was restored), so the first show the views see is a re-show of a visible view.
  useEffect(() => {
    emitShow({ view: shownView.current, wasHidden: false });
  }, [emitShow]);

  return (
    <div id="owner" className="app" hidden={!ownerVisible}>
      <Rail current={route.section} onNavigate={show} />
      <main className="content">
        <p className="phone-brand" aria-hidden="true">
          lumenos
        </p>
        <SectionHead route={route} onNavigate={show} />
        <ViewProviders>
          {VIEWS.map(({ id, Component }) => (
            <ViewScope
              key={id}
              id={id}
              current={route.view}
              ownerVisible={ownerVisible}
              onShow={onShow}
            >
              <Component />
            </ViewScope>
          ))}
        </ViewProviders>
      </main>
      <PhoneBar current={route.section} onNavigate={show} />
    </div>
  );
}
