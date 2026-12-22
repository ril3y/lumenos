// Play cycles: every 250 ms, advance the boxes that show one app at a time. Only boxes on the
// artboard read the result, so a tick redraws nothing else. Cycling restarts from each box's
// first app when Play or the sample data changes and when another page is edited.
import { useContext, useEffect, useEffectEvent, useState, type ReactNode } from 'react';
import { pageDoc } from '../commands/outcome';
import { CycleContext, FaceEditorContext, SimulatorContext } from '../EditorContext';
import { M, type CycleState } from '../model';
import { availableApps } from './simulator';

const TICK_MS = 250;
const NONE: Readonly<Record<string, CycleState>> = {};

interface Cycles {
  /** Which run of cycling these positions belong to (epoch and page id). */
  run: string;
  byId: Readonly<Record<string, CycleState>>;
}

const same = (a: CycleState | undefined, b: CycleState) =>
  !!a && a.index === b.index && a.since === b.since && a.paused === b.paused;

export function CycleProvider({ children }: { children: ReactNode }) {
  const editor = useContext(FaceEditorContext);
  const simulator = useContext(SimulatorContext);
  const [cycles, setCycles] = useState<Cycles>({ run: '', byId: NONE });
  const page = editor?.currentPage;
  const run = `${simulator?.cycleEpoch}|${page?.id}`;
  const playing = !!simulator?.play && !!page;

  const tick = useEffectEvent(() => {
    if (!editor?.doc || !simulator || !page) return;
    const { catalog } = editor;
    const doc = pageDoc(editor.doc, editor.pageIndex);
    const foreground = simulator.overlay === 'main';
    const now = performance.now();
    const before = cycles.run === run ? cycles.byId : NONE;
    const next = { ...before };
    let changed = false;
    for (const box of page.containers) {
      if (box.mode !== 'cycle' || !box.cycle || M.kind(box, catalog) !== 'ordinary') continue;
      const paused =
        !simulator.awake ||
        simulator.overlay === 'stage' ||
        M.yielded(box, doc, catalog, foreground);
      const available = availableApps(box, catalog, simulator.scale, simulator.scenario);
      const step = M.cycleStep(before[box.id], now, available, paused, box.cycle.dwellS * 1000);
      if (!same(before[box.id], step)) changed = true;
      next[box.id] = step;
    }
    if (changed || cycles.run !== run) setCycles({ run, byId: next });
  });

  useEffect(() => {
    if (!playing) return;
    const timer = window.setInterval(tick, TICK_MS);
    return () => window.clearInterval(timer);
  }, [playing]);

  const value = playing && cycles.run === run ? cycles.byId : NONE;
  return <CycleContext.Provider value={value}>{children}</CycleContext.Provider>;
}
