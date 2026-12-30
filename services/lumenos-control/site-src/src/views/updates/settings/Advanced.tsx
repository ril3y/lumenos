// "advanced": the developer channel (build servers, keys, certificates) behind one row and a
// sheet, so the rare settings never lengthen the Updates page. The Developer channel chip stays
// beside the row for as long as the badge would show.
import { useState } from 'react';
import { Icon } from '../../../components/Icon';
import { Sheet } from '../../../components/Sheet';
import { DeveloperBadge } from './DeveloperBadge';
import { DeveloperForm } from './DeveloperForm';
import { badgeComponents, type Endpoint, type UpdateComponent, type UpdateSettings } from './model';
import type { SettingsFeedback } from './useUpdateSettings';

interface Props {
  settings: UpdateSettings | null;
  readError: string;
  feedback: SettingsFeedback;
  locked: boolean;
  onRetry: () => void;
  onSave: (
    revision: number,
    enabled: boolean,
    components: Record<UpdateComponent, Endpoint | null>,
  ) => void;
}

export function Advanced({ settings, readError, feedback, locked, onRetry, onSave }: Props) {
  const [open, setOpen] = useState(false);
  const developer = settings ? badgeComponents(settings).length > 0 : false;
  return (
    <>
      <button type="button" className="upd-link" onClick={() => setOpen(true)}>
        <span>advanced</span>
        {developer ? (
          <span className="chip" data-state="developer">
            Developer channel
          </span>
        ) : null}
        <Icon name="next" />
      </button>
      <Sheet open={open} title="advanced" keepMounted onClose={() => setOpen(false)}>
        {settings ? <DeveloperBadge settings={settings} /> : null}
        <p className="upd-feedback" role="status" data-tone={feedback.tone}>
          {feedback.text || null}
        </p>
        {readError ? (
          <div className="upd-settings-error">
            <p className="hint" data-tone="error">
              {readError}
            </p>
            <button type="button" className="secondary" disabled={locked} onClick={onRetry}>
              Try again
            </button>
          </div>
        ) : null}
        {settings ? (
          <DeveloperForm
            key={`${settings.automatic.revision}:${settings.developer.revision}`}
            settings={settings}
            locked={locked || readError !== ''}
            onSave={onSave}
          />
        ) : readError ? null : (
          <p role="status" className="hint">
            Reading update settings…
          </p>
        )}
      </Sheet>
    </>
  );
}
