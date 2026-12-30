// Save settings for the setting tiles, and whether their draft differs from what the Mirror has.
import { Icon } from '../../components/Icon';

interface Props {
  /** The id of the form the button submits. */
  form: string;
  dirty: boolean;
  busy: boolean;
}

export function SaveRow({ form, dirty, busy }: Props) {
  return (
    <div className="mirror-save">
      <button className="primary" form={form} disabled={busy}>
        Save settings
      </button>
      <p className="mirror-save-state" aria-live="polite" data-dirty={String(dirty)}>
        {dirty ? (
          'Unsaved changes'
        ) : (
          <>
            <Icon name="check" />
            Saved
          </>
        )}
      </p>
    </div>
  );
}
