// A tile's live lines: the outcome of the last run and, while a step is moving, its progress.
// The result of an install this page followed is said in its own words (OutcomeNote).
// A running check is not repeated here: the tile's own state line and bar show it.
import { OutcomeNote } from './OutcomeNote';
import { ProgressLine } from './ProgressLine';
import { isMoving } from './presentation';
import { ResultBanner } from './ResultBanner';
import type { FlightView } from './restart';
import type { UpdateProgress } from './types';

export function LiveLines({
  progress,
  system,
  flight,
}: {
  progress: UpdateProgress | null | undefined;
  system: boolean;
  /** The install this page followed (restart.ts): its result replaces the last run's banner. */
  flight?: FlightView;
}) {
  const followed =
    flight?.kind === 'outcome' && flight.part === (system ? 'os' : 'ui') ? flight : null;
  if (!progress)
    return followed && !(system && followed.result === 'updated') ? (
      <OutcomeNote view={followed} />
    ) : null;
  return (
    <>
      {followed ? (
        // A kept system update is the tile's own state line (OsTile); anything else is said here.
        system && followed.result === 'updated' ? null : (
          <OutcomeNote view={followed} />
        )
      ) : (
        <ResultBanner progress={progress} system={system} />
      )}
      {isMoving(progress) && progress.phase !== 'checking' ? (
        <ProgressLine progress={progress} />
      ) : null}
    </>
  );
}
