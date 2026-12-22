// Page times: show another page at set times; the higher one in the list wins an overlap.
import { M, type PageWindow } from '../face/editor/model';
import { windowKey } from '../face/editor/state/docKeys';
import { useEditorActions, useLoadedEditor } from '../face/editor/useFaceEditor';
import { useField } from '../face/editor/useField';
import { PageTimeRow } from './PageTimeRow';

export function PageTimes() {
  const { doc } = useLoadedEditor();
  const actions = useEditorActions();
  const list = useField('rules.windows');
  const { windows } = doc.rules;
  const others = doc.pages.slice(1);
  const full = windows.length >= M.LIMITS2.windows;

  const add = () => {
    const first = others[0];
    if (!first) return;
    actions.edit('Added a page time', (next) => void next.rules.windows.push(newWindow(first.id)), {
      focus: 'rules.windows[' + windows.length + '].page',
    });
  };

  return (
    <fieldset className="fe-set fe-card-set" {...list}>
      <legend>Page times</legend>
      <p className="fe-help">
        {others.length
          ? 'Show another page at set times. When two times overlap, the higher one in this list wins.'
          : 'Add a page in Face first; Home shows the rest of the time.'}
      </p>
      <ol className="fe-windows">
        {windows.map((window, index) => (
          <PageTimeRow key={windowKey(window)} index={index} />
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

function newWindow(page: string): PageWindow {
  return { page, start: '09:00', end: '10:00', days: [1, 2, 3, 4, 5] };
}
