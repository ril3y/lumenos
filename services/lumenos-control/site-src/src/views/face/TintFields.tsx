// Background tint: off, or a faint colour at 1 to 8 % (refused when the glass would glow).
import { CommitInput } from './editor/fields/CommitInput';
import { NumberField } from './editor/fields/NumberField';
import { TickField } from './editor/fields/TickField';
import { M } from './editor/model';
import { clamp, ints } from './editor/numbers';
import { useFaceEditor } from './editor/useFaceEditor';

export function TintFields() {
  const editor = useFaceEditor();
  const tint = editor.doc.theme.tint;
  const safe = M.tintSafe(tint);
  const set = (fn: (t: NonNullable<typeof tint>) => void) =>
    editor.edit('Theme changed', (doc) => {
      if (doc.theme.tint) fn(doc.theme.tint);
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
          editor.edit('Theme changed', (doc) => {
            doc.theme.tint = on ? { color: '#1a1208', alphaPct: 4 } : null;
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
              data-at="theme.tint.color"
              aria-invalid={editor.invalid('theme.tint.color')}
              onCommit={(v) => set((t) => void (t.color = v.toLowerCase()))}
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
            onCommit={(v) => set((t) => void (t.alphaPct = clamp(ints(v), 1, 8)))}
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
