// The editor's root in one view (#fe, #fe-schedules or #fe-motion). The save bar, conflict
// banner, preview chip and "now showing" line follow the owner between Face, Schedules and
// Motion: only the root of the view last shown draws them, so they exist once.
import { useLayoutEffect, useRef, type ReactNode } from 'react';
import { useOnShow } from '../../../hooks/useOnShow';
import { useOwnerState } from '../../../hooks/useOwnerState';
import { ConflictBanner } from './ConflictBanner';
import { LiveRegion } from './LiveRegion';
import { NowShowing } from './NowShowing';
import { PreviewChip } from './PreviewChip';
import { SaveBar } from './SaveBar';
import { ROOT_IDS, type EditorView } from './types';
import { useFaceEditor } from './useFaceEditor';

interface Props {
  view: EditorView;
  /** Shown until the face first loads. */
  hint: string;
  children: ReactNode;
}

export function FaceEditorRoot({ view, hint, children }: Props) {
  const editor = useFaceEditor();
  const state = useOwnerState();
  const textScale = state.settings.textScale ?? 1;
  const ref = useRef<HTMLDivElement>(null);
  const current = editor.loaded && editor.view === view && !!editor.draft;

  useOnShow(() => void editor.mount(view, textScale));

  // After each draw: queued focus moves and the field a check points at.
  useLayoutEffect(() => {
    if (current && ref.current) editor.drawn(ref.current);
  });

  return (
    <div
      id={ROOT_IDS[view]}
      ref={ref}
      className="fe"
      aria-busy={editor.loaded ? undefined : 'true'}
      data-dirty={current ? String(editor.isDirty()) : undefined}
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
