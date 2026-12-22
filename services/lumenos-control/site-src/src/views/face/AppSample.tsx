// Sample content for one app in a box, from the simulator's sample data.
import type { CSSProperties } from 'react';
import { M, type AppItem, type LadderView } from './editor/model';
import { useFaceEditor, useSimulator } from './editor/useFaceEditor';
import { TideCurve } from './TideCurve';

interface Props {
  app: AppItem;
  /** The footer-ladder level being drawn, for forecast and tides. */
  view: LadderView | null;
}

export function AppSample({ app, view }: Props) {
  const { catalog } = useFaceEditor();
  const { scenario } = useSimulator();
  const sample = M.SAMPLES[scenario];
  const options = app.opts || {};
  switch (app.app) {
    case 'clock':
      return (
        <div
          className="s-clock"
          data-size={options.size === undefined ? undefined : String(options.size)}
        >
          {options.format === '24h' && scenario === 'longest' ? '00:58' : sample.clock}
          {options.format === '12h' ? <small>{scenario === 'longest' ? 'PM' : 'AM'}</small> : null}
        </div>
      );
    case 'greeting':
      return <div className="s-greet">{sample.greeting}</div>;
    case 'date':
      return (
        <div className="s-date">
          {options.style === 'short'
            ? sample.date.replace(/^(\w{3})\w*, (\w{3})\w* (\d+)$/, '$1, $2 $3')
            : sample.date}
        </div>
      );
    case 'brief':
      return (
        <div className="s-brief" style={{ '--lines': Number(options.lines) } as CSSProperties}>
          {sample.brief.length ? (
            sample.brief.slice(0, Number(options.lines)).map((line) => <p key={line}>{line}</p>)
          ) : (
            <p className="s-none">No brief yet</p>
          )}
        </div>
      );
    case 'weather-now':
      return sample.weather ? (
        <div className="s-wx">
          <b>{sample.weather.temp}</b>
          {options.showDescription ? <span>{sample.weather.desc}</span> : null}
          {options.showRange ? <small>{sample.weather.range}</small> : null}
        </div>
      ) : (
        <div className="s-wx s-none">
          <b>—</b>
          <span>Conditions not live</span>
        </div>
      );
    case 'forecast': {
      const level = view || M.ladderView(catalog, 0);
      if (!sample.forecast) return <div className="s-none s-date">Forecast unavailable</div>;
      return (
        <div className="s-fc">
          {sample.forecast
            .slice(0, Math.min(Number(options.days), level.days))
            .map(([day, hi, lo, icon]) => (
              <div key={day}>
                <span>{day}</span>
                {level.icons ? <i aria-hidden="true">{icon}</i> : null}
                <b>{hi}</b>
                {level.lows ? <small>{lo}</small> : null}
              </div>
            ))}
        </div>
      );
    }
    case 'tides': {
      const level = view || M.ladderView(catalog, 0);
      if (!sample.tides) return <div className="s-none s-date">Tides unavailable</div>;
      return (
        <div className="s-tide" data-one-line={String(level.oneLine)}>
          {options.showCurve ? <TideCurve /> : null}
          <span>{sample.tides.label}</span>
          {level.station ? <small>{sample.tides.sub}</small> : null}
        </div>
      );
    }
    case 'wordmark':
      return <div className="s-mark">LumenOS</div>;
    default:
      return <div />;
  }
}
