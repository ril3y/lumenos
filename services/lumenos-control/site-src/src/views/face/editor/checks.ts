// "Check all four": for each text size, the boxes whose apps drop or overflow.
import type { FaceEditor } from './FaceEditor';
import { SIZES } from './messages';
import { M } from './model';
import type { CheckRow } from './types';

export function checkRows(ed: FaceEditor): CheckRow[] {
  return M.SCALES.map((sc) => {
    const items = ed
      .cs()
      .filter((c) => ed.kind(c) === 'ordinary')
      .map((c) => ({ c, f: M.fit(c, ed.catalog, sc) }))
      .filter((x) => x.f.dropped.length || x.f.overflow);
    const size = SIZES.find((s) => s[0] === sc)?.[1] ?? '';
    const text = items.length
      ? items
          .map(({ c, f }) => {
            const drops = f.dropped.length
              ? f.dropped.map((d) => M.TITLES[d.app]).join(', ') +
                (f.dropped.length > 1 ? ' drop' : ' drops')
              : '';
            return c.id + ': ' + [drops, f.overflow ? 'overflows' : ''].filter(Boolean).join(', ');
          })
          .join(' · ')
      : 'Everything fits';
    return { label: size + ' (' + sc + ')', text };
  });
}
