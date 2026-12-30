// "more display settings": the rarer Display pieces behind a native disclosure, so the Mirror page
// fits the screen. The setup card saves on its own; the backlight status is read live. Both mount
// (and poll) only while it is open, which keeps the page's background reads few. Opening it brings
// it into view (the settings column scrolls on laptops).
import { useState, type SyntheticEvent } from 'react';
import { BacklightStatus } from '../display/BacklightStatus';
import { SetupCardSetting } from '../display/SetupCardSetting';

export function MoreDisplaySettings() {
  const [open, setOpen] = useState(false);
  const toggle = (event: SyntheticEvent<HTMLDetailsElement>) => {
    const details = event.currentTarget;
    setOpen(details.open);
    if (details.open) details.scrollIntoView({ block: 'nearest' });
  };
  return (
    <details className="mirror-more" onToggle={toggle}>
      <summary>more display settings</summary>
      {open ? (
        <div className="mirror-more-body">
          <section className="mirror-more-group" aria-label="Screen off and backlight">
            <h3>Screen off and backlight</h3>
            <p className="hint">
              Screen off after no motion needs the Backlight dimmer and a reporting Motion &amp;
              presence service. Sleep time is set separately in <a href="#schedule">Schedule</a>.
            </p>
            <BacklightStatus />
          </section>
          <SetupCardSetting />
          <p className="hint">
            Text size: larger sizes show fewer lines per page; text never shrinks to fit.
          </p>
        </div>
      ) : null}
    </details>
  );
}
