// The checks list: the draft's one refusal (red) and its notes (yellow), each with "Show".
import type { LoadedFaceEditor } from './editorTypes';
import { pageAt, pathOf, windowNumber } from './messages';
import type { Warning } from './model';
import { M } from './model';
import { useEditorActions, useLoadedEditor } from './useFaceEditor';

interface Note {
  tone: 'error' | 'warn';
  text: string;
  at: string;
}

function warningText(editor: LoadedFaceEditor, warning: Warning): string | null {
  if (warning.warning === 'window_overlap') {
    return (
      'Page time ' + windowNumber(warning.at) + ' overlaps an earlier one; the earlier one wins.'
    );
  }
  const { pages } = editor.doc;
  const path = pathOf(warning.at);
  const page = path ? pages[path.p] : undefined;
  const box = path && page ? page.containers[path.i] : undefined;
  if (!box || !page) return null;
  const where =
    'The ' +
    (M.TITLES[box.apps[0]?.app ?? ''] || 'Widget') +
    ' box' +
    (pages.length > 1 ? ' on ' + page.name : '');
  return warning.warning === 'keep_clear_crossed'
    ? where + ' overlaps a keep-clear zone.'
    : where + ' stays hidden until a presence sensor is enabled.';
}

function notesOf(editor: LoadedFaceEditor): Note[] {
  const notes: Note[] = [];
  if (editor.error) {
    notes.push({ tone: 'error', text: editor.describe(editor.error), at: editor.error.at });
  }
  for (const warning of editor.warnings) {
    const text = warningText(editor, warning);
    if (text) notes.push({ tone: 'warn', text, at: warning.at });
  }
  return notes;
}

/** A "Show" link only for checks that point somewhere the editor can go. */
const showable = (at: string) => !!pathOf(at) || pageAt(at) >= 0 || /^rules|^theme/.test(at || '');

export function Notes() {
  const editor = useLoadedEditor();
  const { reveal } = useEditorActions();
  return (
    <ul className="fe-notes" aria-label="Checks">
      {notesOf(editor).map((note) => (
        <li key={note.tone + note.at + note.text} className="fe-note" data-tone={note.tone}>
          <span>{note.text}</span>
          {showable(note.at) ? (
            <button type="button" className="fe-link" onClick={() => reveal(note.at)}>
              Show
            </button>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
