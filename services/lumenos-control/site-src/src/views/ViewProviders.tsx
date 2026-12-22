// Providers shared by several views, wrapped around all of them. The face editor's shared
// draft (Face, Schedules and Motion edit one document with one save bar) lives here.
import type { ReactNode } from 'react';
import { FaceEditorProvider } from './face/editor/FaceEditorProvider';

export function ViewProviders({ children }: { children: ReactNode }) {
  return <FaceEditorProvider>{children}</FaceEditorProvider>;
}
