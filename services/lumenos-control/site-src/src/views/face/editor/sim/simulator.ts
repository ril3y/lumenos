// The simulated Mirror under the artboard (never saved): text size, sample data, awake or
// asleep, presence, agent overlays and cycle playback; plus how boxes fade as these change.
import { M, type Catalog, type Container, type Page, type PageDoc, type Scenario } from '../model';
import type { Overlay, Presence } from '../types';

export interface SimSettings {
  scale: number;
  scenario: Scenario;
  awake: boolean;
  presence: Presence;
  overlay: Overlay;
  play: boolean;
}

/** Fade durations per box id, for the page drawn when they were set. */
export interface Fades {
  page: Page | null;
  byId: Readonly<Record<string, string>>;
}

export interface SimulatorState extends SimSettings {
  /** The text size starts at the owner's Display setting, once. */
  booted: boolean;
  fades: Fades;
  /** Bumps when cycling restarts from the first app (Play, sample data). */
  cycleEpoch: number;
}

export const initialSimulator = (): SimulatorState => ({
  booted: false,
  scale: 1,
  scenario: 'typical',
  awake: true,
  presence: 'present',
  overlay: 'none',
  play: false,
  fades: { page: null, byId: {} },
  cycleEpoch: 0,
});

/** Why visibility changed: sleep fades 700 ms, yielding 300 ms, presence at the box's times. */
export type FadeReason = 'sleep' | 'yield' | 'presence';

/** Whether the simulator shows `box` (spec 5: awake, not under the Stage, not yielded…). */
export function isShown(box: Container, page: PageDoc, catalog: Catalog, sim: SimSettings) {
  const yielded = M.yielded(box, page, catalog, sim.overlay === 'main');
  return M.shown(box, {
    awake: sim.awake,
    quiet: false,
    stage: sim.overlay === 'stage',
    yielded,
    sig: sim.presence,
  });
}

/** The fades for the boxes whose visibility changes from `before` to `after`. */
export function fadesFor(
  page: PageDoc,
  catalog: Catalog,
  before: SimSettings,
  after: SimSettings,
  reason: FadeReason,
): Record<string, string> {
  const fades: Record<string, string> = {};
  for (const box of page.containers) {
    const showing = isShown(box, page, catalog, after);
    if (showing === isShown(box, page, catalog, before)) continue;
    const yielded = M.yielded(box, page, catalog, after.overlay === 'main');
    const ms =
      reason === 'sleep'
        ? 700
        : reason === 'yield' || yielded
          ? 300
          : M.fadeMs(box.visibility, showing);
    fades[box.id] = ms + 'ms';
  }
  return fades;
}

/** Which of a box's apps have sample data and are not dropped (cycle skip rules). */
export function availableApps(
  box: Container,
  catalog: Catalog,
  scale: number,
  scenario: Scenario,
): boolean[] {
  const fit = M.fit(box, catalog, scale);
  return box.apps.map(
    (app, j) => M.hasData(app.app, scenario) && !fit.dropped.some((d) => d.i === j),
  );
}
