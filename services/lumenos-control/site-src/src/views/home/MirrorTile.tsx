// Home's mirror tile: awake or asleep and the page showing, by the Mirror's schedule, with the
// display's heartbeat (the live dot needs both). Links to the Mirror page.
import { FaceStatus } from './FaceStatus';
import { HomeTile } from './HomeTile';
import type { MirrorNow } from './mirrorNow';

interface Props {
  now: MirrorNow | null | undefined;
  connected: boolean;
}

export function MirrorTile({ now, connected }: Props) {
  const awake = now ? !now.asleep : false;
  return (
    <HomeTile
      href="#mirror"
      title="mirror"
      value={now ? (awake ? 'Awake' : 'Asleep') : undefined}
      tone={awake && connected ? 'live' : 'quiet'}
    >
      {now ? (
        <span className="home-line" title="Motion isn’t predicted.">
          {awake ? 'Showing ' + now.page + ', by the schedule' : 'By the schedule'}
        </span>
      ) : null}
      <FaceStatus connected={connected} />
    </HomeTile>
  );
}
