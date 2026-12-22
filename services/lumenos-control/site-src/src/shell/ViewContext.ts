// Per-view context. Every view stays mounted (hidden when not shown) so its state survives
// navigation and sign-in, like the old always-present sections.
import { createContext } from 'react';
import type { ViewId } from './routes';

export interface ShowEvent {
  /** Increments on every show of any view (nav click, hash change, restore, sign-in). */
  seq: number;
  /** The view that was shown. */
  view: ViewId;
  /** The shown view was hidden before this show (a real switch, not a re-show). */
  wasHidden: boolean;
}

export interface ViewState {
  id: ViewId;
  /** This view is the one shown (its section is not hidden). */
  active: boolean;
  /** This view is shown AND the owner area is visible (signed in). */
  visible: boolean;
  /** The latest show event; null until the first show. */
  shown: ShowEvent | null;
}

export const ViewContext = createContext<ViewState | null>(null);
