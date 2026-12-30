// Face: arrange what the Mirror shows between your agents' cards, page by page.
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
    <ViewSection aria-labelledby="h-face">
      <header className="view-head">
        <h2 id="h-face" className="view-name">
          Face
        </h2>
        <p className="lede">
          Arrange what the Mirror shows between your agents' cards, page by page. Drag boxes on the
          glass; nothing changes on the Mirror until you save.
        </p>
      </header>
      <FaceEditorRoot view="face" hint="Loading the face editor…">
        <PagesBar />
        <SimControls />
        <div className="fe-main">
          <div className="fe-left">
            <Board />
            <Notes />
            <CheckPanel />
          </div>
          <SidePanel />
        </div>
      </FaceEditorRoot>
    </ViewSection>
  );
}
