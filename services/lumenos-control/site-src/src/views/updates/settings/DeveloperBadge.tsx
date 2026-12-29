// The persistent "Developer channel" notice: shown while developer mode selects a component, and
// for as long as an installed build came from a developer source, even after mode is turned Off.
import { badgeComponents, COMPONENT_NAMES, developerInstalled, developerSelected } from './model';
import type { UpdateSettings } from './model';

export function DeveloperBadge({ settings }: { settings: UpdateSettings }) {
  const named = badgeComponents(settings);
  if (!named.length) return null;
  return (
    <div className="upd-dev-badge" role="note" aria-label="Developer channel">
      <span className="chip" data-state="developer">
        Developer channel
      </span>
      <ul>
        {named.map((c) => {
          const origin = settings.installed_origin[c];
          const installed = developerInstalled(settings, c);
          return (
            <li key={c}>
              <b>{COMPONENT_NAMES[c]}</b>
              {installed && origin ? (
                <span>
                  {' '}
                  runs developer build {origin.version}, signed by {origin.signer}
                </span>
              ) : null}
              {developerSelected(settings, c) ? (
                <span>{installed ? '; ' : ' '}takes builds from your build server.</span>
              ) : (
                <span>
                  . The developer channel is off; install an official update to replace it.
                </span>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
