// "Your draft of <page> is on the Mirror 1:42 [Clear]" while a preview runs; hides itself when
// the preview expires.
import { useEditorActions, useFaceEditor } from './useFaceEditor';
import { useNow } from './useNow';

export function PreviewChip() {
  const { preview } = useFaceEditor();
  const { clearPreview } = useEditorActions();
  const now = useNow(250);
  const left = Math.ceil((preview.until - now) / 1000);
  const shown = left > 0;
  const time = Math.floor(left / 60) + ':' + String(left % 60).padStart(2, '0');
  return (
    <div className="fe-live-preview" hidden={!shown}>
      {shown ? (
        <>
          <i className="fe-dot" />
          <span>
            {preview.name
              ? 'Your draft of ' + preview.name + ' is on the Mirror '
              : 'Your draft is on the Mirror '}
          </span>
          <b className="fe-count">{time}</b>
          <button type="button" className="secondary" onClick={clearPreview}>
            Clear
          </button>
        </>
      ) : null}
    </div>
  );
}
