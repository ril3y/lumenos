// Apps: installed apps, the store, and one tab per installed app. An app tab shows its consent
// card until the owner allows it, then the app's own panel inside a visibly separate frame. One
// screen on laptops: the shown panel fills the column and its list or body scrolls inside it.
import { ViewSection } from '../../shell/ViewSection';
import { AppFrame } from './AppFrame';
import { ConsentCard, consentKey } from './ConsentCard';
import { InstalledPanel } from './InstalledPanel';
import { StorePanel } from './StorePanel';
import { Tabs, type TabItem } from '../../components/Tabs';
import type { AppsRoute } from './route';
import { useApps } from './useApps';
import { useAppsRoute } from './useAppsRoute';

const APP_KEY = 'app:';

function keyOf(route: AppsRoute): string {
  return route.kind === 'app' ? APP_KEY + route.install : route.kind;
}

export function AppsView() {
  const apps = useApps();
  const { route, navigate: go } = useAppsRoute();
  const navigate = (next: AppsRoute) => {
    apps.clearResult();
    go(next);
  };
  const installed = apps.reply?.installed ?? [];
  const app =
    route.kind === 'app' ? installed.find((item) => item.install === route.install) : undefined;
  // An unknown install (removed, or a stale link) falls back to Installed once the list is known.
  const shown: AppsRoute =
    route.kind === 'app' && apps.reply && !app ? { kind: 'installed' } : route;

  const tabs: TabItem[] = [
    { key: 'installed', label: 'Installed' },
    { key: 'store', label: 'Store' },
    ...installed.map((item) => ({
      key: APP_KEY + item.install,
      label: item.title,
      note: item.status === 'pending_consent' ? 'needs OK' : item.status === 'revoked' ? 'off' : '',
    })),
  ];

  const select = (key: string) => {
    if (key === 'installed' || key === 'store') navigate({ kind: key });
    else navigate({ kind: 'app', install: key.slice(APP_KEY.length), tab: null });
  };
  const open = (install: string) => navigate({ kind: 'app', install, tab: null });

  return (
    <ViewSection aria-label="Apps" aria-busy={apps.busy || undefined} className="fit apps">
      <h2 className="view-name">Apps</h2>
      <p className="apps-lede">
        Add apps from the store. An app can do nothing until you allow it, and you can turn it off
        or remove it at any time.
      </p>
      <Tabs
        className="apps-tabs"
        label="Apps sections"
        idPrefix="apps"
        items={tabs}
        selected={keyOf(shown)}
        onSelect={select}
      />
      <p className="apps-result" role="status" data-tone={apps.result.tone}>
        {apps.result.text}
      </p>
      <div
        id="apps-panel"
        role="tabpanel"
        aria-labelledby={'apps-tab-' + keyOf(shown)}
        className="apps-panel"
      >
        {!apps.reply ? (
          <p role="status" className="apps-wait">
            Checking apps…
          </p>
        ) : shown.kind === 'store' ? (
          <StorePanel
            store={apps.reply.store}
            busy={apps.busy}
            onCheck={() => void apps.checkStore()}
            onInstall={(id, title) =>
              // Straight to the consent card, keeping the "installed" result line.
              void apps
                .install(id, title)
                .then((install) => install && go({ kind: 'app', install, tab: null }))
            }
            onOpen={(id) => {
              const match = installed.find((item) => item.id === id);
              if (match) open(match.install);
            }}
          />
        ) : shown.kind === 'app' && app ? (
          app.status === 'granted' ? (
            <AppFrame
              app={app}
              tab={shown.tab}
              busy={apps.busy}
              onTab={(tab) => navigate({ kind: 'app', install: app.install, tab })}
              act={(verb, args, done) => apps.act(app, verb, args, done)}
            />
          ) : (
            <ConsentCard
              key={consentKey(app)}
              app={app}
              busy={apps.busy}
              onAllow={(approved) => void apps.consent(app, approved)}
              onLater={() => navigate({ kind: 'installed' })}
            />
          )
        ) : (
          <InstalledPanel
            installed={installed}
            busy={apps.busy}
            onOpen={open}
            onRevoke={(item) => void apps.revoke(item)}
            onRemove={(item) => void apps.remove(item)}
            onStore={() => navigate({ kind: 'store' })}
          />
        )}
      </div>
    </ViewSection>
  );
}
