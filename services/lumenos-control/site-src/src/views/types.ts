import type { ComponentType } from 'react';
import type { ViewId } from '../shell/routes';

/** One entry of the view registry: its name (the sub-tab label) and the component that renders it. */
export interface ViewDefinition {
  id: ViewId;
  /** Sub-tab text (also its accessible name) where the view is one tab of a section. */
  label: string;
  /** Renders <ViewSection …> as its root. */
  Component: ComponentType;
}
