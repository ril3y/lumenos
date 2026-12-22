// The editor's side panel: Box, Widgets, Theme and History tabs over one tab panel.
import type { ComponentType, KeyboardEvent } from 'react';
import type { SideTab } from './editor/types';
import { useFaceEditor } from './editor/useFaceEditor';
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

export function SidePanel() {
  const editor = useFaceEditor();
  const Panel = PANELS[editor.tab];

  const onKey = (k: number) => (e: KeyboardEvent<HTMLButtonElement>) => {
    const step = ({ ArrowRight: 1, ArrowLeft: -1 } as Record<string, number>)[e.key] || 0;
    if (!step) return;
    const next = TABS[(k + step + TABS.length) % TABS.length]![0];
    editor.focusAfterDraw('#fe-tab-' + next);
    editor.setTab(next);
  };

  return (
    <aside className="fe-side">
      <div className="fe-tabs" role="tablist" aria-label="Editor panels">
        {TABS.map(([key, text], k) => (
          <button
            key={key}
            type="button"
            role="tab"
            id={'fe-tab-' + key}
            aria-selected={String(editor.tab === key) as 'true' | 'false'}
            aria-controls="fe-panel"
            tabIndex={editor.tab === key ? 0 : -1}
            onClick={() => editor.setTab(key)}
            onKeyDown={onKey(k)}
          >
            {text}
          </button>
        ))}
      </div>
      <div
        className="fe-panel"
        role="tabpanel"
        id="fe-panel"
        aria-labelledby={'fe-tab-' + editor.tab}
      >
        <Panel />
      </div>
    </aside>
  );
}
