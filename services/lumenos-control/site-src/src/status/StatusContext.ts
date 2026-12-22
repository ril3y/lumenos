// The status toast: one quiet line at the bottom edge (#status).
import { createContext } from 'react';

export type Tone = 'info' | 'error';

export interface StatusRetry {
  label: string;
  onClick: () => void;
}

/**
 * Show `text` in the status toast. Non-error text clears itself after 4.5 s; errors stay until
 * replaced. An optional retry button is appended after the text. status('') clears it.
 */
export type StatusFn = (text: string, tone?: Tone, retry?: StatusRetry) => void;

export interface StatusMessage {
  text: string;
  tone: Tone | undefined;
  retry: StatusRetry | undefined;
}

export const StatusContext = createContext<StatusFn | null>(null);
export const StatusMessageContext = createContext<StatusMessage>({
  text: '',
  tone: undefined,
  retry: undefined,
});
