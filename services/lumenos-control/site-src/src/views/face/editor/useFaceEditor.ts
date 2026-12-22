import { useContext } from 'react';
import { FaceEditorContext } from './FaceEditorContext';
import type { FaceEditor } from './FaceEditor';

/** The shared face editor; the calling component re-renders on every editor change. */
export function useFaceEditor(): FaceEditor {
  const value = useContext(FaceEditorContext);
  if (!value) throw new Error('useFaceEditor must be used inside <FaceEditorProvider>');
  return value.editor;
}
