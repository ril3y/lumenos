// A tile's live lines: the outcome of the last run and, while a step is moving, its progress.
// A running check is not repeated here: the tile's own state line and bar show it.
import { ProgressLine } from './ProgressLine';
import { isMoving } from './presentation';
import { ResultBanner } from './ResultBanner';
import type { UpdateProgress } from './types';

export function LiveLines({
  progress,
  system,
}: {
  progress: UpdateProgress | null | undefined;
  system: boolean;
}) {
  if (!progress) return null;
  return (
    <>
      <ResultBanner progress={progress} system={system} />
      {isMoving(progress) && progress.phase !== 'checking' ? (
        <ProgressLine progress={progress} />
      ) : null}
    </>
  );
}
