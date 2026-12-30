// Mirror: what the Mirror shows now, in plain words and as a live view, with its display settings
// beside it as tiles and the layout editor one tile away (#mirror/edit).
import { useState, type FormEvent } from 'react';
import { useOwnerState } from '../../hooks/useOwnerState';
import { useView } from '../../hooks/useView';
import { ViewSection } from '../../shell/ViewSection';
import { useDisplaySettings } from '../display/useDisplaySettings';
import { useNow } from '../face/editor/useNow';
import { useFaceEditor } from '../face/editor/useFaceEditor';
import { EditLayoutTile } from './EditLayoutTile';
import { LiveView } from './LiveView';
import { sceneFor, type Preview } from './liveState';
import { MoreDisplaySettings } from './MoreDisplaySettings';
import { PagesTile } from './PagesTile';
import { PreviewSwitch } from './PreviewSwitch';
import { SaveRow } from './SaveRow';
import { ScreenOffTile, TemperatureTile, TextSizeTile } from './SettingTiles';
import { StatusLine } from './StatusLine';
import { useMirrorLive } from './useMirrorLive';

/** The page shown follows the Mirror's clock; redraw at least this often. */
const CLOCK_MS = 15000;

export function MirrorView() {
  const { settings } = useOwnerState();
  const { fields, change, save, busy, dirty } = useDisplaySettings();
  const { saved: face, clock } = useFaceEditor();
  const { reading, camera, faceFailed } = useMirrorLive();
  const [preview, setPreview] = useState<Preview>('live');
  const now = useNow(CLOCK_MS);
  // The live view draws (and cycles) only while this page is on screen.
  const { visible } = useView();

  const live = face ? sceneFor('live', face, clock, now, reading.value) : null;
  const scene = face && preview !== 'live' ? sceneFor(preview, face, clock, now, null) : live;
  // Live draws the saved text size; a preview draws the size being chosen.
  const scale = preview === 'live' ? (settings.textScale ?? 1) : Number(fields.scale) || 1;
  const confirmed = !reading.failed && !!reading.value?.connected;

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void save();
  };

  return (
    <ViewSection aria-labelledby="h-mirror" className="mirror">
      <h2 id="h-mirror" className="view-name">
        Mirror
      </h2>
      <StatusLine
        reading={reading}
        camera={camera}
        page={face && live ? (face.pages[live.page]?.name ?? null) : null}
        awake={live?.awake ?? false}
        presence={live?.presence ?? 'unknown'}
      />
      <div className="mirror-main">
        <div className="mirror-body">
          <LiveView
            face={visible ? face : null}
            faceFailed={faceFailed}
            preview={preview}
            scene={scene ?? { page: 0, awake: true, presence: 'unknown', overlay: 'none' }}
            scale={scale}
            confirmed={confirmed}
            messages={confirmed ? reading.value?.showing : undefined}
          />
          <PreviewSwitch value={preview} onChange={setPreview} />
          <div className="mirror-side">
            <form id="settings" className="mirror-tiles" onSubmit={onSubmit}>
              <TextSizeTile fields={fields} change={change} />
              <TemperatureTile fields={fields} change={change} />
              <ScreenOffTile fields={fields} change={change} />
              <PagesTile
                face={face}
                faceFailed={faceFailed}
                showing={live && confirmed && live.awake ? live.page : -1}
              />
              <EditLayoutTile />
            </form>
            <div className="mirror-foot">
              <SaveRow form="settings" dirty={dirty} busy={busy} />
              <MoreDisplaySettings />
            </div>
          </div>
        </div>
      </div>
    </ViewSection>
  );
}
