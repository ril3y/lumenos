// The selected box's heading: its name (editable until first saved) and its kind.
import { CommitInput } from './editor/fields/CommitInput';
import type { Kind } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

const KIND_LABEL: Record<Kind, string> = { slot: 'System slot', guide: 'Guide', ordinary: 'Box' };

export function BoxHead({ index }: { index: number }) {
  const editor = useFaceEditor();
  const c = editor.box(index)!;
  const k = editor.kind(c);
  const at = editor.pa() + `containers[${index}].id`;
  const fixed = editor.savedIds.has(editor.pg().id + '/' + c.id) || k !== 'ordinary';

  const rename = (value: string) => {
    const v = value.trim();
    const taken = editor.cs().some((x, j) => j !== index && x.id === v);
    if (!/^[a-z][a-z0-9-]{0,23}$/.test(v) || taken) {
      editor.status(
        'Names are lowercase letters, digits and dashes, start with a letter and are unique.',
        'error',
      );
      return editor.render();
    }
    editor.editBox(
      index,
      (box) => {
        box.id = v;
      },
      'Renamed to ' + v,
    );
  };

  return (
    <div className="fe-head">
      {fixed ? (
        <h3>{editor.nameOf(c)}</h3>
      ) : (
        <label className="fe-field fe-id" htmlFor="fe-id">
          <span>Name</span>
          <CommitInput
            id="fe-id"
            value={c.id}
            maxLength={24}
            data-at={at}
            aria-invalid={editor.invalid(at)}
            spellCheck={false}
            onCommit={rename}
          />
        </label>
      )}
      <span className="fe-chip" data-kind={k}>
        {KIND_LABEL[k]}
      </span>
    </div>
  );
}
