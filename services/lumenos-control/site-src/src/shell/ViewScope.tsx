// Supplies one view's ViewContext (its id, whether it is shown, the show-event subscription).
import { useMemo, type ReactNode } from 'react';
import type { ViewId } from './routes';
import { ViewContext, type ViewState } from './ViewContext';

interface Props {
  id: ViewId;
  current: ViewId;
  ownerVisible: boolean;
  onShow: ViewState['onShow'];
  children: ReactNode;
}

export function ViewScope({ id, current, ownerVisible, onShow, children }: Props) {
  const active = current === id;
  const value = useMemo<ViewState>(
    () => ({ id, active, visible: active && ownerVisible, onShow }),
    [id, active, ownerVisible, onShow],
  );
  return <ViewContext.Provider value={value}>{children}</ViewContext.Provider>;
}
