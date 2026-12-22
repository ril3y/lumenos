// The selected box's heading: its name (editable until first saved) and its kind.
import { boxPath } from './editor/commands/outcome';
import { CommitInput } from './editor/fields/CommitInput';
import type { Kind } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

const KIND_LABEL: Record<Kind, string> = { slot: 'System slot', guide: 'Guide', ordinary: 'Box' };
const BOX_ID = /^[a-z][a-z0-9-]{0,23}$/;

export function BoxHead({ index }: { index: number }) {
  const { boxes, pageIndex, kindOf, nameOf, isNamed } = useLoadedEditor();
  const actions = useEditorActions();
  const { ref, ...field } = useField(boxPath(pageIndex, index, '.id'));
  const box = boxes[index]!;
  const kind = kindOf(box);

  const rename = (value: string) => {
    const id = value.trim();
    const taken = boxes.some((other, j) => j !== index && other.id === id);
    if (!BOX_ID.test(id) || taken) {
      actions.status(
        'Names are lowercase letters, digits and dashes, start with a letter and are unique.',
        'error',
      );
      return;
    }
    actions.editBox(
      index,
      (edited) => {
        edited.id = id;
      },
      { announce: 'Renamed to ' + id },
    );
  };

  return (
    <div className="fe-head">
      {isNamed(box) ? (
        <h3>{nameOf(box)}</h3>
      ) : (
        <label className="fe-field fe-id" htmlFor="fe-id">
          <span>Name</span>
          <CommitInput
            id="fe-id"
            value={box.id}
            maxLength={24}
            inputRef={ref}
            {...field}
            spellCheck={false}
            onCommit={rename}
          />
        </label>
      )}
      <span className="fe-chip" data-kind={kind}>
        {KIND_LABEL[kind]}
      </span>
    </div>
  );
}
