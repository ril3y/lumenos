// Tools for the page being edited: its name, move left/right, duplicate and delete.
import { useMemo } from 'react';
import {
  addPage,
  deletePage,
  movePage,
  MOVE_PAGE_FOCUS,
  renamePage,
} from './editor/commands/pages';
import { ConfirmButton } from './editor/ConfirmButton';
import { CommitInput } from './editor/fields/CommitInput';
import { M } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

export function PageTools() {
  const { doc, pageIndex, currentPage } = useLoadedEditor();
  const actions = useEditorActions();
  const { ref, ...nameField } = useField('pages[' + pageIndex + '].name');
  const count = doc.pages.length;
  const full = count >= M.LIMITS2.pages;
  const run = (command: typeof deletePage) => actions.apply(command(actions.target()));
  const { focusTarget } = actions;
  const moveLeft = useMemo(() => focusTarget(MOVE_PAGE_FOCUS.left), [focusTarget]);
  const moveRight = useMemo(() => focusTarget(MOVE_PAGE_FOCUS.right), [focusTarget]);
  return (
    <div className="fe-pagetools" role="group" aria-label="This page">
      <label className="fe-field" htmlFor="fe-page-name">
        <span>{pageIndex === 0 ? 'Home page name' : 'Page name'}</span>
        <CommitInput
          id="fe-page-name"
          value={currentPage.name}
          maxLength={48}
          autoComplete="off"
          inputRef={ref}
          {...nameField}
          commitOnEnter
          onCommit={(name) => actions.apply(renamePage(actions.target(), name))}
        />
      </label>
      <button
        type="button"
        ref={moveLeft}
        className="secondary"
        disabled={pageIndex <= 1}
        aria-label={'Move ' + currentPage.name + ' left'}
        onClick={() => run((target) => movePage(target, -1))}
      >
        Move left
      </button>
      <button
        type="button"
        ref={moveRight}
        className="secondary"
        disabled={pageIndex === 0 || pageIndex === count - 1}
        aria-label={'Move ' + currentPage.name + ' right'}
        onClick={() => run((target) => movePage(target, 1))}
      >
        Move right
      </button>
      <button
        type="button"
        className="secondary"
        disabled={full}
        onClick={() => run((target) => addPage(target, null))}
      >
        Duplicate
      </button>
      {pageIndex === 0 ? (
        <span className="fe-help">Home shows whenever no schedule or motion rule applies.</span>
      ) : (
        <ConfirmButton
          id={'page-' + currentPage.id}
          label="Delete page"
          sure={'Delete ' + currentPage.name + '?'}
          onConfirm={() => run(deletePage)}
        />
      )}
    </div>
  );
}
