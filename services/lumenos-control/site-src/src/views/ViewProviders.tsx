// Providers shared by several views, wrapped around all of them. The face editor's shared
// draft (Face, Schedules and Motion edit one document with one save bar) belongs here.
import type { ReactNode } from 'react';

export function ViewProviders({ children }: { children: ReactNode }) {
  return <>{children}</>;
}
