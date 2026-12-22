// The week at a glance: one 24 h strip per day (asleep, Home, page times in page colours).
import type { CSSProperties } from 'react';
import { DAYS } from '../face/editor/fields/DayPicker';
import { M } from '../face/editor/model';
import { useFaceEditor } from '../face/editor/useFaceEditor';

const HOURS = ['0:00', '6:00', '12:00', '18:00', '24:00'];
const hhmm = (m: number) =>
  String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(m % 60).padStart(2, '0');

export function WeekStrip() {
  const editor = useFaceEditor();
  const doc = editor.doc;
  const others = doc.pages.slice(1);
  const colour = (id: string | undefined) =>
    Math.max(
      0,
      doc.pages.findIndex((p) => p.id === id),
    );
  return (
    <figure className="fe-week">
      <figcaption>The week at a glance</figcaption>
      <div className="fe-hours" aria-hidden="true">
        {HOURS.map((t) => (
          <span key={t}>{t}</span>
        ))}
      </div>
      {DAYS.map((d) => {
        const segs = M.dayStrip(doc, d);
        const label =
          M.WEEK[d] +
          ': ' +
          segs
            .map((g) => {
              const what =
                g.kind === 'sleep'
                  ? 'asleep'
                  : g.kind === 'window'
                    ? doc.pages[colour(g.page)]?.name
                    : doc.pages[0]!.name;
              return what + ' ' + M.clockText(hhmm(g.from));
            })
            .join(', ');
        return (
          <div key={d} className="fe-strip-row">
            <span className="fe-strip-day">{M.WEEK[d]}</span>
            <div className="fe-strip" role="img" aria-label={label}>
              {segs.map((g) => (
                <i
                  key={g.from}
                  data-kind={g.kind}
                  data-tone={g.kind === 'window' ? String(colour(g.page) % 6) : undefined}
                  style={{ '--from': g.from, '--to': g.to } as CSSProperties}
                />
              ))}
            </div>
          </div>
        );
      })}
      <p className="fe-legend">
        <span data-kind="sleep">Asleep</span>
        <span data-kind="home">{doc.pages[0]!.name}</span>
        {others.map((p) => (
          <span key={p.id} data-kind="window" data-tone={String(colour(p.id) % 6)}>
            {p.name}
          </span>
        ))}
      </p>
    </figure>
  );
}
