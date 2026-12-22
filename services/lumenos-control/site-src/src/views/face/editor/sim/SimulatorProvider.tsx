// Provides the simulator settings and the cycle positions to the artboard.
import { useContext, type ReactNode } from 'react';
import { EditorActionsContext, SimulatorContext } from '../EditorContext';
import { CycleProvider } from './CycleProvider';
import { useSimulatorState } from './useSimulatorState';

export function SimulatorProvider({ children }: { children: ReactNode }) {
  const actions = useContext(EditorActionsContext);
  if (!actions) throw new Error('SimulatorProvider must be inside the face editor');
  const simulator = useSimulatorState(actions);
  return (
    <SimulatorContext.Provider value={simulator}>
      <CycleProvider>{children}</CycleProvider>
    </SimulatorContext.Provider>
  );
}
