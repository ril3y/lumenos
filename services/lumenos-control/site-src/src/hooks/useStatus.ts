import { useContext } from 'react';
import { StatusContext, type StatusFn } from '../status/StatusContext';

/** The status(text, tone, retry) function. Stable identity. */
export function useStatus(): StatusFn {
  const status = useContext(StatusContext);
  if (!status) throw new Error('useStatus must be used inside <StatusProvider>');
  return status;
}
