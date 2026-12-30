// Home's updates tile: "Up to date", "0.7.2 available", "Updating…". Links to Updates.
import { updatesSummary } from '../updates/presentation';
import type { UpdatesStatus } from '../updates/types';
import { HomeTile } from './HomeTile';

export function UpdatesTile({ status }: { status: UpdatesStatus | null | undefined }) {
  if (!status) {
    return (
      <HomeTile
        href="#updates"
        title="updates"
        value={status === null ? 'Status not available' : 'Reading…'}
        tone="quiet"
      />
    );
  }
  const { text, note } = updatesSummary(status.ui, status.os);
  const system = status.os.installed ?? status.os.version;
  return (
    <HomeTile
      href="#updates"
      title="updates"
      value={text}
      tone={note === 'update' || note === 'working' ? 'live' : undefined}
    >
      <span className="home-meta">
        {'Mirror software ' +
          (status.ui.installed ?? 'not recorded') +
          (system ? ' · system ' + system : '')}
      </span>
    </HomeTile>
  );
}
