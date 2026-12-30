// The one-time key display (ported from owner.js hide()/create): the key, its QR and the agent
// setup block. The key hides itself after 60 s, on "I saved it", when the session ends (Sign out or a
// 401) and on pagehide.
// The setup block follows each full /owner/state and is cleared by hide() until the next one.
import { useEffect, useRef, useState } from 'react';
import type { OwnerState } from '../../api/types';
import { useLatest } from '../../hooks/useLatest';
import { useOwnerState } from '../../hooks/useOwnerState';
import { useSessionEnd } from '../../hooks/useSessionEnd';
import { agentSetupText } from '../connect/agentSetup';

const AUTO_HIDE_MS = 60_000;

export function useOneTimeKey() {
  const state = useOwnerState();
  const [secret, setSecret] = useState<string | null>(null);
  // The state whose setup text hide() cleared; a newer state shows the setup again.
  const [clearedFor, setClearedFor] = useState<OwnerState | null>(null);
  const timer = useRef<number | undefined>(undefined);

  // Plain functions: the timer and listeners call the latest one through useLatest.
  function hide(): void {
    window.clearTimeout(timer.current);
    setSecret(null);
    setClearedFor(state);
  }
  const latestHide = useLatest(hide);

  function reveal(key: string): void {
    setSecret(key);
    timer.current = window.setTimeout(() => latestHide.current(), AUTO_HIDE_MS);
  }

  useSessionEnd(hide);

  useEffect(() => {
    const onPageHide = () => latestHide.current();
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      window.clearTimeout(timer.current);
    };
  }, [latestHide]);

  const setup = clearedFor === state ? '' : agentSetupText(state, location.origin);
  return { secret, setup, hide, reveal };
}
