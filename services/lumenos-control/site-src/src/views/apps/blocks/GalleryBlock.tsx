// Every clip of the app with its poster. Tapping one opens a viewer that plays it on this phone
// or computer; the viewer can also play it on the Mirror.
import { useState } from 'react';
import { Icon } from '../../../components/Icon';
import { durationText, KIND_TEXT } from '../messages';
import { mediaUrl } from '../route';
import { GalleryViewer } from './GalleryViewer';
import type { BlockProps } from './types';

export function GalleryBlock({ app, busy, act }: BlockProps) {
  const [open, setOpen] = useState<string | null>(null);
  const viewing = app.media.find((item) => item.id === open) ?? null;
  if (!app.media.length) return <p className="app-block app-block-quiet">No clips yet.</p>;
  return (
    <div className="app-block">
      <ul className="app-gallery" aria-label="Clips">
        {app.media.map((media) => (
          <li key={media.id}>
            <button
              type="button"
              className="app-gallery-item"
              aria-label={'Watch ' + media.title}
              onClick={() => setOpen(media.id)}
            >
              <span className="app-poster" data-kind={media.kind}>
                {media.poster ? (
                  <img src={mediaUrl(app.install, media.id, 'poster')} alt="" loading="lazy" />
                ) : (
                  <Icon name={media.kind === 'video' ? 'video' : 'sound'} />
                )}
              </span>
              <span className="app-tile-title">{media.title}</span>
              <span className="app-tile-meta">
                {KIND_TEXT[media.kind]} · {durationText(media.seconds)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {viewing ? (
        <GalleryViewer
          app={app}
          media={viewing}
          busy={busy}
          act={act}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </div>
  );
}
