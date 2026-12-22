// Props for a field the editor's checks can point at: its `at` (data-at), aria-invalid while a
// check or a server refusal marks it, and a ref so "Show" and refusals can focus it.
import { useMemo } from 'react';
import { useEditorActions, useFaceEditor } from './useFaceEditor';

export function useField(at: string | undefined) {
  const { invalid } = useFaceEditor();
  const { focusTarget } = useEditorActions();
  const ref = useMemo(() => (at ? focusTarget(at) : undefined), [at, focusTarget]);
  return { ref, 'data-at': at, 'aria-invalid': at ? invalid(at) : undefined };
}
