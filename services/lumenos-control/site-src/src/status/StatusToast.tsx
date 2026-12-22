// The #status line. Empty means hidden (CSS #status:empty), so nothing renders without text.
import { useContext } from 'react';
import { StatusMessageContext } from './StatusContext';

export function StatusToast() {
  const { text, tone, retry } = useContext(StatusMessageContext);
  const showRetry = Boolean(text) && retry !== undefined;
  return (
    <p id="status" role="status" aria-live="polite" data-tone={tone}>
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
