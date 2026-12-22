// "Check all four" results: what drops or overflows at each text size (as of the click).
import { useFaceEditor } from './editor/useFaceEditor';

export function CheckPanel() {
  const editor = useFaceEditor();
  const rows = editor.check;
  return (
    <div className="fe-check" hidden={!rows}>
      {rows ? (
        <>
          <div className="fe-check-head">
            <b>All four text sizes</b>
            <button type="button" className="ghost" onClick={editor.closeCheck}>
              Close
            </button>
          </div>
          <ul>
            {rows.map((r) => (
              <li key={r.label}>
                <b>{r.label}</b>
                <span>{r.text}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}
