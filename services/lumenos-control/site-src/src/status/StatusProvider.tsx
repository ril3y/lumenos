// Owns the status toast state and renders nothing itself; <StatusToast> draws it.
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import {
  StatusContext,
  StatusMessageContext,
  type StatusMessage,
  type StatusFn,
} from './StatusContext';

const AUTO_CLEAR_MS = 4500;

export function StatusProvider({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState<StatusMessage>({
    text: '',
    tone: undefined,
    retry: undefined,
  });
  const timer = useRef<number | undefined>(undefined);

  const status = useCallback<StatusFn>((text, tone = 'info', retry) => {
    window.clearTimeout(timer.current);
    setMessage({ text, tone, retry });
    if (text && tone !== 'error') {
      // Like the old toast, clearing keeps the tone and drops the text and any retry button.
      timer.current = window.setTimeout(() => {
        setMessage((current) => ({ ...current, text: '', retry: undefined }));
      }, AUTO_CLEAR_MS);
    }
  }, []);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  return (
    <StatusContext.Provider value={status}>
      <StatusMessageContext.Provider value={message}>{children}</StatusMessageContext.Provider>
    </StatusContext.Provider>
  );
}
