// The editor's root in one view (#fe, #fe-schedules or #fe-motion). The save bar, conflict
// banner, preview chip and "now showing" line follow the owner between Face, Schedules and
// Motion: only the root of the view last shown draws them, so they exist once.
import type { ReactNode } from 'react';
import { useOnShow } from '../../../hooks/useOnShow';
import { useOwnerState } from '../../../hooks/useOwnerState';
import { useView } from '../../../hooks/useView';
import { ConflictBanner } from './ConflictBanner';
import { LiveRegion } from './LiveRegion';
import { NowShowing } from './NowShowing';
import { PreviewChip } from './PreviewChip';
import { SaveBar } from './SaveBar';
import { ROOT_IDS, type EditorView } from './types';
import { useEditorActions, useFaceEditor, useSimulator } from './useFaceEditor';
import { useUndoKeys } from './useUndoKeys';

interface Props {
  view: EditorView;
  /** Shown until the face first loads. */
  hint: string;
  children: ReactNode;
}

export function FaceEditorRoot({ view, hint, children }: Props) {
  const editor = useFaceEditor();
  const { mount } = useEditorActions();
  const { boot } = useSimulator();
  const { visible } = useView();
  const textScale = useOwnerState().settings.textScale ?? 1;
  const current = editor.loaded && editor.view === view && !!editor.doc;

  useOnShow(() => {
    boot(textScale);
    mount(view);
  });
  useUndoKeys(visible && editor.view === view);

  return (
    <div
      id={ROOT_IDS[view]}
      className="fe"
      aria-busy={editor.loaded ? undefined : 'true'}
      data-dirty={current ? String(editor.dirty) : undefined}
    >
      {!editor.loaded ? <p className="hint">{hint}</p> : null}
      {current ? (
        <>
          <SaveBar />
          <ConflictBanner />
          <PreviewChip />
          <NowShowing />
          {children}
          <LiveRegion />
        </>
      ) : null}
    </div>
  );
}
