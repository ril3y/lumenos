// The checks list: the draft's one refusal (red) and its notes (yellow), each with "Show".
import { pageAt, pathOf, windowNumber } from './messages';
import type { FaceEditor } from './FaceEditor';
import type { Warning } from './model';
import { useFaceEditor } from './useFaceEditor';

interface Note {
  tone: 'error' | 'warn';
  text: string;
  at: string;
}

function warningText(editor: FaceEditor, w: Warning): string | null {
  if (w.warning === 'window_overlap') {
    return 'Page time ' + windowNumber(w.at) + ' overlaps an earlier one; the earlier one wins.';
  }
  const p = pathOf(w.at);
  const page = p ? editor.doc.pages[p.p] : undefined;
  const c = p && page ? page.containers[p.i] : undefined;
  if (!c || !page) return null;
  const on = editor.doc.pages.length > 1 ? ' on ' + page.name : '';
  return w.warning === 'keep_clear_crossed'
    ? editor.nameOf(c) + on + ' crosses a keep-clear zone.'
    : editor.nameOf(c) + on + ' stays hidden until a presence sensor is enabled.';
}

function notes(editor: FaceEditor): Note[] {
  const out: Note[] = [];
  if (editor.error) {
    out.push({ tone: 'error', text: editor.describe(editor.error), at: editor.error.at });
  }
  for (const w of editor.warn) {
    const text = warningText(editor, w);
    if (text) out.push({ tone: 'warn', text, at: w.at });
  }
  return out;
}

/** A "Show" link only for checks that point somewhere the editor can go. */
const showable = (at: string) => !!pathOf(at) || pageAt(at) >= 0 || /^rules|^theme/.test(at || '');

export function Notes() {
  const editor = useFaceEditor();
  return (
    <ul className="fe-notes" aria-label="Checks">
      {notes(editor).map((n, k) => (
        <li key={k} className="fe-note" data-tone={n.tone}>
          <span>{n.text}</span>
          {showable(n.at) ? (
            <button type="button" className="fe-link" onClick={() => editor.reveal(n.at)}>
              Show
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
