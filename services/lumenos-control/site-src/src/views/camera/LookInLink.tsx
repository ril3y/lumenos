// The way to the Look in view from the Mirror page's status line, beside the camera indicator.
// Not rendered at all on a Mirror whose software cannot show its camera here.
import { Icon } from '../../components/Icon';
import { useCanLookIn } from './useLookIn';

export function LookInLink() {
  if (!useCanLookIn()) return null;
  return (
    <a className="mirror-look" id="mirror-look" href="#mirror/look">
      <Icon name="camera" />
      Look in
    </a>
  );
}
