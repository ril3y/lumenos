// How the install this page followed ended, in plain words, from what the Mirror reports it runs
// now (restart.ts). Said once by the site's status line; here it stays for the owner to read.
import { outcomeText, type FlightView } from './restart';

export function OutcomeNote({ view }: { view: FlightView }) {
  const words = outcomeText(view);
  if (!words) return null;
  return (
    <p className="upd-banner upd-outcome" data-tone={words.tone} data-outcome="">
      {words.text}
    </p>
  );
}
