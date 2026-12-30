// Screen-off durations offered on the Mirror page, as the seconds the idle timer stores
// (idleSleepSec, 10 to 3600). A saved value that is not offered stays in the list as itself.

const OFFERED = [30, 60, 120, 300, 600, 900, 1800, 3600];

/** "30 seconds", "1 minute", "1 minute 30 seconds", "1 hour". */
export function durationText(seconds: number): string {
  const plural = (n: number, unit: string) => n + ' ' + unit + (n === 1 ? '' : 's');
  if (seconds >= 3600 && seconds % 3600 === 0) return plural(seconds / 3600, 'hour');
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  if (!minutes) return plural(rest, 'second');
  return plural(minutes, 'minute') + (rest ? ' ' + plural(rest, 'second') : '');
}

/** The select's choices (value: seconds as a string), including `current` when not offered. */
export function screenOffChoices(current: string): { value: string; label: string }[] {
  const saved = Number(current);
  const seconds =
    OFFERED.includes(saved) || !Number.isFinite(saved) ? OFFERED : [...OFFERED, saved];
  return [...seconds]
    .sort((a, b) => a - b)
    .map((value) => ({ value: String(value), label: durationText(value) }));
}
