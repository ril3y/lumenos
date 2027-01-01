// The live picture: an <img> that the browser keeps redrawing from the Mirror's stream. The
// address is set and removed on the element itself, so the stream closes the moment the picture
// leaves the page (a detached <img> could otherwise keep its connection until it is collected).
import { useCallback } from 'react';
import { PICTURE_ALT } from './messages';

interface Props {
  src: string;
  onFail: () => void;
}

export function LookInPicture({ src, onFail }: Props) {
  const attach = useCallback(
    (img: HTMLImageElement | null) => {
      if (!img) return;
      img.src = src;
      return () => img.removeAttribute('src');
    },
    [src],
  );
  return (
    <img
      ref={attach}
      className="lookin-picture"
      id="lookin-picture"
      alt={PICTURE_ALT}
      width={540}
      height={960}
      onError={onFail}
    />
  );
}
