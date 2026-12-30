// An icon from the sprite in index.html (<symbol id="i-…">).
export type IconName =
  | 'mirror'
  | 'home'
  | 'display'
  | 'face'
  | 'key'
  | 'link'
  | 'apps'
  | 'clock'
  | 'motion'
  | 'camera'
  | 'mic'
  | 'services'
  | 'updates'
  | 'out'
  | 'copy'
  | 'sound'
  | 'video'
  | 'stop'
  | 'privacy'
  | 'agents'
  | 'system'
  | 'more'
  | 'edit'
  | 'back'
  | 'lock'
  | 'next'
  | 'check';

export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" aria-hidden="true">
      <use href={'#i-' + name} />
    </svg>
  );
}
