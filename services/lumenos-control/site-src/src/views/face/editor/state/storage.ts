// The unsaved draft survives a reload (and a 401) in session storage, tied to the revision it
// was edited from. Storage may be unavailable (private mode); then the draft just isn't kept.
const KEY = 'lumenos-face-draft';

export interface StoredDraft {
  revision: number | undefined;
  face: unknown;
}

export function storeDraft(draft: StoredDraft): void {
  try {
    sessionStorage.setItem(KEY, JSON.stringify(draft));
  } catch {
    // Not kept across reloads.
  }
}

export function clearStoredDraft(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    // Nothing stored.
  }
}

/** The stored draft if it was edited from `revision`; a broken one is ignored. */
export function storedDraftFor(revision: number): unknown {
  try {
    const stored = JSON.parse(sessionStorage.getItem(KEY) || 'null') as {
      revision?: number;
      face?: unknown;
    } | null;
    return stored && stored.revision === revision && stored.face ? stored.face : null;
  } catch {
    return null;
  }
}
