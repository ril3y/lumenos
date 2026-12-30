// "Live | Someone in front | Nobody there | Asleep": draws a situation in the live view. Previews
// only change this page; nothing is sent to the Mirror.
import { Segmented } from '../../components/Segmented';
import { PREVIEWS, type Preview } from './liveState';

interface Props {
  value: Preview;
  onChange: (preview: Preview) => void;
}

export function PreviewSwitch({ value, onChange }: Props) {
  return (
    <section className="mirror-preview" aria-labelledby="mirror-preview-title">
      <h3 id="mirror-preview-title" className="tile-title">
        preview
      </h3>
      <Segmented
        label="Preview a situation"
        className="seg mirror-previews"
        options={PREVIEWS}
        selected={value}
        onSelect={onChange}
      />
      <p className="hint">Previews only. The Mirror keeps showing what’s live.</p>
    </section>
  );
}
