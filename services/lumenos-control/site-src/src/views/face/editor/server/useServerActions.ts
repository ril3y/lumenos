// The editor's server work (spec 7): load the face, save it, resolve a conflict, preview it on
// the Mirror, and reset or revert it. A 401 keeps the draft and retries after the next sign-in;
// refusals are shown and point at the field they are about.
import { useMemo, useRef } from 'react';
import { api, ApiError, errorCode, errorText, hasStatus } from '../../../../api/client';
import { describeRefusal } from '../describe';
import { ERR } from '../messages';
import { M, type FaceDoc } from '../model';
import type { DraftAction, DraftState } from '../state/draft';
import type { ServerState } from '../state/server';
import { clearStoredDraft, storedDraftFor } from '../state/storage';
import type { EditorView, FaceReply } from '../types';

/** Stable stores and callbacks the server work needs. */
export interface ServerDeps {
  draft: { dispatch: (action: DraftAction) => void; get: () => DraftState };
  server: { patch: (patch: Partial<ServerState>) => void; get: () => ServerState };
  status: (text: string, tone?: 'info' | 'error') => void;
  signin: (message: string) => void;
  /** Go to (and focus) what a refusal points at. */
  reveal: (at: string) => void;
  /** Show the editor in `view` (and focus what a reveal from another view left pending). */
  show: (view: EditorView) => void;
}

export interface ServerActions {
  mount: (view: EditorView) => void;
  /** Re-read the face without showing the editor (the Mirror page's live view); false on failure. */
  reload: () => Promise<boolean>;
  save: () => void;
  loadTheirs: () => void;
  overwrite: () => void;
  post: (path: string, body: unknown, done: string) => void;
  showOnMirror: () => void;
  clearPreview: () => void;
  revertToSaved: () => void;
  /** The request a 401 interrupted, once (run it after the next sign-in). */
  takePending: () => (() => void) | null;
}

const same = (a: unknown, b: unknown) => M.canonical(a) === M.canonical(b);

