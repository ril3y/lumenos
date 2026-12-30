// Gives the face editor's artboard a read-only view of the saved face: inside it, the editor's
// snapshot is the saved face on the live (or previewed) page, and the simulator is this view's
// own, driven by the scene (awake, presence, agent overlay, text size) instead of SimControls.
// The editor's draft and simulator are never touched.
import { useEffect, useMemo, useRef, type ReactNode } from 'react';
import { FaceEditorContext, SimulatorContext } from '../face/editor/EditorContext';
import type { FaceEditor } from '../face/editor/editorTypes';
import type { Catalog, FaceDoc } from '../face/editor/model';
import { CycleProvider } from '../face/editor/sim/CycleProvider';
import { useSimulatorState, type SimulatorTarget } from '../face/editor/sim/useSimulatorState';
import { useFaceEditor } from '../face/editor/useFaceEditor';
import type { Scene } from './liveState';

interface Props {
  face: FaceDoc;
  scene: Scene;
  /** The text size drawn. */
  scale: number;
  children: ReactNode;
}

export function LiveFace({ face, scene, scale, children }: Props) {
  const editor = useFaceEditor();
  const drawn = useRef<{ face: FaceDoc; page: number; catalog: Catalog }>({
    face,
    page: scene.page,
    catalog: editor.catalog,
  });
  useEffect(() => {
    drawn.current = { face, page: scene.page, catalog: editor.catalog };
  });
  const source = useMemo<SimulatorTarget>(
    () => ({
      target: () => {
        const { face: doc, page, catalog } = drawn.current;
        return { doc, page, selected: -1, catalog };
      },
    }),
    [],
  );
  const simulator = useSimulatorState(source);
  const { setScale, setSituation, setOverlay, togglePlay, play } = simulator;

  useEffect(() => setScale(scale), [scale, setScale]);
  useEffect(
    () => setSituation(scene.awake, scene.presence),
    [scene.awake, scene.presence, setSituation],
  );
  useEffect(() => setOverlay(scene.overlay), [scene.overlay, setOverlay]);
  // Boxes that cycle apps keep cycling, as on the Mirror.
  useEffect(() => {
    if (!play) togglePlay();
  }, [play, togglePlay]);

  const snapshot = useMemo<FaceEditor>(() => {
    const currentPage = face.pages[scene.page];
    return {
      ...editor,
      doc: face,
      pageIndex: scene.page,
      currentPage,
      boxes: currentPage?.containers ?? [],
      selected: -1,
      warnings: [],
      error: null,
      serverAt: null,
      invalidAt: null,
      invalid: () => undefined,
      isNamed: () => true,
    };
  }, [editor, face, scene.page]);

  return (
    <FaceEditorContext.Provider value={snapshot}>
      <SimulatorContext.Provider value={simulator}>
        <CycleProvider>{children}</CycleProvider>
      </SimulatorContext.Provider>
    </FaceEditorContext.Provider>
  );
}
