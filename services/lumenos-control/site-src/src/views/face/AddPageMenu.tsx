// "+ Add page" menu: name the new page, then a blank page or a duplicate of this one.
import { useEffect, useRef, useState } from 'react';
import { addPage } from './editor/commands/pages';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';

export function AddPageMenu() {
  const { doc, currentPage } = useLoadedEditor();
  const actions = useEditorActions();
  const [name, setName] = useState(() => 'Page ' + (doc.pages.length + 1));
  const input = useRef<HTMLInputElement>(null);

  // The menu opens with its name selected, ready to type over.
  useEffect(() => {
    input.current?.focus();
    input.current?.select();
  }, []);

  const add = (duplicate: boolean) =>
    actions.apply(addPage(actions.target(), duplicate ? null : name));
  const close = () => actions.setAddMenu(false);

  return (
    <div className="fe-addmenu" id="fe-addmenu" role="group" aria-label="Add a page">
      <label className="fe-field" htmlFor="fe-newpage">
        <span>Name</span>
        <input
          ref={input}
          id="fe-newpage"
          value={name}
          maxLength={48}
          autoComplete="off"
          onChange={(event) => setName(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault();
              add(false);
            }
            if (event.key === 'Escape') close();
          }}
        />
      </label>
      <button type="button" className="primary" onClick={() => add(false)}>
        Blank page
      </button>
      <button type="button" className="secondary" onClick={() => add(true)}>
        {'Duplicate ' + currentPage.name}
      </button>
      <button type="button" className="ghost" onClick={close}>
        Cancel
      </button>
      <p className="fe-help">
        A blank page starts with Home’s notification and agent-card slots, so agents land in the
        same place.
      </p>
    </div>
  );
}
