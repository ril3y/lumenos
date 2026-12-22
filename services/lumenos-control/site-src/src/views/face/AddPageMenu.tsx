// "+ Add page" menu: name the new page, then a blank page or a duplicate of this one.
import { addPage, closeAddMenu } from './editor/pages';
import { useFaceEditor } from './editor/useFaceEditor';

export function AddPageMenu() {
  const editor = useFaceEditor();
  const n = editor.doc.pages.length;
  return (
    <div className="fe-addmenu" id="fe-addmenu" role="group" aria-label="Add a page">
      <label className="fe-field" htmlFor="fe-newpage">
        <span>Name</span>
        <input
          id="fe-newpage"
          defaultValue={'Page ' + (n + 1)}
          maxLength={48}
          autoComplete="off"
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              addPage(editor, false);
            }
            if (e.key === 'Escape') closeAddMenu(editor);
          }}
        />
      </label>
      <button type="button" className="primary" onClick={() => addPage(editor, false)}>
        Blank page
      </button>
      <button type="button" className="secondary" onClick={() => addPage(editor, true)}>
        {'Duplicate ' + editor.pg().name}
      </button>
      <button type="button" className="ghost" onClick={() => closeAddMenu(editor)}>
        Cancel
      </button>
      <p className="fe-help">
        A blank page starts with Home’s notification and agent-card slots, so agents land in the
        same place.
      </p>
    </div>
  );
}
