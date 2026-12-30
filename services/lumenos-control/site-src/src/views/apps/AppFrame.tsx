// A granted app's tab: a visibly separate frame naming the app and its publisher, the app's own
// sub-tabs, and its blocks drawn by the platform's block registry. Stop stays in reach while
// anything from this app plays.
import { blockFor } from './blocks';
import { BlockBoundary } from './blocks/BlockBoundary';
import type { Act } from './blocks/types';
import { StopBar } from './StopBar';
import { Tabs } from '../../components/Tabs';
import type { InstalledApp } from './types';

interface Props {
  app: InstalledApp;
  tab: string | null;
  busy: boolean;
  onTab: (tab: string) => void;
  act: Act;
}

export function AppFrame({ app, tab, busy, onTab, act }: Props) {
  const tabs = app.panel?.tabs ?? [];
  const current = tabs.find((item) => item.id === tab) ?? tabs[0];
  return (
    <section className="app-frame" aria-label={app.title + ' (app)'}>
      <header className="app-frame-head">
        <p className="app-frame-title">{app.title}</p>
        <p className="app-frame-by">
          by {app.publisher} · an installed app, separate from LumenOS itself
        </p>
      </header>
      {tabs.length > 1 && current ? (
        <Tabs
          label={app.title + ' tabs'}
          idPrefix="app-frame"
          className="app-subtabs"
          items={tabs.map((item) => ({ key: item.id, label: item.label }))}
          selected={current.id}
          onSelect={onTab}
        />
      ) : null}
      <div
        className="app-frame-body"
        id="app-frame-panel"
        role={tabs.length > 1 ? 'tabpanel' : undefined}
        aria-labelledby={tabs.length > 1 && current ? 'app-frame-tab-' + current.id : undefined}
      >
        {current ? (
          current.blocks.map((block, index) => {
            const Block = blockFor(block.type);
            return (
              <BlockBoundary key={current.id + ':' + index}>
                <Block app={app} block={block} busy={busy} act={act} />
              </BlockBoundary>
            );
          })
        ) : (
          <p className="app-block-quiet">This app has no controls.</p>
        )}
      </div>
      {app.playing ? <StopBar app={app} busy={busy} act={act} /> : null}
    </section>
  );
}