export function useServerActions({
  draft,
  server,
  status,
  signin,
  reveal,
  show,
}: ServerDeps): ServerActions {
  const pending = useRef<(() => void) | null>(null);
  const readGeneration = useRef(0);
  const mutating = useRef(false);
  return useMemo(() => {
    const isDirty = () => {
      const { doc } = draft.get();
      const { saved } = server.get();
      return !!doc && !!saved && !same(doc, saved);
    };

    /**
     * Re-read the face. A kept draft over a face saved elsewhere keeps its old base and raises
     * the conflict banner, so Save can never silently overwrite it.
     */
    async function refresh(
      keepDraft = false,
      discardUnchanged?: FaceDoc | null,
      ownRevision?: number,
    ): Promise<void> {
      const generation = ++readGeneration.current;
      const reply = await api<FaceReply>('/owner/face').catch((error: unknown) => {
        if (generation !== readGeneration.current) return null;
        throw error;
      });
      if (!reply) return;
      if (generation !== readGeneration.current) return;
      const saved = M.normalize(reply.face);
      const before = server.get();
      let conflict = before.conflict;
      // Adopt an acknowledged Reset/Revert only as part of this refresh. Publishing
      // its base earlier would persist the old draft under the new revision.
      let base = ownRevision ?? before.base;
      const edited =
        discardUnchanged === undefined ? isDirty() : !same(draft.get().doc, discardUnchanged);
      let doc: FaceDoc | null = keepDraft || edited ? draft.get().doc : null;
      if (doc && base !== undefined && base !== reply.revision && !same(M.normalize(doc), saved)) {
        conflict = true;
        status(ERR.face_revision_changed!, 'error');
      } else base = reply.revision;
      if (!doc) {
        const stored = storedDraftFor(reply.revision);
        if (stored) {
          doc = M.normalize(stored);
          status('Restored your unsaved face draft.');
        }
      }
      if (!doc) conflict = false;
      server.patch({
        loaded: true,
        catalog: reply.catalog,
        revision: reply.revision,
        isDefault: reply.isDefault,
        history: reply.history || [],
        saved,
        savedIds: new Set(
          saved.pages.flatMap((page) => page.containers.map((box) => page.id + '/' + box.id)),
        ),
        clock: reply.mirrorTime ? { ...reply.mirrorTime, at: Date.now() } : null,
        preview:
          reply.preview && reply.preview.active
            ? { ...before.preview, until: Date.now() + reply.preview.expiresInS * 1000 }
            : before.preview,
        conflict,
        base,
        saving: mutating.current,
      });
      draft.dispatch({ type: 'load', doc: M.normalize(doc || saved) });
    }

    /** Run a request: 401 keeps the draft and retries after sign-in; refusals are shown. */
    async function run(work: () => Promise<void>): Promise<void> {
      try {
        await work();
      } catch (error) {
        if (hasStatus(error, 401)) {
          pending.current = () => void run(work);
          signin('Your session ended. Sign in again; your face draft is kept.');
          return;
        }
        const code = errorCode(error);
        if (code === 'face_revision_changed') {
          server.patch({ conflict: true, saving: false });
          status(ERR.face_revision_changed!, 'error');
          return;
        }
        const at = error instanceof ApiError ? error.at : undefined;
        if (at !== undefined && at !== null) {
          const where = String(at);
          draft.dispatch({ type: 'serverAt', at: where });
          reveal(where);
          const { doc } = draft.get();
          const { catalog } = server.get();
          status(doc ? describeRefusal(doc, catalog, { error: code, at: where }) : where, 'error');
          return;
        }
        status((code && ERR[code]) || errorText(error), 'error');
      }
    }

    /** The draft's refusal, shown instead of sending it. */
    function refused(): boolean {
      const { committed } = draft.get();
      const { catalog } = server.get();
      const error = committed && M.validate(committed, catalog);
      if (error && committed) status(describeRefusal(committed, catalog, error), 'error');
      return !!error;
    }

    function save(revision?: number): Promise<void> | undefined {
      if (mutating.current || refused()) return;
      mutating.current = true;
      readGeneration.current++;
      server.patch({ saving: true });
      return run(async () => {
        const body = { revision: revision ?? server.get().base, face: draft.get().doc };
        const reply = await api<{ revision: number }>('/owner/face', 'PUT', body);
        server.patch({ conflict: false, revision: reply.revision, base: reply.revision });
        clearStoredDraft();
        await refresh(true);
        if (!server.get().conflict) status('Saved to the Mirror.');
      }).finally(() => {
        mutating.current = false;
        server.patch({ saving: false });
      });
    }

    return {
      mount(view) {
        show(view);
        refresh(isDirty()).catch((error: unknown) => {
          if (hasStatus(error, 401)) {
            signin('Your session ended. Sign in again to edit the face.');
          } else status(errorText(error) || 'Could not load the face editor.', 'error');
        });
      },

      reload: () =>
        refresh(isDirty()).then(
          () => true,
          (error: unknown) => {
            if (hasStatus(error, 401)) signin('Your session ended. Sign in again.');
            return false;
          },
        ),

      save: () => void save(),

      loadTheirs: () =>
        void run(async () => {
          const reply = await api<FaceReply>('/owner/face');
          server.patch({ conflict: false, revision: reply.revision, base: reply.revision });
          draft.dispatch({
            type: 'commit',
            doc: M.normalize(reply.face),
            announce: 'Loaded the saved face',
            place: { selected: -1 },
          });
          await refresh(true);
          status('Loaded the face saved in the other window. Undo brings your draft back.');
        }),

      overwrite: () =>
        void run(async () => {
          const reply = await api<FaceReply>('/owner/face');
          server.patch({ conflict: false });
          await save(reply.revision);
        }),

      post: (path, body, done) => {
        if (mutating.current) return;
        mutating.current = true;
        readGeneration.current++;
        server.patch({ saving: true });
        void run(async () => {
          const before = draft.get().doc;
          const reply = await api<{ revision: number }>(path, 'POST', body);
          if (!Number.isSafeInteger(reply.revision) || reply.revision < 0)
            throw new Error('The saved revision was not confirmed. Refresh before another change.');
          server.patch({ conflict: false });
          clearStoredDraft();
          await refresh(false, before, reply.revision);
          draft.dispatch({ type: 'keepUndoable', before });
          if (!server.get().conflict)
            status(
              server.get().revision !== reply.revision
                ? 'Your request was saved, then the face changed again. The latest saved face is shown.'
                : done +
                    (!same(draft.get().doc, server.get().saved)
                      ? ' Your unsaved edits are kept.'
                      : ''),
            );
        }).finally(() => {
          mutating.current = false;
          server.patch({ saving: false });
        });
      },

      showOnMirror() {
        if (refused()) return;
        const { doc, view, page } = draft.get();
        if (!doc) return;
        const shown = view === 'face' ? doc.pages[page]! : doc.pages[0]!;
        void run(async () => {
          const reply = await api<{ expiresInS?: number }>('/owner/face/preview', 'POST', {
            face: doc,
            page: shown.id,
          });
          server.patch({
            preview: { until: Date.now() + (reply.expiresInS || 120) * 1000, name: shown.name },
          });
          status(
            'Showing ' +
              shown.name +
              ' on the Mirror for two minutes. Schedules and motion are paused while it shows.',
          );
        });
      },

      clearPreview: () =>
        void run(async () => {
          await api('/owner/face/preview/clear', 'POST', {});
          server.patch({ preview: { ...server.get().preview, until: 0 } });
          status('The Mirror is back to the saved face.');
        }),

      revertToSaved() {
        if (mutating.current) return;
        const { saved } = server.get();
        if (!saved) return;
        draft.dispatch({
          type: 'commit',
          doc: M.clone(saved),
          announce: 'Reverted to saved',
          place: { selected: -1 },
        });
        status('Back to the saved face. Undo restores your draft.');
      },

      takePending() {
        const retry = pending.current;
        pending.current = null;
        return retry;
      },
    };
  }, [draft, server, status, signin, reveal, show]);
}
