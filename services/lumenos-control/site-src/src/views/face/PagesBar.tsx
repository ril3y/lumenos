// The page bar: one tab per page with its rule badges, "+ Add page", the add menu and the tools
// for the page being edited.
import { AddPageMenu } from './AddPageMenu';
import { M } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { PageBadges } from './PageBadges';
import { PageTab } from './PageTab';
import { PageTools } from './PageTools';

export function PagesBar() {
  const { doc, pageIndex, addMenuOpen } = useLoadedEditor();
  const { setPage, setAddMenu } = useEditorActions();
  const pages = doc.pages;
  const count = pages.length;
  const full = count >= M.LIMITS2.pages;

  /** Arrows, Home and End move between the page tabs. */
  const step = (from: number, key: string) => {
    const moves: Record<string, number> = {
      ArrowRight: 1,
      ArrowLeft: -1,
      Home: -from,
      End: count - 1 - from,
    };
    const by = moves[key];
    if (by === undefined) return false;
    setPage((from + by + count) % count);
    return true;
  };

  return (
    <div className="fe-pages">
      <div className="fe-pagetabs" role="tablist" aria-label="Pages">
        {pages.map((page, index) => (
          <PageTab
            key={page.id}
            page={page}
            index={index}
            selected={index === pageIndex}
            onSelect={() => setPage(index)}
            onStep={(key) => step(index, key)}
          >
            <PageBadges page={page} index={index} />
          </PageTab>
        ))}
        <button
          type="button"
          className="fe-pagetab fe-addpage"
          aria-expanded={addMenuOpen ? 'true' : 'false'}
          aria-controls="fe-addmenu"
          disabled={full}
          title={full ? 'Six pages is the most a face holds' : ''}
          onClick={() => setAddMenu(!addMenuOpen)}
        >
          + Add page
        </button>
      </div>
      {addMenuOpen && !full ? <AddPageMenu /> : null}
      <PageTools />
    </div>
  );
}
