// "Check all four": for each text size, the boxes whose apps drop or overflow.
import { SIZES } from './messages';
import { M, type Catalog, type Container } from './model';
import type { CheckRow } from './types';

export function checkRows(containers: readonly Container[], catalog: Catalog): CheckRow[] {
  return M.SCALES.map((scale) => {
    const problems = containers
      .filter((box) => M.kind(box, catalog) === 'ordinary')
      .map((box) => ({ box, fit: M.fit(box, catalog, scale) }))
      .filter(({ fit }) => fit.dropped.length || fit.overflow);
    const size = SIZES.find(([value]) => value === scale)?.[1] ?? '';
    const text = problems.length
      ? problems
          .map(({ box, fit }) => {
            const drops = fit.dropped.length
              ? fit.dropped.map((d) => M.TITLES[d.app]).join(', ') +
                (fit.dropped.length > 1 ? ' drop' : ' drops')
              : '';
            const what = [drops, fit.overflow ? 'overflows' : ''].filter(Boolean).join(', ');
            return box.id + ': ' + what;
          })
          .join(' · ')
      : 'Everything fits';
    return { label: size + ' (' + scale + ')', text };
  });
}
