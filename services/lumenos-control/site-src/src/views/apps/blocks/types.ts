// What every block component receives. Blocks never call the API themselves: they ask for a
// fixed platform verb through `act`, and the server decides.
import type { AppVerb, InstalledApp, PanelBlock } from '../types';

export type Act = (
  verb: AppVerb,
  args: Record<string, unknown>,
  /** The result line on success. */
  done: string,
) => Promise<boolean>;

export interface BlockProps {
  app: InstalledApp;
  block: PanelBlock;
  busy: boolean;
  act: Act;
}
