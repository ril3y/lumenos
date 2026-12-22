// The page bar: one tab per page with its rule badges, "+ Add page", the add menu and the tools
// for the page being edited.
import type { KeyboardEvent } from 'react';
import { M } from './editor/model';
import { setPage, toggleAddMenu } from './editor/pages';
import { useFaceEditor } from './editor/useFaceEditor';
import { AddPageMenu } from './AddPageMenu';
import { PageBadges } from './PageBadges';
import { PageTools } from './PageTools';

export function PagesBar() {
  const editor = useFaceEditor();
  const pages = editor.doc.pages;
  const n = pages.length;
  const full = n >= M.LIMITS2.pages;
  const i = editor.page;

  const onKey = (k: number) => (e: KeyboardEvent<HTMLButtonElement>) => {
    const keys: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1, Home: -k, End: n - 1 - k };
    const d = keys[e.key];
    if (d === undefined) return;
    e.preventDefault();
    setPage(editor, (k + d + n) % n);
  };

  return (
    <div className="fe-pages">
      <div className="fe-pagetabs" role="tablist" aria-label="Pages">
        {pages.map((p, k) => (
          <button
            key={p.id}
            type="button"
            role="tab"
            id={'fe-page-' + k}
            className="fe-pagetab"
            aria-selected={String(k === i) as 'true' | 'false'}
            tabIndex={k === i ? 0 : -1}
            data-page={p.id}
            data-at={'pages[' + k + '].id'}
            aria-invalid={editor.invalid('pages[' + k + '].id')}
            onClick={() => setPage(editor, k)}
            onKeyDown={onKey(k)}
          >
            <span className="fe-pagename">{p.name}</span>
            <PageBadges page={p} index={k} />
          </button>
        ))}
        <button
          type="button"
          className="fe-pagetab fe-addpage"
          aria-expanded={String(editor.addMenu) as 'true' | 'false'}
          aria-controls="fe-addmenu"
          disabled={full}
          title={full ? 'Six pages is the most a face holds' : ''}
          onClick={() => toggleAddMenu(editor)}
        >
          + Add page
        </button>
      </div>
      {editor.addMenu && !full ? <AddPageMenu /> : null}
      <PageTools />
    </div>
  );
}
