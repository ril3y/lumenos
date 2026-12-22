// The artboard's fixed overlays: tint, columns, safe margin, bands and the Stage bar's bounds.
import type { CSSProperties } from 'react';
import { M } from './editor/model';

export function BoardGuides() {
  return (
    <>
      <div className="fe-tint" />
      <div className="fe-cols" />
      <div className="fe-margin" />
      {M.BANDS.map((y) => (
        <div key={y} className="fe-band" style={{ '--y': y } as CSSProperties}>
          <span>{'y ' + y}</span>
        </div>
      ))}
      <div className="fe-stagebounds">
        <span>Stage bar</span>
      </div>
    </>
  );
}
