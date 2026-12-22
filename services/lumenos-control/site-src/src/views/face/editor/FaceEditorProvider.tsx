// Owns the one face editor shared by the Face, Schedules and Motion views: the draft and its
// history, the server state, focus targets and the simulator. Keeps an unsaved draft in session
// storage and retries work a 401 interrupted after the next sign-in.
import { useCallback, useEffect, useMemo, useRef, type ReactNode } from 'react';
import { useSession } from '../../../hooks/useSession';
import { useSignedIn } from '../../../hooks/useSignedIn';
import { useStatus } from '../../../hooks/useStatus';
import { useStore } from '../../../hooks/useStore';
import { boxName, describeRefusal, isMarked } from './describe';
import { EditorActionsContext, FaceEditorContext } from './EditorContext';
import type { EditorActions, FaceEditor } from './editorTypes';
import { M, type Container, type Refusal, type Warning } from './model';
import { useServerActions } from './server/useServerActions';
import { SimulatorProvider } from './sim/SimulatorProvider';
import { draftReducer, initialDraft, type DraftState } from './state/draft';
import { initialServer, serverReducer, type ServerState } from './state/server';
import { clearStoredDraft, storeDraft } from './state/storage';
import { useDraftActions } from './state/useDraftActions';
import type { AppDrag } from './types';
import { useFocusTargets } from './useFocusTargets';

export function FaceEditorProvider({ children }: { children: ReactNode }) {
  const status = useStatus();
  const { signin } = useSession();
  const [draft, dispatchDraft, getDraft] = useStore(draftReducer, initialDraft);
  const [server, patchServer, getServer] = useStore(serverReducer, initialServer);
  const focusTargets = useFocusTargets();
  const appDrag = useRef<AppDrag | null>(null);

  const catalog = useCallback(() => getServer().catalog, [getServer]);
  const draftActions = useDraftActions({
    dispatch: dispatchDraft,
    get: getDraft,
    catalog,
    focus: focusTargets.focus,
    status,
  });
  const draftStore = useMemo(
    () => ({ dispatch: dispatchDraft, get: getDraft }),
    [dispatchDraft, getDraft],
  );
  const serverStore = useMemo(
    () => ({ patch: patchServer, get: getServer }),
    [patchServer, getServer],
  );
  const serverActions = useServerActions({
    draft: draftStore,
    server: serverStore,
    status,
    signin,
    reveal: draftActions.reveal,
    show: draftActions.show,
  });

  // The old 'lumenos:signed-in' listener: run the request a 401 interrupted.
  useSignedIn(() => serverActions.takePending()?.());

  // An unsaved draft survives a reload, tied to the revision it was edited from.
  const { committed } = draft;
  const { saved, base } = server;
  useEffect(() => {
    if (!committed) return;
    if (saved && M.canonical(committed) !== M.canonical(saved)) {
      storeDraft({ revision: base, face: committed });
    } else clearStoredDraft();
  }, [committed, saved, base]);

  const actions = useMemo<EditorActions>(
    () => ({
      ...draftActions,
      ...serverActions,
      catalog,
      focusTarget: focusTargets.register,
      focus: focusTargets.focus,
      status,
      startAppDrag: (drag) => {
        appDrag.current = drag;
      },
      endAppDrag: () => {
        appDrag.current = null;
      },
      appDrag: () => appDrag.current,
    }),
    [draftActions, serverActions, catalog, focusTargets, status],
  );

  // The checks run on committed changes (as each edit is drawn), not on every drag frame.
  const { catalog: known } = server;
  const checks = useMemo<Checks>(
    () =>
      committed
        ? { error: M.validate(committed, known), warnings: M.warnings(committed, known) }
        : { error: null, warnings: [] },
    [committed, known],
  );
  const editor = useMemo(() => snapshot(draft, server, checks), [draft, server, checks]);

  return (
    <EditorActionsContext.Provider value={actions}>
      <FaceEditorContext.Provider value={editor}>
        <SimulatorProvider>{children}</SimulatorProvider>
      </FaceEditorContext.Provider>
    </EditorActionsContext.Provider>
  );
}

interface Checks {
  error: Refusal | null;
  warnings: Warning[];
}

/** The read-only view of the editor that components draw from. */
function snapshot(draft: DraftState, server: ServerState, { error, warnings }: Checks): FaceEditor {
  const { doc, page, undo, redo, serverAt, committed, ...place } = draft;
  const { savedIds, base, ...known } = server;
  const { catalog, saved } = known;
  const currentPage = doc?.pages[page];
  const invalidAt = serverAt || error?.at || null;
  const kindOf = (box: Container) => M.kind(box, catalog);
  return {
    ...place,
    ...known,
    doc,
    serverAt,
    pageIndex: page,
    currentPage,
    boxes: currentPage?.containers ?? [],
    canUndo: undo.length > 0,
    canRedo: redo.length > 0,
    dirty: !!doc && !!saved && M.canonical(doc) !== M.canonical(saved),
    error,
    warnings,
    invalidAt,
    kindOf,
    nameOf: (box) => boxName(box, catalog),
    isNamed: (box) =>
      kindOf(box) !== 'ordinary' || (!!currentPage && savedIds.has(currentPage.id + '/' + box.id)),
    invalid: (at) => (isMarked(at, invalidAt) ? 'true' : undefined),
    describe: (refusal) => (doc ? describeRefusal(doc, catalog, refusal) : refusal.at),
  };
}
