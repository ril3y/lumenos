// Sample content for one app in a box, from the simulator's sample data.
import type { CSSProperties } from 'react';
import { M, type AppItem, type LadderView } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';
import { TideCurve } from './TideCurve';

interface Props {
  a: AppItem;
  /** The footer-ladder level being drawn, for forecast and tides. */
  view: LadderView | null;
}

export function AppSample({ a, view }: Props) {
  const editor = useFaceEditor();
  const scenario = editor.scenario;
  const s = M.SAMPLES[scenario];
  const o = a.opts || {};
  switch (a.app) {
    case 'clock':
      return (
        <div className="s-clock" data-size={o.size === undefined ? undefined : String(o.size)}>
          {o.format === '24h' && scenario === 'longest' ? '00:58' : s.clock}
          {o.format === '12h' ? <small>{scenario === 'longest' ? 'PM' : 'AM'}</small> : null}
        </div>
      );
    case 'greeting':
      return <div className="s-greet">{s.greeting}</div>;
    case 'date':
      return (
        <div className="s-date">
          {o.style === 'short'
            ? s.date.replace(/^(\w{3})\w*, (\w{3})\w* (\d+)$/, '$1, $2 $3')
            : s.date}
        </div>
      );
    case 'brief':
      return (
        <div className="s-brief" style={{ '--lines': Number(o.lines) } as CSSProperties}>
          {s.brief.length ? (
            s.brief.slice(0, Number(o.lines)).map((t, k) => <p key={k}>{t}</p>)
          ) : (
            <p className="s-none">No brief yet</p>
          )}
        </div>
      );
    case 'weather-now':
      return s.weather ? (
        <div className="s-wx">
          <b>{s.weather.temp}</b>
          {o.showDescription ? <span>{s.weather.desc}</span> : null}
          {o.showRange ? <small>{s.weather.range}</small> : null}
        </div>
      ) : (
        <div className="s-wx s-none">
          <b>—</b>
          <span>Conditions not live</span>
        </div>
      );
    case 'forecast': {
      const v = view || M.ladderView(editor.catalog, 0);
      if (!s.forecast) return <div className="s-none s-date">Forecast unavailable</div>;
      return (
        <div className="s-fc">
          {s.forecast.slice(0, Math.min(Number(o.days), v.days)).map(([d, hi, lo, icon]) => (
            <div key={d}>
              <span>{d}</span>
              {v.icons ? <i aria-hidden="true">{icon}</i> : null}
              <b>{hi}</b>
              {v.lows ? <small>{lo}</small> : null}
            </div>
          ))}
        </div>
      );
    }
    case 'tides': {
      const v = view || M.ladderView(editor.catalog, 0);
      if (!s.tides) return <div className="s-none s-date">Tides unavailable</div>;
      return (
        <div className="s-tide" data-one-line={String(v.oneLine)}>
          {o.showCurve ? <TideCurve /> : null}
          <span>{s.tides.label}</span>
          {v.station ? <small>{s.tides.sub}</small> : null}
        </div>
      );
    }
    case 'wordmark':
      return <div className="s-mark">LumenOS</div>;
    default:
      return <div />;
  }
}
