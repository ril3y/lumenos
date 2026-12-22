// Background tint: off, or a faint colour at 1 to 8 % (refused when the glass would glow).
import { CommitInput } from './editor/fields/CommitInput';
import { NumberField } from './editor/fields/NumberField';
import { TickField } from './editor/fields/TickField';
import { M, type Tint } from './editor/model';
import { clamp, ints } from './editor/numbers';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

const DEFAULT_TINT: Tint = { color: '#1a1208', alphaPct: 4 };

export function TintFields() {
  const { doc } = useLoadedEditor();
  const { edit } = useEditorActions();
  const { ref, ...colorField } = useField('theme.tint.color');
  const tint = doc.theme.tint;
  const safe = M.tintSafe(tint);
  const set = (change: (edited: Tint) => void) =>
    edit('Theme changed', (next) => {
      if (next.theme.tint) change(next.theme.tint);
    });
  return (
    <fieldset className="fe-set">
      <legend>Background tint</legend>
      <TickField
        id="fe-tint-on"
        label="Tint the glass faintly"
        at="theme.tint"
        checked={!!tint}
        onToggle={(on) =>
          edit('Theme changed', (next) => {
            next.theme.tint = on ? { ...DEFAULT_TINT } : null;
          })
        }
      />
      {tint ? (
        <div className="fe-row2">
          <div className="fe-colour">
            <label htmlFor="fe-tint-c">Tint colour</label>
            <CommitInput
              id="fe-tint-c"
              type="color"
              value={tint.color}
              inputRef={ref}
              {...colorField}
              onCommit={(color) => set((edited) => void (edited.color = color.toLowerCase()))}
            />
          </div>
          <NumberField
            id="fe-tint-a"
            label="Strength"
            at="theme.tint.alphaPct"
            value={tint.alphaPct}
            min={1}
            max={8}
            step={1}
            suffix="%"
            onCommit={(text) => set((edited) => void (edited.alphaPct = clamp(ints(text), 1, 8)))}
          />
        </div>
      ) : null}
      {tint ? (
        <span className="fe-badge" data-ok={String(safe)}>
          {safe ? 'Mirror-safe' : 'Too bright: the glass would glow'}
        </span>
      ) : null}
    </fieldset>
  );
}
