// What a component's update is: from → to per part, the signed notes, the live step and result.
import { ChangeList } from './ChangeList';
import { ProgressLine } from './ProgressLine';
import { ReleaseNotes } from './ReleaseNotes';
import { ResultBanner } from './ResultBanner';
import type { ComponentChange, UpdateProgress } from './types';

const MOVING: readonly string[] = [
  'checking',
  'downloading',
  'verifying',
  'staged',
  'rebooting',
  'trial',
];

interface Props {
  progress: UpdateProgress | null | undefined;
  /** A newer signed release is on offer (or being installed). */
  offered: boolean;
  /** Used when the release lists no components (the UI channel's only part is itself). */
  fallback: ComponentChange | null;
  system: boolean;
}

export function UpdateDetails({ progress, offered, fallback, system }: Props) {
  const moving = Boolean(progress && !progress.stale && MOVING.includes(progress.phase));
  const kept = progress?.phase === 'committed' && progress.this_boot;
  const changes = progress?.components.length
    ? progress.components
    : fallback && (offered || moving)
      ? [fallback]
      : [];
  return (
    <>
      {progress ? <ResultBanner progress={progress} system={system} /> : null}
      {moving && progress ? <ProgressLine progress={progress} /> : null}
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
