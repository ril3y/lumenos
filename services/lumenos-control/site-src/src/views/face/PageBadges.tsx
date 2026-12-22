// The small badges on a page tab: its first page time, the motion rule, Home's sleep time.
import { Icon, type IconName } from '../../components/Icon';
import { M, type Page } from './editor/model';
import { useLoadedEditor } from './editor/useFaceEditor';

interface Props {
  page: Page;
  index: number;
}

export function PageBadges({ page, index }: Props) {
  const { rules } = useLoadedEditor().doc;
  const times = rules.windows.filter((window) => window.page === page.id);
  const badges: [IconName, string][] = [];
  if (times.length) {
    const more = times.length > 1 ? ' +' + (times.length - 1) : '';
    badges.push(['clock', M.rangeText(times[0]!) + more]);
  }
  if (rules.motion.page === page.id) badges.push(['motion', 'On motion']);
  if (index === 0 && rules.sleep.enabled) {
    const { start, end } = rules.sleep;
    badges.push(['clock', 'Sleeps ' + M.clockText(start) + '–' + M.clockText(end)]);
  }
  return (
    <>
      {badges.map(([icon, text]) => (
        <small key={icon + text} className="fe-pagebadge">
          <Icon name={icon} />
          {text}
        </small>
      ))}
    </>
  );
}
