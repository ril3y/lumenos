// The face editor's contexts. The snapshot changes with every edit; the actions never change;
// the simulator and the cycle timer have their own contexts so a cycle tick (every 250 ms
// while playing) redraws only the boxes on the artboard.
import { createContext } from 'react';
import type { EditorActions, FaceEditor } from './editorTypes';
import type { CycleState } from './model';
import type { SimulatorValue } from './sim/useSimulatorState';

export const FaceEditorContext = createContext<FaceEditor | null>(null);
export const EditorActionsContext = createContext<EditorActions | null>(null);
export const SimulatorContext = createContext<SimulatorValue | null>(null);
/** Cycle position per box id while Play cycles is on. */
export const CycleContext = createContext<Readonly<Record<string, CycleState>>>({});
