// The signed-in app: rail + every view (only the routed one visible). Mounted once the first
// /owner/state arrives and then kept mounted, hidden while signed out, so view state survives.
import { useCallback, useEffect, useState } from 'react';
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
  const [shown, setShown] = useState<ShowEvent>(() => ({
    seq: 1,
    view: viewFromHash(location.hash),
    // The old page showed the routed section at load, before the session was restored, so the
    // first show the views see is a re-show of an already visible section.
    wasHidden: false,
  }));

  const show = useCallback((view: ViewId) => {
    setShown((previous) => ({ seq: previous.seq + 1, view, wasHidden: previous.view !== view }));
  }, []);

  useEffect(() => {
    const onHash = () => show(viewFromHash(location.hash));
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, [show]);

  useSignedIn(() => show(viewFromHash(location.hash)));

  // Every show scrolls to the top and keeps the current tab in view on the phone top bar.
  useEffect(() => {
    scrollTo(0, 0);
    if (!ownerVisible) return;
    const frame = requestAnimationFrame(() => {
      document
        .querySelector('[data-view][aria-current=page]')
        ?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    });
    return () => cancelAnimationFrame(frame);
    // Only a new show event scrolls.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown.seq]);

  return (
    <div id="owner" className="app" hidden={!ownerVisible}>
      <Rail current={shown.view} onNavigate={show} />
      <main className="content">
        <ViewProviders>
          {VIEWS.map(({ id, Component }) => (
            <ViewScope key={id} id={id} shown={shown} ownerVisible={ownerVisible}>
              <Component />
            </ViewScope>
          ))}
        </ViewProviders>
      </main>
    </div>
  );
}
