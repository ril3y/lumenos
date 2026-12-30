// What a release changes, for the Details sheet: from → to per part and the signed notes. Shown
// while a newer release is offered or installing, and once it is kept, for the installed one.
import { ChangeList } from './ChangeList';
import { isMoving } from './presentation';
import { ReleaseNotes } from './ReleaseNotes';
import type { ComponentChange, UpdateProgress } from './types';

interface Props {
  progress: UpdateProgress | null | undefined;
  /** A newer signed release is on offer (or being installed). */
  offered: boolean;
  /** Used when the release lists no components (the UI channel's only part is itself). */
  fallback: ComponentChange | null;
}

export function ReleaseInfo({ progress, offered, fallback }: Props) {
  const moving = isMoving(progress);
  const kept = progress?.phase === 'committed' && progress.this_boot;
  const changes = progress?.components.length
    ? progress.components
    : fallback && (offered || moving)
      ? [fallback]
      : [];
  return (
    <>
      {changes.length && (offered || moving || kept) ? (
        <ChangeList changes={changes} heading={kept ? 'What was updated' : 'What’s updating'} />
      ) : null}
      {progress?.notes && (offered || moving) ? (
        <ReleaseNotes
          notes={progress.notes}
          heading={'Changes in ' + (progress.available ?? 'this release')}
        />
      ) : kept && progress?.installed_notes ? (
        <ReleaseNotes
          notes={progress.installed_notes}
          heading={'Changes in ' + (progress.current ?? 'this release')}
        />
      ) : null}
    </>
  );
}

/** The notes title worth a line in the tile: the offered release's, while it waits to be
 * installed (during the run the tile shows progress; the notes stay in Details). */
export function offeredNotesTitle(
  progress: UpdateProgress | null | undefined,
  offered: boolean,
): string | null {
  return progress?.notes && offered && !isMoving(progress) ? progress.notes.title : null;
}
