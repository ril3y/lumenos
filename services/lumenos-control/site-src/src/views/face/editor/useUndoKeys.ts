// Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y while an editor view is shown, except in fields and the
// sign-in form.
import { useEffect } from 'react';
import { useEditorActions } from './useFaceEditor';

export function useUndoKeys(enabled: boolean): void {
  const { undo, redo } = useEditorActions();
  useEffect(() => {
    if (!enabled) return;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('input,select,textarea,#login')) return;
      if (!event.ctrlKey && !event.metaKey) return;
      const key = event.key.toLowerCase();
      if (key === 'z') {
        event.preventDefault();
        if (event.shiftKey) redo();
        else undo();
      } else if (key === 'y') {
        event.preventDefault();
        redo();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [enabled, undo, redo]);
}
