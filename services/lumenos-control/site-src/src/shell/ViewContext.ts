// Per-view context. Every view stays mounted (hidden when not shown) so its state survives
// navigation and sign-in, like the old always-present sections.
import { createContext } from 'react';
import type { ViewId } from './routes';

/** One show of a view: a nav click, hash change, session restore or sign-in. */
export interface ShowEvent {
  /** The view that was shown. */
  view: ViewId;
  /** The shown view was hidden before this show (a real switch, not a re-show). */
  wasHidden: boolean;
}

export type ShowListener = (event: ShowEvent) => void;

export interface ViewState {
  id: ViewId;
  /** This view is the one shown (its section is not hidden). */
  active: boolean;
  /** This view is shown AND the owner area is visible (signed in). */
  visible: boolean;
  /**
   * Subscribe to show events of every view; they fire once the shown view is on screen.
   * Returns an unsubscribe.
   */
  onShow: (listener: ShowListener) => () => void;
}

export const ViewContext = createContext<ViewState | null>(null);
