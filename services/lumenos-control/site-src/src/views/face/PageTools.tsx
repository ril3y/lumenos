// Tools for the page being edited: its name, move left/right, duplicate and delete.
import { ConfirmButton } from './editor/ConfirmButton';
import { CommitInput } from './editor/fields/CommitInput';
import { M } from './editor/model';
import { addPage, deletePage, movePage, renamePage } from './editor/pages';
import { useFaceEditor } from './editor/useFaceEditor';

export function PageTools() {
  const editor = useFaceEditor();
  const i = editor.page;
  const n = editor.doc.pages.length;
  const cur = editor.pg();
  const full = n >= M.LIMITS2.pages;
  const at = 'pages[' + i + '].name';
  return (
    <div className="fe-pagetools" role="group" aria-label="This page">
      <label className="fe-field" htmlFor="fe-page-name">
        <span>{i === 0 ? 'Home page name' : 'Page name'}</span>
        <CommitInput
          id="fe-page-name"
          value={cur.name}
          maxLength={48}
          autoComplete="off"
          data-at={at}
          aria-invalid={editor.invalid(at)}
          commitOnEnter
          onCommit={(v) => renamePage(editor, v)}
        />
      </label>
      <button
        type="button"
        className="secondary"
        disabled={i <= 1}
        aria-label={'Move ' + cur.name + ' left'}
        onClick={() => movePage(editor, -1)}
      >
        Move left
      </button>
      <button
        type="button"
        className="secondary"
        disabled={i === 0 || i === n - 1}
        aria-label={'Move ' + cur.name + ' right'}
        onClick={() => movePage(editor, 1)}
      >
        Move right
      </button>
      <button
        type="button"
        className="secondary"
        disabled={full}
        onClick={() => addPage(editor, true)}
      >
        Duplicate
      </button>
      {i === 0 ? (
        <span className="fe-help">Home shows whenever no schedule or motion rule applies.</span>
      ) : (
        <ConfirmButton
          id={'page-' + cur.id}
          label="Delete page"
          sure={'Delete ' + cur.name + '?'}
          onConfirm={() => deletePage(editor)}
        />
      )}
    </div>
  );
}
