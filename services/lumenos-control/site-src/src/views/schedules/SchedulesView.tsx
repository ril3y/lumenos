// Schedules: when the face sleeps and when another page shows, on the Mirror's own clock.
// Saved with the face (the same draft, save bar and revision as Face and Motion).
import { ViewSection } from '../../shell/ViewSection';
import { FaceEditorRoot } from '../face/editor/FaceEditorRoot';
import { Notes } from '../face/editor/Notes';
import { PageTimes } from './PageTimes';
import { SleepTime } from './SleepTime';
import { WeekStrip } from './WeekStrip';

export function SchedulesView() {
  return (
    <ViewSection aria-labelledby="h-schedules">
      <header className="view-head">
        <h2 id="h-schedules" className="view-name">
          Schedules
        </h2>
        <p className="lede">
          Choose when the face sleeps and when another page shows, on the Mirror's own clock. Saved
          with the face.
        </p>
      </header>
      <FaceEditorRoot view="schedules" hint="Loading schedules…">
        <Notes />
        <div className="fe-rules">
          <div className="fe-rules-grid">
            <div className="fe-rules-col">
              <SleepTime />
              <PageTimes />
            </div>
            <WeekStrip />
          </div>
        </div>
      </FaceEditorRoot>
    </ViewSection>
  );
}
