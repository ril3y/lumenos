// Owns the one face editor: wires it to the owner site (API, status, sign-in), retries work a
// 401 interrupted after the next sign-in, runs the cycle timer and the Ctrl+Z / Ctrl+Y keys.
import { useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react';
import { api } from '../../../api/client';
import { useSession } from '../../../hooks/useSession';
import { useSignedIn } from '../../../hooks/useSignedIn';
import { useStatus } from '../../../hooks/useStatus';
import { FaceEditor } from './FaceEditor';
import { FaceEditorContext } from './FaceEditorContext';
import { ROOT_IDS } from './types';

const TICK_MS = 250;

export function FaceEditorProvider({ children }: { children: ReactNode }) {
  const status = useStatus();
  const { signin } = useSession();
  const [editor] = useState(() => new FaceEditor({ api, status, signin }));
  const version = useSyncExternalStore(editor.subscribe, editor.getVersion);

  // The old 'lumenos:signed-in' listener: run the request a 401 interrupted.
  useSignedIn(() => {
    editor.takePending()?.();
  });

  useEffect(() => {
    const timer = window.setInterval(editor.tick, TICK_MS);
    return () => window.clearInterval(timer);
  }, [editor]);

  // Undo/redo keys while the editor's view is shown, except in fields and the sign-in form.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const root = document.getElementById(ROOT_IDS[editor.view]);
      if (!root || !root.isConnected || root.closest('[hidden]')) return;
      const target = e.target instanceof Element ? e.target : null;
      if (target?.closest('input,select,textarea,#login')) return;
      const k = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && k === 'z') {
        e.preventDefault();
        if (e.shiftKey) editor.redo();
        else editor.undo();
      } else if ((e.ctrlKey || e.metaKey) && k === 'y') {
        e.preventDefault();
        editor.redo();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [editor]);

  const value = useMemo(() => ({ editor, version }), [editor, version]);
  return <FaceEditorContext.Provider value={value}>{children}</FaceEditorContext.Provider>;
}
