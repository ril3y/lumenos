// "At a glance": saved display settings, key count and the address this page is served from.
import type { OwnerSettings } from '../../api/types';
import { textSizeName } from '../display/textSizes';

interface Props {
  settings: OwnerSettings;
  keyCount: number;
}

export function AtAGlance({ settings, keyCount }: Props) {
  return (
    <dl className="facts">
      <div>
        <dt>Text size</dt>
        <dd id="fact-scale">{textSizeName(settings.textScale)}</dd>
      </div>
      <div>
        <dt>Temperature</dt>
        <dd id="fact-units">{settings.units === 'C' ? 'Celsius' : 'Fahrenheit'}</dd>
      </div>
      <div>
        <dt>Agent keys</dt>
        <dd id="fact-keys">{String(keyCount)}</dd>
      </div>
      <div>
        <dt>Address</dt>
        <dd id="fact-origin">{location.host}</dd>
      </div>
    </dl>
  );
}
