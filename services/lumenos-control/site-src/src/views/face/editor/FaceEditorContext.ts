// Context for the one face editor shared by the Face, Schedules and Motion views.
import { createContext } from 'react';
import type { FaceEditor } from './FaceEditor';

export interface FaceEditorValue {
  editor: FaceEditor;
  /** Changes whenever the editor asks React to draw, so consumers re-render. */
  version: number;
}

export const FaceEditorContext = createContext<FaceEditorValue | null>(null);
