// Schedules: when the face sleeps and when another page shows, on the Mirror's own clock.
// Saved with the face (the same draft, save bar and revision as Face and Motion). On laptops it is
// one screen of three tiles (sleep time, page times, the week); a long tile scrolls inside itself.
import { ViewSection } from '../../shell/ViewSection';
import { FaceEditorRoot } from '../face/editor/FaceEditorRoot';
import { Notes } from '../face/editor/Notes';
import { PageTimes } from './PageTimes';
import { SleepTime } from './SleepTime';
import { WeekStrip } from './WeekStrip';

export function SchedulesView() {
  return (
    <ViewSection aria-labelledby="h-schedules" className="fit sched">
      <header className="sched-head">
        <h2 id="h-schedules" className="view-name">
          Schedules
        </h2>
        <p className="sched-lede">
          Choose when the face sleeps and when another page shows, on the Mirror's own clock. Saved
          with the face.
        </p>
      </header>
      <FaceEditorRoot view="schedules" hint="Loading schedules…">
        <Notes />
        <div className="sched-grid">
          <SleepTime />
          <PageTimes />
          <WeekStrip />
        </div>
      </FaceEditorRoot>
    </ViewSection>
  );
}
