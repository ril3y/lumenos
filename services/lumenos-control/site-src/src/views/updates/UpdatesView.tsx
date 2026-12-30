// Updates: one tab each for the display software, the operating system and update settings, so
// the page never becomes one long scroll. Every panel stays mounted (hidden when not selected):
// status keeps refreshing and a settings draft survives switching tabs.
import { useState } from 'react';
import { Tabs, type TabItem } from '../../components/Tabs';
import { ViewSection } from '../../shell/ViewSection';
import { AppsPanel } from './AppsPanel';
import { OsPanel } from './OsPanel';
import { UpdateSettingsPanel } from './settings/UpdateSettingsPanel';
import { useSettled } from './settings/useSettled';
import { updatesRunning } from './messages';
import { defaultUpdatesTab, updatesTabNote, type UpdatesTab } from './presentation';
import { UiPanel } from './UiPanel';
import { useUpdates } from './useUpdates';

function Reading({ name, what }: { name: string; what: string }) {
  return (
    <article className="upd-panel" aria-label={name}>
      <h2>{name}</h2>
      <p role="status">Reading update status…</p>
      <progress aria-label={'Reading ' + what + ' update status'} />
    </article>
  );
}

export function UpdatesView() {
  const { value, feedback, bodyLocked, refreshLocked, read, request } = useUpdates();
  const settled = useSettled(value ? updatesRunning(value.ui, value.os) : false);
  // Until the owner picks a tab, show the one that needs them most; then keep their choice.
  const [chosen, setChosen] = useState<UpdatesTab | null>(null);
  const shown: UpdatesTab = chosen ?? defaultUpdatesTab(value?.ui, value?.os);
  const tabs: TabItem[] = [
    {
      key: 'ui',
      label: 'Mirror software',
      note: value ? updatesTabNote(value.ui.state, value.ui.has_update) : undefined,
    },
    {
      key: 'os',
      label: 'Operating system',
      note: value ? updatesTabNote(value.os.state, value.os.has_update) : undefined,
    },
    { key: 'settings', label: 'Settings' },
  ];
  return (
    <ViewSection aria-label="Updates">
      <header className="view-head">
        <h2 className="view-name">Updates</h2>
        <p className="lede">
          Check for signed updates over Wi-Fi, see what each one changes, and install it.
        </p>
        <button
          type="button"
          className="secondary"
          data-refresh=""
          disabled={refreshLocked}
          onClick={() => void read()}
        >
          Refresh status
        </button>
      </header>
      <Tabs
        label="Update sections"
        className="upd-tabs"
        idPrefix="upd"
        items={tabs}
        selected={shown}
        onSelect={(key) => setChosen(key as UpdatesTab)}
      />
      <p className="upd-feedback" role="status" data-tone={feedback.tone}>
        {feedback.text || null}
      </p>
      <div className="upd-body" id="upd-panel" role="tabpanel" aria-labelledby={'upd-tab-' + shown}>
        <div hidden={shown !== 'ui'}>
          {value ? (
            <UiPanel ui={value.ui} locked={bodyLocked} onRequest={(op) => void request(op)} />
          ) : (
            <Reading name="Mirror display software" what="display" />
          )}
          <AppsPanel />
        </div>
        <div hidden={shown !== 'os'}>
          {value ? (
            <OsPanel os={value.os} locked={bodyLocked} onRequest={(op) => void request(op)} />
          ) : (
            <Reading name="Operating system" what="system" />
          )}
        </div>
        <div hidden={shown !== 'settings'}>
          <UpdateSettingsPanel refresh={settled} />
        </div>
      </div>
    </ViewSection>
  );
}
