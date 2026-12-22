import { useContext } from 'react';
import { ViewContext, type ViewState } from '../shell/ViewContext';

/** This view's routing state: { id, active, visible, shown }. */
export function useView(): ViewState {
  const view = useContext(ViewContext);
  if (!view) throw new Error('useView must be used inside a registered view');
  return view;
}
