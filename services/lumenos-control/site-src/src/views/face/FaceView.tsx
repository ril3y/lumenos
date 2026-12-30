// Face: arrange what the Mirror shows between your agents' cards, page by page. On laptops the
// glass takes the full height on the left and the pages, simulator and side panel share the
// column beside it, so the editor is one screen; phones stack them with the glass after the pages.
import { ViewSection } from '../../shell/ViewSection';
import { Board } from './Board';
import { CheckPanel } from './CheckPanel';
import { FaceEditorRoot } from './editor/FaceEditorRoot';
import { Notes } from './editor/Notes';
import { PagesBar } from './PagesBar';
import { SidePanel } from './SidePanel';
import { SimControls } from './SimControls';

export function FaceView() {
  return (
    <ViewSection aria-labelledby="h-face" className="fit">
      <h2 id="h-face" className="view-name">
        Face
      </h2>
      <FaceEditorRoot view="face" hint="Loading the face editor…">
        <div className="fe-main">
          <div className="fe-left">
            <Board />
          </div>
          <div className="fe-work">
            <div className="fe-controls">
              <p className="fe-lede">
                Arrange what the Mirror shows between your agents' cards, page by page. Drag boxes
                on the glass; nothing changes on the Mirror until you save.
              </p>
              <PagesBar />
              <SimControls />
              <Notes />
              <CheckPanel />
            </div>
            <SidePanel />
          </div>
        </div>
      </FaceEditorRoot>
    </ViewSection>
  );
}
