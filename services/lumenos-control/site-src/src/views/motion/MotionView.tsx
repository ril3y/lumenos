// Motion: show one page for a while when someone steps in front of the Mirror. Saved with the
// face (the same draft, save bar and revision as Face and Schedules). Two tiles: the rule and the
// sensor it depends on.
import { ViewSection } from '../../shell/ViewSection';
import { FaceEditorRoot } from '../face/editor/FaceEditorRoot';
import { Notes } from '../face/editor/Notes';
import { MotionRuleSet } from './MotionRuleSet';
import { MotionSensorTile } from './MotionSensorTile';

export function MotionView() {
  return (
    <ViewSection aria-labelledby="h-motion" className="fit sched">
      <header className="sched-head">
        <h2 id="h-motion" className="view-name">
          Motion
        </h2>
        <p className="sched-lede">
          Show one page for a while when someone steps in front of the Mirror. Saved with the face.
        </p>
      </header>
      <FaceEditorRoot view="motion" hint="Loading motion…">
        <Notes />
        <div className="sched-grid sched-grid-motion">
          <MotionRuleSet />
          <MotionSensorTile />
        </div>
      </FaceEditorRoot>
    </ViewSection>
  );
}
