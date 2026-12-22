// Owner-readable text for the face editor's refusal codes, plus the `at` path helpers that
// turn a server pointer such as "pages[0].containers[3].w" back into a page and a box.

/** Refusal code -> text. Unknown codes show the code itself. */
export const ERR: Readonly<Record<string, string>> = {
  face_too_large: 'The face is too large to save.',
  face_fields: 'A value is outside what the Mirror accepts.',
  face_app_unknown: 'An app is not in the catalog.',
  face_option_invalid: 'An app option is not valid.',
  face_id_duplicate: 'Two boxes share a name.',
  face_limit:
    'Too many boxes or apps: 12 boxes and 24 apps a page, 6 pages, 60 boxes and 90 apps in all.',
  face_app_duplicate: 'Each app can be placed once.',
  face_slot_invalid:
    'System slots and keep-clear zones hold only themselves, never cycle and are always shown.',
  face_rect_invalid: 'Outside the safe margin, or a system slot is the wrong size.',
  containers_overlap: 'Boxes can’t overlap. Move it clear of the other box.',
  face_too_small: 'Too small for its apps at the largest text size.',
  face_timing: 'Cycling needs two or more apps and a dwell time.',
  face_contrast: 'Too dim to read on the glass.',
  face_tint: 'Too bright for a mirror.',
  face_revision_changed: 'The face changed in another window.',
  face_history_unknown: 'That revision is no longer in history.',
  face_preview_unavailable: 'The Mirror can’t preview right now.',
  face_page_invalid: 'Page names are 1 to 24 characters and not only spaces.',
  face_page_duplicate: 'Two pages share an id.',
  face_home_required: 'Home stays the first page.',
  face_page_slot_missing: 'Every page keeps both system slots.',
  face_rule_invalid:
    'A time needs a start, a different end and at least one day, and shows a page other than Home.',
  face_upgrade_required:
    'This face has pages or schedules this editor would remove. Reload the page to edit them.',
};

/** Text sizes the simulator offers (value, label). */
export const SIZES: readonly (readonly [number, string])[] = [
  [0.85, 'Compact'],
  [1, 'Default'],
  [1.25, 'Large'],
  [1.5, 'Extra large'],
];

export interface BoxPath {
  /** Page index. */
  p: number;
  /** Container index on that page. */
  i: number;
  /** The rest of the path after the container, e.g. ".w". */
  rest: string;
}

/** "pages[p].containers[i]…" -> {p, i, rest}, else null. */
export function pathOf(at: string | null | undefined): BoxPath | null {
  const match = /^pages\[(\d+)\]\.containers\[(\d+)\](.*)$/.exec(at || '');
  return match ? { p: Number(match[1]), i: Number(match[2]), rest: match[3] ?? '' } : null;
}

/** The page index an `at` path starts with, else -1. */
export function pageAt(at: string | null | undefined): number {
  const match = /^pages\[(\d+)\]/.exec(at || '');
  return match ? Number(match[1]) : -1;
}

/** The 1-based page-time number in "rules.windows[j]…". */
export function windowNumber(at: string): number {
  return Number(/\[(\d+)\]/.exec(at)?.[1]) + 1;
}

/** Which rules view an `at` under "rules" belongs to. */
export function ruleView(at: string): 'motion' | 'schedules' {
  return /^rules\.motion/.test(at) ? 'motion' : 'schedules';
}
