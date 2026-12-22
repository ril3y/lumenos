// "Check all four" results: what drops or overflows at each text size (as of the click).
import { useEditorActions, useFaceEditor } from './editor/useFaceEditor';

export function CheckPanel() {
  const { check } = useFaceEditor();
  const { closeChecks } = useEditorActions();
  return (
    <div className="fe-check" hidden={!check}>
      {check ? (
        <>
          <div className="fe-check-head">
            <b>All four text sizes</b>
            <button type="button" className="ghost" onClick={closeChecks}>
              Close
            </button>
          </div>
          <ul>
            {check.map((row) => (
              <li key={row.label}>
                <b>{row.label}</b>
                <span>{row.text}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}
