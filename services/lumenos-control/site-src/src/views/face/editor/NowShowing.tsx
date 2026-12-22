// The line under the save bar saying what the Mirror shows now and what comes next.
import { nowShowing } from './nowShowing';
import { useFaceEditor } from './useFaceEditor';
import { useNow } from './useNow';

const REFRESH_MS = 15000;

export function NowShowing() {
  const editor = useFaceEditor();
  const now = useNow(REFRESH_MS);
  const { saved, clock } = editor;
  if (!saved) return null;
  if (!clock) return <p className="fe-now" aria-live="polite" hidden />;
  const line = nowShowing(saved, clock, now);
  return (
    <p className="fe-now" aria-live="polite">
      {line.kind === 'unset' ? (
        <>
          <b>The Mirror’s clock isn’t set yet</b>
          {' · it shows ' + line.home + ' and schedules wait until it is.'}
        </>
      ) : (
        <>
          <b>{line.lead}</b>
          {line.next}
          <small>{line.note}</small>
        </>
      )}
    </p>
  );
}
