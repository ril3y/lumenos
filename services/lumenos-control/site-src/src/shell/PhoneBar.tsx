// Phones (<760px): a fixed bottom bar with Home, Mirror, Schedule, Updates and More. Hidden on
// laptops, where the rail lists every section.
import { useRef, useState } from 'react';
import { Icon } from '../components/Icon';
import { MoreSheet } from './MoreSheet';
import type { SectionId } from './routes';
import { SectionLink } from './SectionLink';
import { PHONE_BAR, SECTIONS } from './sections';

interface Props {
  current: SectionId;
  onNavigate: (hash: string) => void;
}

const BAR = SECTIONS.filter((section) => PHONE_BAR.includes(section.id));

export function PhoneBar({ current, onNavigate }: Props) {
  const [open, setOpen] = useState(false);
  const more = useRef<HTMLButtonElement>(null);
  const inSheet = !PHONE_BAR.includes(current);

  const close = () => {
    setOpen(false);
    more.current?.focus();
  };

  return (
    <>
      <nav className="phonebar" aria-label="Sections">
        {BAR.map((section) => (
          <SectionLink
            key={section.id}
            section={section}
            current={current}
            onNavigate={onNavigate}
          />
        ))}
        <button
          ref={more}
          type="button"
          aria-haspopup="dialog"
          aria-expanded={open}
          data-active={inSheet || undefined}
          onClick={() => setOpen(true)}
        >
          <Icon name="more" />
          <span>More</span>
        </button>
      </nav>
      <MoreSheet open={open} current={current} onClose={close} onNavigate={onNavigate} />
    </>
  );
}
