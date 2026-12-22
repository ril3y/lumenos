import type { ComponentType } from 'react';
import type { IconName } from '../components/Icon';
import type { ViewId } from '../shell/routes';

/** One entry of the view registry: a nav link plus the component that renders the view. */
export interface ViewDefinition {
  id: ViewId;
  /** Nav link text (also its accessible name). */
  label: string;
  icon: IconName;
  /** Renders <ViewSection …> as its root. */
  Component: ComponentType;
}
