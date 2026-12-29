// Counts finished update runs on this page: the number goes up each time `running` turns false.
// Derived during render (no effect), so the settings panel can re-read once per finished run.
import { useState } from 'react';

export function useSettled(running: boolean): number {
  const [seen, setSeen] = useState({ running, settled: 0 });
  if (seen.running !== running) {
    const settled = seen.running && !running ? seen.settled + 1 : seen.settled;
    setSeen({ running, settled });
    return settled;
  }
  return seen.settled;
}
