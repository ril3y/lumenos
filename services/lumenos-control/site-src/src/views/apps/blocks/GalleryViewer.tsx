// A modal viewer: the clip plays here (same-origin owner route, the owner cookie goes with it),
// plus "Play on the Mirror". Closing it stops playback on this device.
import { useEffect, useRef } from 'react';
import { durationText, KIND_TEXT } from '../messages';
import { mediaUrl } from '../route';
import type { AppMedia, InstalledApp } from '../types';
import { surfaceFor, play } from './media';
import type { Act } from './types';

interface Props {
  app: InstalledApp;
  media: AppMedia;
  busy: boolean;
  act: Act;
  onClose: () => void;
}

export function GalleryViewer({ app, media, busy, act, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const player = useRef<HTMLMediaElement | null>(null);

  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
  }, []);

  const clip = mediaUrl(app.install, media.id, 'clip');
  const surface = surfaceFor(app, media);
  return (
    <dialog ref={dialog} className="app-viewer" aria-label={media.title} onClose={onClose}>
      <div className="app-viewer-media">
        {media.kind === 'video' ? (
          <video
            ref={(element) => {
              player.current = element;
            }}
            src={clip}
            poster={media.poster ? mediaUrl(app.install, media.id, 'poster') : undefined}
            controls
            playsInline
            preload="metadata"
          />
        ) : (
          <audio
            ref={(element) => {
              player.current = element;
            }}
            src={clip}
            controls
            preload="metadata"
          />
        )}
      </div>
      <div className="app-viewer-body">
        <p className="app-viewer-title">{media.title}</p>
        <p className="apps-meta">
          {KIND_TEXT[media.kind]} · {durationText(media.seconds)} · from {app.title}
        </p>
        <p className="hint">
          {surface === 'stage'
            ? 'On the Mirror it plays full screen, without sound, then the Mirror goes back to its face.'
            : surface === 'audio'
              ? 'On the Mirror it plays as a sound, with a card saying what is playing.'
              : 'This app was not allowed to use the full screen, so its videos play only here.'}
        </p>
        <div className="actions">
          <button
            type="button"
            className="primary"
            disabled={busy || surface === null}
            onClick={() => {
              player.current?.pause();
              if (surface) void play(act, media, surface);
            }}
          >
            Play on the Mirror
          </button>
          <button type="button" className="secondary" onClick={() => dialog.current?.close()}>
            Close
          </button>
        </div>
      </div>
    </dialog>
  );
}
