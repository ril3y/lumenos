// Hooks for the face editor's components.
import { useContext } from 'react';
import {
  CycleContext,
  EditorActionsContext,
  FaceEditorContext,
  SimulatorContext,
} from './EditorContext';
import type { EditorActions, FaceEditor, LoadedFaceEditor } from './editorTypes';
import type { SimulatorValue } from './sim/useSimulatorState';

/** The editor's state (the face may not have loaded yet). */
export function useFaceEditor(): FaceEditor {
  const editor = useContext(FaceEditorContext);
  if (!editor) throw new Error('useFaceEditor must be used inside <FaceEditorProvider>');
  return editor;
}

/** The editor's state inside an editor root, where the face has loaded. */
export function useLoadedEditor(): LoadedFaceEditor {
  const editor = useFaceEditor();
  if (!editor.doc || !editor.currentPage) throw new Error('The face has not loaded yet');
  return editor as LoadedFaceEditor;
}

/** The editor's actions; they never change, so using them alone never redraws. */
export function useEditorActions(): EditorActions {
  const actions = useContext(EditorActionsContext);
  if (!actions) throw new Error('useEditorActions must be used inside <FaceEditorProvider>');
  return actions;
}

export function useSimulator(): SimulatorValue {
  const simulator = useContext(SimulatorContext);
  if (!simulator) throw new Error('useSimulator must be used inside <FaceEditorProvider>');
  return simulator;
}

/** Cycle positions per box id while Play cycles is on. */
export function useCycles() {
  return useContext(CycleContext);
}
