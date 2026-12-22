// Supplies one view's ViewContext (its id, whether it is shown, the latest show event).
import { useMemo, type ReactNode } from 'react';
import type { ViewId } from './routes';
import { ViewContext, type ShowEvent, type ViewState } from './ViewContext';

interface Props {
  id: ViewId;
  shown: ShowEvent;
  ownerVisible: boolean;
  children: ReactNode;
}

export function ViewScope({ id, shown, ownerVisible, children }: Props) {
  const active = shown.view === id;
  const value = useMemo<ViewState>(
    () => ({ id, active, visible: active && ownerVisible, shown }),
    [id, active, ownerVisible, shown],
  );
  return <ViewContext.Provider value={value}>{children}</ViewContext.Provider>;
}
