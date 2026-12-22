// The editor's side panel: Box, Widgets, Theme and History tabs over one tab panel.
import { useRef, type ComponentType, type KeyboardEvent } from 'react';
import type { SideTab } from './editor/types';
import { useEditorActions, useFaceEditor } from './editor/useFaceEditor';
import { HistoryPanel } from './HistoryPanel';
import { Inspector } from './Inspector';
import { Palette } from './Palette';
import { ThemePanel } from './ThemePanel';

const TABS: readonly (readonly [SideTab, string])[] = [
  ['inspect', 'Box'],
  ['apps', 'Widgets'],
  ['theme', 'Theme'],
  ['history', 'History'],
];

const PANELS: Record<SideTab, ComponentType> = {
  inspect: Inspector,
  apps: Palette,
  theme: ThemePanel,
  history: HistoryPanel,
};

const ARROW_STEP: Readonly<Record<string, number>> = { ArrowRight: 1, ArrowLeft: -1 };

export function SidePanel() {
  const { tab } = useFaceEditor();
  const { setTab } = useEditorActions();
  const tabs = useRef(new Map<SideTab, HTMLButtonElement>());
  const Panel = PANELS[tab];

  /** Left and right arrows move between the tabs (roving focus). */
  const onKeyDown = (index: number) => (event: KeyboardEvent<HTMLButtonElement>) => {
    const step = ARROW_STEP[event.key];
    if (!step) return;
    const next = TABS[(index + step + TABS.length) % TABS.length]![0];
    tabs.current.get(next)?.focus();
    setTab(next);
  };

  return (
    <aside className="fe-side">
      <div className="fe-tabs" role="tablist" aria-label="Editor panels">
        {TABS.map(([key, text], index) => (
          <button
            key={key}
            ref={(button) => {
              if (button) tabs.current.set(key, button);
              else tabs.current.delete(key);
            }}
            type="button"
            role="tab"
            id={'fe-tab-' + key}
            aria-selected={tab === key ? 'true' : 'false'}
            aria-controls="fe-panel"
            tabIndex={tab === key ? 0 : -1}
            onClick={() => setTab(key)}
            onKeyDown={onKeyDown(index)}
          >
            {text}
          </button>
        ))}
      </div>
      <div className="fe-panel" role="tabpanel" id="fe-panel" aria-labelledby={'fe-tab-' + tab}>
        <Panel />
      </div>
    </aside>
  );
}
