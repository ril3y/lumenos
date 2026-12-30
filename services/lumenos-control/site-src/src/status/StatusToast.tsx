// The #status line. Empty means hidden (CSS #status:empty), so nothing renders without text.
// It is one live region for the whole site: signed in it sits at the bottom edge; on the sign-in
// screen the same element follows the form in the document and is placed directly below it.
import { useContext } from 'react';
import { useSession } from '../hooks/useSession';
import { StatusMessageContext } from './StatusContext';

export function StatusToast() {
  const { text, tone, retry } = useContext(StatusMessageContext);
  const { mode } = useSession();
  const showRetry = Boolean(text) && retry !== undefined;
  return (
    <p
      id="status"
      role="status"
      aria-live="polite"
      data-tone={tone}
      data-place={mode === 'signin' ? 'signin' : undefined}
    >
      {text || null}
      {showRetry ? ' ' : null}
      {showRetry ? (
        <button type="button" className="secondary" onClick={retry.onClick}>
          {retry.label}
        </button>
      ) : null}
    </p>
  );
}
