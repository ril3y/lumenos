// "Apps": installed apps and the store live in the Apps view; this panel only points there.
export function AppsPanel() {
  return (
    <article className="upd-panel">
      <h2>Apps</h2>
      <p className="hint">
        Apps are installed, turned off and removed in <a href="#apps">Apps</a>.
      </p>
    </article>
  );
}
