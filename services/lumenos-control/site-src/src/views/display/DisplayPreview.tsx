// A sample of the glass at the chosen text size and units (decorative; hidden from AT).
import type { CSSProperties } from 'react';

interface Props {
  scale: string;
  units: string;
}

export function DisplayPreview({ scale, units }: Props) {
  return (
    <figure className="preview" aria-hidden="true">
      <div className="preview-glass" id="preview" style={{ '--s': scale } as CSSProperties}>
        <b>10:21</b>
        <span>
          Overcast · <span id="preview-temp">{units === 'C' ? '21°C' : '70°F'}</span>
        </span>
        <small>High tide at 9:59 PM</small>
      </div>
      <figcaption>
        Sample at the chosen size. Larger sizes show fewer lines per page; text never shrinks to
        fit.
      </figcaption>
    </figure>
  );
}
