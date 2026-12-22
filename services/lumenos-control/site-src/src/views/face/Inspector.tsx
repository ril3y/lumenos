// The Box tab: the selected box's name, geometry, layer (slots), apps and visibility; with no
// selection, the list of boxes.
import { BoxApps } from './BoxApps';
import { BoxHead } from './BoxHead';
import { BoxList } from './BoxList';
import { BoxVisibility } from './BoxVisibility';
import { removeBox } from './editor/commands/boxes';
import { boxPath } from './editor/commands/outcome';
import { SelectField } from './editor/fields/SelectField';
import { M, type Align } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { GeometryFields } from './GeometryFields';
import { SlotLayer } from './SlotLayer';

const ALIGN = [
  ['start', 'Start'],
  ['center', 'Center'],
  ['end', 'End'],
] as const;

export function Inspector() {
  const { boxes, selected, pageIndex, catalog, kindOf } = useLoadedEditor();
  const actions = useEditorActions();
  const box = boxes[selected];
  if (!box) return <BoxList />;
  const kind = kindOf(box);
  return (
    <>
      <BoxHead index={selected} />
      {kind === 'slot' ? (
        <p className="fe-help">
          {M.slotApp(box, catalog) === 'toasts'
            ? 'Notifications from agents land here, above everything else. Width 480 to 960, height 120 to 480.'
            : 'Agents’ cards land here, above the face. Boxes under it fade while a card shows. At least 600 by 480.'}
        </p>
      ) : null}
      {kind === 'guide' ? (
        <p className="fe-help">
          Draws nothing on the glass. Boxes that cross it get a yellow note, never a refusal.
        </p>
      ) : null}
      <GeometryFields index={selected} />
      {kind === 'slot' ? <SlotLayer index={selected} /> : null}
      {kind === 'ordinary' ? (
        <>
          <SelectField
            id="fe-align"
            label="Align"
            at={boxPath(pageIndex, selected, '.align')}
            value={box.align}
            options={ALIGN}
            onPick={(align) =>
              actions.editBox(selected, (edited) => {
                edited.align = align as Align;
              })
            }
          />
          <BoxApps index={selected} />
          <BoxVisibility index={selected} />
        </>
      ) : null}
      <div className="actions">
        <button
          type="button"
          className="danger"
          disabled={kind === 'slot'}
          title={kind === 'slot' ? 'System slots can be moved but not removed' : ''}
          onClick={() => actions.apply(removeBox(actions.target(), selected))}
        >
          {kind === 'slot' ? 'System slot · can’t remove' : 'Remove box'}
        </button>
      </div>
    </>
  );
}
