// The week at a glance: one 24 h strip per day (asleep, Home, page times in page colours).
import type { CSSProperties } from 'react';
import { Tile } from '../../components/Tile';
import { DAYS } from '../face/editor/fields/DayPicker';
import { M } from '../face/editor/model';
import { useLoadedEditor } from '../face/editor/useFaceEditor';

const HOURS = ['0:00', '6:00', '12:00', '18:00', '24:00'];
const hhmm = (m: number) =>
  String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');

export function WeekStrip() {
  const { doc } = useLoadedEditor();
  const others = doc.pages.slice(1);
  /** Pages take colours by their place (Home's when unknown). */
  const colour = (id: string | undefined) =>
    Math.max(
      0,
      doc.pages.findIndex((page) => page.id === id),
    );
  return (
    <Tile title="the week" titleId="tile-week" className="sched-tile sched-week">
      <figure className="fe-week tile-scroll">
        <figcaption className="visually-hidden">The week at a glance</figcaption>
        <div className="fe-hours" aria-hidden="true">
          {HOURS.map((t) => (
            <span key={t}>{t}</span>
          ))}
        </div>
        {DAYS.map((day) => {
          const segments = M.dayStrip(doc, day);
          const label =
            M.WEEK[day] +
            ': ' +
            segments
              .map((segment) => {
                const what =
                  segment.kind === 'sleep'
                    ? 'asleep'
                    : segment.kind === 'window'
                      ? doc.pages[colour(segment.page)]?.name
                      : doc.pages[0]!.name;
                return what + ' ' + M.clockText(hhmm(segment.from));
              })
              .join(', ');
          return (
            <div key={day} className="fe-strip-row">
              <span className="fe-strip-day">{M.WEEK[day]}</span>
              <div className="fe-strip" role="img" aria-label={label}>
                {segments.map((segment) => (
                  <i
                    key={segment.from}
                    data-kind={segment.kind}
                    data-tone={
                      segment.kind === 'window' ? String(colour(segment.page) % 6) : undefined
                    }
                    style={{ '--from': segment.from, '--to': segment.to } as CSSProperties}
                  />
                ))}
              </div>
            </div>
          );
        })}
        <p className="fe-legend">
          <span data-kind="sleep">Asleep</span>
          <span data-kind="home">{doc.pages[0]!.name}</span>
          {others.map((page) => (
            <span key={page.id} data-kind="window" data-tone={String(colour(page.id) % 6)}>
              {page.name}
            </span>
          ))}
        </p>
      </figure>
    </Tile>
  );
}
