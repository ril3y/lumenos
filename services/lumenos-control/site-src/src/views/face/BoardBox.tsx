// One box on the artboard, drawn like the Mirror would draw it at the simulated text size.
import type { CSSProperties, ReactNode } from 'react';
import { AppSample } from './AppSample';
import { M, type AppItem, type Container, type LadderView } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

const EDGES = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];

interface Props {
  c: Container;
  index: number;
  warn: boolean;
  invalid: boolean;
}

/** Layer: system slots above every box (toasts win a tie), guides below. */
function zIndex(c: Container, kind: string, slot: string | null): number {
  if (kind === 'slot') return 50 + 2 * c.z + (slot === 'toasts' ? 1 : 0);
  return kind === 'guide' ? 5 : 10;
}

export function BoardBox({ c, index, warn, invalid }: Props) {
  const editor = useFaceEditor();
  const { catalog, scale } = editor;
  const k = editor.kind(c);
  const slot = M.slotApp(c, catalog);
  const f =
    k === 'ordinary'
      ? M.fit(c, catalog, scale)
      : { shown: c.apps.map((_, j) => j), dropped: [], overflow: false, level: 0 };
  const dropped = new Set(f.dropped.map((d) => d.i));
  const on = editor.isShown(c);
  const blocked = editor.drag?.id === c.id && editor.drag.blocked;

  // Footer ladder: draw the level the Mirror settles on, each ladder app at the height the Mirror
  // gives it, with the Mirror's gap, bottom-aligned like the Mirror's band.
  const ladder = k === 'ordinary' && M.ladderBox(c, catalog);
  const view: LadderView | null = ladder ? M.ladderView(catalog, f.level) : null;
  const fitted = (a: AppItem): CSSProperties | undefined =>
    view && catalog.ladder?.apps.includes(a.app)
      ? ({ '--ah': M.appHeight(a, catalog, scale, c.w, f.level) } as CSSProperties)
      : undefined;

  const contentVars: Record<string, string | number> = { '--fade': editor.fades[c.id] ?? '0ms' };
  if (ladder) contentVars['--gap'] = catalog.ladder!.gap[f.level]!;

  let apps: ReactNode;
  if (slot === 'toasts') {
    apps = <div className="fe-slot-body">{'Up to ' + c.apps[0]?.opts.max + ' notifications'}</div>;
  } else if (c.mode === 'cycle') {
    const avail = editor.avails(c);
    const st = editor.cyc[c.id];
    const cur = st && st.index !== undefined ? st.index : avail.indexOf(true);
    contentVars['--xf'] = c.cycle ? c.cycle.crossfadeMs + 'ms' : '0ms';
    apps = c.apps.map((a, j) => (
      <div key={j} className={j === cur ? 'fe-layer active' : 'fe-layer'} data-app={a.app}>
        <div className="fe-fit" data-app={a.app} style={fitted(a)}>
          <AppSample a={a} view={view} />
        </div>
      </div>
    ));
  } else {
    apps = c.apps.map((a, j) => (
      <div
        key={j}
        className={dropped.has(j) ? 'fe-app dropped' : 'fe-app'}
        data-app={a.app}
        style={fitted(a)}
      >
        <AppSample a={a} view={view} />
      </div>
    ));
  }

  const bits = [k === 'ordinary' ? c.id : k === 'guide' ? 'Keep clear' : M.TITLES[slot ?? '']];
  if (c.mode === 'cycle' && c.cycle) bits.push('cycles ' + c.cycle.dwellS + ' s');
  if (c.visibility.when === 'presence') bits.push('on motion');
  if (f.dropped.length) {
    bits.push(
      f.dropped.map((d) => M.TITLES[d.app]).join(', ') +
        ' drop' +
        (f.dropped.length > 1 ? '' : 's'),
    );
  }

  const className = ['fe-box', warn && 'warn', f.overflow && 'overflow', invalid && 'invalid']
    .concat(blocked ? ['blocked'] : [])
    .filter(Boolean)
    .join(' ');
  const label =
    editor.nameOf(c) + ', ' + c.apps.map((a) => M.TITLES[a.app] || a.app).join(', ') + '. ';

  return (
    <div
      className={className}
      data-kind={k}
      data-slot={slot ?? undefined}
      data-id={c.id}
      data-mode={c.mode}
      data-hidden-now={String(!on)}
      role="button"
      tabIndex={0}
      aria-pressed={String(index === editor.sel) as 'true' | 'false'}
      aria-label={label + editor.where(c)}
      style={
        {
          '--x': c.x,
          '--y': c.y,
          '--w': c.w,
          '--h': c.h,
          '--zi': zIndex(c, k, slot),
        } as CSSProperties
      }
    >
      <div
        className={on ? 'fe-content' : 'fe-content off'}
        data-align={c.align}
        data-ladder={ladder ? '' : undefined}
        data-fit={ladder ? String(f.level) : undefined}
        style={contentVars as CSSProperties}
      >
        {apps}
      </div>
      <span className="fe-tag">{bits.join(' · ')}</span>
      {EDGES.map((e) => (
        <span key={e} className="fe-h" data-edge={e} aria-hidden="true" />
      ))}
    </div>
  );
}
