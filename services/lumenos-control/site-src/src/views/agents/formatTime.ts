// Key timestamps (Unix seconds) in the viewer's locale, e.g. "Dec 22, 2026, 9:41 AM".
export function formatWhen(seconds: number): string {
  return new Date(seconds * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
}
