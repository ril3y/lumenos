// The Box tab: the selected box's name, geometry, layer (slots), apps and visibility; with no
// selection, the list of boxes.
import { BoxApps } from './BoxApps';
import { BoxHead } from './BoxHead';
import { BoxList } from './BoxList';
import { BoxVisibility } from './BoxVisibility';
import { remove } from './editor/board';
import { SelectField } from './editor/fields/SelectField';
import { M, type Align } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';
import { GeometryFields } from './GeometryFields';
import { SlotLayer } from './SlotLayer';

const ALIGN = [
  ['start', 'Start'],
  ['center', 'Center'],
  ['end', 'End'],
] as const;

export function Inspector() {
  const editor = useFaceEditor();
  const i = editor.sel;
  const c = editor.box(i);
  if (!c) return <BoxList />;
  const k = editor.kind(c);
  const ordinary = k === 'ordinary';
  const A = editor.pa() + `containers[${i}]`;
  return (
    <>
      <BoxHead index={i} />
      {k === 'slot' ? (
        <p className="fe-help">
          {M.slotApp(c, editor.catalog) === 'toasts'
            ? 'Notifications from agents land here, above everything else. Width 480 to 960, height 120 to 480.'
            : 'Agents’ cards land here, above the face. Boxes under it fade while a card shows. At least 600 by 480.'}
        </p>
      ) : null}
      {k === 'guide' ? (
        <p className="fe-help">
          Draws nothing on the glass. Boxes that cross it get a yellow note, never a refusal.
        </p>
      ) : null}
      <GeometryFields index={i} />
      {k === 'slot' ? <SlotLayer index={i} /> : null}
      {ordinary ? (
        <>
          <SelectField
            id="fe-align"
            label="Align"
            at={A + '.align'}
            value={c.align}
            options={ALIGN}
            onPick={(v) =>
              editor.editBox(i, (box) => {
                box.align = v as Align;
              })
            }
          />
          <BoxApps index={i} />
          <BoxVisibility index={i} />
        </>
      ) : null}
      <div className="actions">
        <button
          type="button"
          className="danger"
          disabled={k === 'slot'}
          title={k === 'slot' ? 'System slots can be moved but not removed' : ''}
          onClick={() => remove(editor, i)}
        >
          {k === 'slot' ? 'System slot · can’t remove' : 'Remove box'}
        </button>
      </div>
    </>
  );
}
