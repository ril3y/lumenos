// The small badges on a page tab: its first page time, the motion rule, Home's sleep time.
import { Icon, type IconName } from '../../components/Icon';
import { M, type Page } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

interface Props {
  page: Page;
  index: number;
}

export function PageBadges({ page, index }: Props) {
  const editor = useFaceEditor();
  const r = editor.doc.rules;
  const ws = r.windows.filter((w) => w.page === page.id);
  const bits: [IconName, string][] = [];
  if (ws.length)
    bits.push(['clock', M.rangeText(ws[0]!) + (ws.length > 1 ? ' +' + (ws.length - 1) : '')]);
  if (r.motion.page === page.id) bits.push(['motion', 'On motion']);
  if (index === 0 && r.sleep.enabled) {
    bits.push(['clock', 'Sleeps ' + M.clockText(r.sleep.start) + '–' + M.clockText(r.sleep.end)]);
  }
  return (
    <>
      {bits.map(([icon, text], k) => (
        <small key={k} className="fe-pagebadge">
          <Icon name={icon} />
          {text}
        </small>
      ))}
    </>
  );
}
