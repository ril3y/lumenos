// Motion: show one page for a while when someone steps in front of the Mirror. Saved with the
// face (the same draft, save bar and revision as Face and Schedules).
import { ViewSection } from '../../shell/ViewSection';
import { FaceEditorRoot } from '../face/editor/FaceEditorRoot';
import { Notes } from '../face/editor/Notes';
import { MotionRuleSet } from './MotionRuleSet';

export function MotionView() {
  return (
    <ViewSection aria-labelledby="h-motion">
      <header className="view-head">
        <h1 id="h-motion">Motion</h1>
        <p className="lede">
          Show one page for a while when someone steps in front of the Mirror. Saved with the face.
        </p>
      </header>
      <FaceEditorRoot view="motion" hint="Loading motion…">
        <Notes />
        <div className="fe-rules">
          <MotionRuleSet />
        </div>
      </FaceEditorRoot>
    </ViewSection>
  );
}
