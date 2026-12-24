// "What's updating": each component with its installed and offered version.
import { COMPONENT_LABELS } from './messages';
import type { ComponentChange } from './types';

export function ChangeList({ changes, heading }: { changes: ComponentChange[]; heading: string }) {
  return (
    <section className="upd-changes" aria-label={heading}>
      <h3>{heading}</h3>
      <ul>
        {changes.map((change) => (
          <li key={change.name}>
            <span className="upd-change-name">{COMPONENT_LABELS[change.name] ?? change.name}</span>
            <span className="upd-change-versions">
              <span>{change.from ?? 'Unknown'}</span>
              <span> → </span>
              <span className="upd-change-to">{change.to}</span>
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}
