// The Apps view's sub-route, read from the hash on every show and hash change. Moving between
// Apps tabs replaces the hash (like the rail does) instead of adding history entries.
import { useCallback, useEffect, useState } from 'react';
import { useOnShow } from '../../hooks/useOnShow';
import { subPathFromHash, viewFromHash } from '../../shell/routes';
import { hashOf, routeFromParts, type AppsRoute } from './route';

function current(): AppsRoute {
  return routeFromParts(subPathFromHash(location.hash));
}

export function useAppsRoute() {
  const [route, setRoute] = useState<AppsRoute>(current);

  // The rail sets '#apps' with replaceState (no hashchange); a show event follows it.
  useOnShow(() => setRoute(current()));

  useEffect(() => {
    const onHash = () => {
      if (viewFromHash(location.hash) === 'apps') setRoute(current());
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const navigate = useCallback((next: AppsRoute) => {
    history.replaceState(null, '', hashOf(next));
    setRoute(next);
  }, []);

  return { route, navigate };
}
