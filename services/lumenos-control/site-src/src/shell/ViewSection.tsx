// The <section id="view-<id>" class="view"> wrapper every view renders as its root. Hidden
// unless this view is shown. Extra props (aria-label, aria-labelledby, aria-busy…) pass through.
import type { ComponentPropsWithoutRef } from 'react';
import { useView } from '../hooks/useView';

type Props = Omit<ComponentPropsWithoutRef<'section'>, 'id' | 'hidden'>;

export function ViewSection({ className, children, ...rest }: Props) {
  const { id, active } = useView();
  return (
    <section
      id={'view-' + id}
      className={className ? 'view ' + className : 'view'}
      hidden={!active}
      {...rest}
    >
      {children}
    </section>
  );
}
