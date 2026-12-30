// The biggest thing on the Mirror page: the saved face drawn on the page the Mirror shows now, in
// the live state, by the layout editor's own artboard (read-only). A preview draws a situation
// instead, and the tag says which one is on screen.
import type { ShowingMessage } from '../../api/types';
import { Board } from '../face/Board';
import type { FaceDoc } from '../face/editor/model';
import { LiveFace } from './LiveFace';
import { PREVIEWS, PRESENCE_WORDS, type Preview, type Scene } from './liveState';

interface Props {
  face: FaceDoc | null;
  faceFailed: boolean;
  preview: Preview;
  scene: Scene;
  scale: number;
  /** The Mirror's live reading is confirmed (the renderer is reporting). */
  confirmed: boolean;
  messages: readonly ShowingMessage[] | undefined;
}

function describe(face: FaceDoc, preview: Preview, scene: Scene): string {
  const page = face.pages[scene.page]?.name ?? 'Home';
  const state = scene.awake ? page + ' page, ' + PRESENCE_WORDS[scene.presence] : 'asleep';
  if (preview === 'live') return 'What the Mirror shows now: ' + state;
  const label = PREVIEWS.find((option) => option.value === preview)?.label ?? '';
  return 'Preview, ' + label + ': ' + state;
}

export function LiveView({ face, faceFailed, preview, scene, scale, confirmed, messages }: Props) {
  const tag = preview !== 'live' ? 'Preview' : confirmed ? 'Live' : 'Not live';
  return (
    <figure className="mirror-live" data-preview={preview}>
      <span className="mirror-tag" data-tag={tag.toLowerCase().replace(' ', '-')}>
        {tag}
      </span>
      <div className="mirror-glass">
        {face ? (
          <LiveFace face={face} scene={scene} scale={scale}>
            <Board readOnly label={describe(face, preview, scene)} messages={messages} />
          </LiveFace>
        ) : (
          <p className="mirror-glass-note" role="status">
            {faceFailed
              ? 'The Mirror’s layout could not be loaded. It is shown again when this page can reach the Mirror.'
              : 'Loading what the Mirror shows…'}
          </p>
        )}
      </div>
    </figure>
  );
}
