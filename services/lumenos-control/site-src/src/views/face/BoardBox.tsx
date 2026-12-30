// One box on the artboard, drawn like the Mirror would draw it at the simulated text size.
import { useMemo, type CSSProperties, type ReactNode } from 'react';
import { AppSample } from './AppSample';
import { boxPlace } from './editor/describe';
import { M, type AppItem, type Container, type Kind, type LadderView } from './editor/model';
import { availableApps } from './editor/sim/simulator';
import { useCycles, useEditorActions, useLoadedEditor, useSimulator } from './editor/useFaceEditor';

const EDGES = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];

interface Props {
  box: Container;
  selected: boolean;
  /** The simulator shows it right now. */
  shown: boolean;
  crossesKeepClear: boolean;
  invalid: boolean;
  /** Being dragged into another box. */
  blocked: boolean;
  /** Drawn only (the Mirror page's live view): not focusable, no handles. */
  readOnly?: boolean;
}

/** Layer: system slots above every box (toasts win a tie), guides below. */
function zIndex(box: Container, kind: Kind, slot: string | null): number {
  if (kind === 'slot') return 50 + 2 * box.z + (slot === 'toasts' ? 1 : 0);
  return kind === 'guide' ? 5 : 10;
}

export function BoardBox({
  box,
  selected,
  shown,
  crossesKeepClear,
  invalid,
  blocked,
  readOnly = false,
}: Props) {
  const { catalog, currentPage, kindOf, nameOf } = useLoadedEditor();
  const { focusTarget } = useEditorActions();
  const ref = useMemo(
    () => (readOnly ? undefined : focusTarget('box:' + box.id)),
    [focusTarget, box.id, readOnly],
  );
  const { scale, scenario, fadeOf } = useSimulator();
  const cycles = useCycles();
  const kind = kindOf(box);
  const slot = M.slotApp(box, catalog);
  const fit =
    kind === 'ordinary'
      ? M.fit(box, catalog, scale)
      : { shown: box.apps.map((_, j) => j), dropped: [], overflow: false, level: 0 };
  const dropped = new Set(fit.dropped.map((d) => d.i));

  // Footer ladder: draw the level the Mirror settles on, each ladder app at the height the Mirror
  // gives it, with the Mirror's gap, bottom-aligned like the Mirror's band.
  const ladder = kind === 'ordinary' && M.ladderBox(box, catalog);
  const view: LadderView | null = ladder ? M.ladderView(catalog, fit.level) : null;
  const fitted = (app: AppItem): CSSProperties | undefined =>
    view && catalog.ladder?.apps.includes(app.app)
      ? ({ '--ah': M.appHeight(app, catalog, scale, box.w, fit.level) } as CSSProperties)
      : undefined;

  const contentVars: Record<string, string | number> = { '--fade': fadeOf(box.id, currentPage) };
  if (ladder) contentVars['--gap'] = catalog.ladder!.gap[fit.level]!;

  let apps: ReactNode;
  if (slot === 'toasts') {
    apps = (
      <div className="fe-slot-body">{'Up to ' + box.apps[0]?.opts.max + ' notifications'}</div>
    );
  } else if (box.mode === 'cycle') {
    const step = cycles[box.id];
    const active =
      step && step.index !== undefined
        ? step.index
        : availableApps(box, catalog, scale, scenario).indexOf(true);
    contentVars['--xf'] = box.cycle ? box.cycle.crossfadeMs + 'ms' : '0ms';
    apps = box.apps.map((app, j) => (
      <div
        key={app.app}
        className={j === active ? 'fe-layer active' : 'fe-layer'}
        data-app={app.app}
      >
        <div className="fe-fit" data-app={app.app} style={fitted(app)}>
          <AppSample app={app} view={view} />
        </div>
      </div>
    ));
  } else {
    apps = box.apps.map((app, j) => (
      <div
        key={app.app}
        className={dropped.has(j) ? 'fe-app dropped' : 'fe-app'}
        data-app={app.app}
        style={fitted(app)}
      >
        <AppSample app={app} view={view} />
      </div>
    ));
  }

  const tag = [
    kind === 'ordinary' ? box.id : kind === 'guide' ? 'Keep clear' : M.TITLES[slot ?? ''],
  ];
  if (box.mode === 'cycle' && box.cycle) tag.push('cycles ' + box.cycle.dwellS + ' s');
  if (box.visibility.when === 'presence') tag.push('on motion');
  if (fit.dropped.length) {
    tag.push(
      fit.dropped.map((d) => M.TITLES[d.app]).join(', ') +
        ' drop' +
        (fit.dropped.length > 1 ? '' : 's'),
    );
  }

  const className = [
    'fe-box',
    crossesKeepClear && 'warn',
    fit.overflow && 'overflow',
    invalid && 'invalid',
    blocked && 'blocked',
  ]
    .filter(Boolean)
    .join(' ');
  const label =
    nameOf(box) + ', ' + box.apps.map((app) => M.TITLES[app.app] || app.app).join(', ') + '. ';

  return (
    <div
      ref={ref}
      className={className}
      data-kind={kind}
      data-slot={slot ?? undefined}
      data-id={box.id}
      data-mode={box.mode}
      data-hidden-now={String(!shown)}
      {...(readOnly
        ? {}
        : {
            role: 'button',
            tabIndex: 0,
            'aria-pressed': selected ? 'true' : 'false',
            'aria-label': label + boxPlace(box),
          })}
      style={
        {
          '--x': box.x,
          '--y': box.y,
          '--w': box.w,
          '--h': box.h,
          '--zi': zIndex(box, kind, slot),
        } as CSSProperties
      }
    >
      <div
        className={shown ? 'fe-content' : 'fe-content off'}
        data-align={box.align}
        data-ladder={ladder ? '' : undefined}
        data-fit={ladder ? String(fit.level) : undefined}
        style={contentVars as CSSProperties}
      >
        {apps}
      </div>
      {readOnly ? null : (
        <>
          <span className="fe-tag">{tag.join(' · ')}</span>
          {EDGES.map((edge) => (
            <span key={edge} className="fe-h" data-edge={edge} aria-hidden="true" />
          ))}
        </>
      )}
    </div>
  );
}
