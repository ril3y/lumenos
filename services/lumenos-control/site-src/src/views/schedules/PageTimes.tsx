// Page times: show another page at set times; the higher one in the list wins an overlap.
import { M } from '../face/editor/model';
import { useFaceEditor } from '../face/editor/useFaceEditor';
import { PageTimeRow } from './PageTimeRow';

export function PageTimes() {
  const editor = useFaceEditor();
  const r = editor.doc.rules;
  const others = editor.doc.pages.slice(1);
  const full = r.windows.length >= M.LIMITS2.windows;
  const add = () => {
    const first = others[0];
    if (!first) return;
    editor.focusAfterDraw('#fe-w-page-' + r.windows.length);
    editor.edit('Added a page time', (doc) => {
      doc.rules.windows.push({
        page: first.id,
        start: '09:00',
        end: '10:00',
        days: [1, 2, 3, 4, 5],
      });
    });
  };
  return (
    <fieldset
      className="fe-set fe-card-set"
      data-at="rules.windows"
      aria-invalid={editor.invalid('rules.windows')}
    >
      <legend>Page times</legend>
      <p className="fe-help">
        {others.length
          ? 'Show another page at set times. When two times overlap, the higher one in this list wins.'
          : 'Add a page in Face first; Home shows the rest of the time.'}
      </p>
      <ol className="fe-windows">
        {r.windows.map((_, j) => (
          <PageTimeRow key={j} j={j} />
        ))}
      </ol>
      <div className="actions">
        <button
          type="button"
          className="secondary"
          disabled={!(others.length && !full)}
          title={full ? 'Twelve page times is the most a face holds' : ''}
          onClick={add}
        >
          Add page time
        </button>
      </div>
    </fieldset>
  );
}
