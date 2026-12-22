// Editor commands are pure: they look at the draft and either refuse (with the owner-facing
// reason) or return the next document plus where the owner ends up and what to announce.
import type { Catalog, FaceDoc, PageDoc } from '../model';
import type { Place } from '../state/draft';

/** What a command works on: the draft, the page being edited and the catalog. */
export interface EditTarget {
  doc: FaceDoc;
  page: number;
  /** The selected box on that page, or -1. */
  selected: number;
  catalog: Catalog;
}

export interface Refused {
  ok: false;
  /** Shown in the status line as an error. */
  reason: string;
}

export interface Changed {
  ok: true;
  doc: FaceDoc;
  /** For screen readers (the live region). */
  announce?: string;
  /** Shown in the status line. */
  status?: string;
  place?: Partial<Place>;
  /** The `data-at` (or focus key) to focus once the change is drawn. */
  focus?: string;
}

/** `null`: nothing to do (no message). */
export type Outcome = Refused | Changed | null;

export const refuse = (reason: string): Refused => ({ ok: false, reason });

/** A schema-1-shaped view of one page, sharing its container array (the face-model's shape). */
export function pageDoc(doc: FaceDoc, page: number): PageDoc {
  return {
    schema: 1,
    canvas: doc.canvas,
    theme: doc.theme,
    containers: doc.pages[page]!.containers,
  };
}

/** The `at` prefix of a page, e.g. "pages[1].". */
export const pagePath = (page: number) => `pages[${page}].`;

/** The `at` of a box field, e.g. "pages[1].containers[3].x". */
export const boxPath = (page: number, index: number, rest = '') =>
  `${pagePath(page)}containers[${index}]${rest}`;

export function countBoxes(doc: FaceDoc): number {
  return doc.pages.reduce((n, page) => n + page.containers.length, 0);
}

export function countApps(doc: FaceDoc): number {
  return doc.pages.reduce(
    (n, page) => n + page.containers.reduce((m, box) => m + box.apps.length, 0),
    0,
  );
}
