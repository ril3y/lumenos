// The Theme tab: scheme, colours on black, font and clock weight, background tint.
import { ColourField } from './ColourField';
import { SelectField } from './editor/fields/SelectField';
import { M } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';
import { Swatch } from './Swatch';
import { TintFields } from './TintFields';

const FONTS = [['manrope', 'Manrope']] as const;

export function ThemePanel() {
  const editor = useFaceEditor();
  const t = editor.doc.theme;
  const cols = t.colors || editor.catalog.presets[t.preset] || M.SCENE;
  return (
    <>
      <fieldset className="fe-set">
        <legend>Scheme</legend>
        <div className="fe-swatches" role="radiogroup" aria-label="Scheme">
          {M.PRESETS.map((p) => (
            <Swatch key={p} preset={p} current={cols} />
          ))}
        </div>
        <p className="fe-help">
          {t.preset === 'scene'
            ? 'Scene follows day, sunset and night, as today.'
            : 'Editing a colour switches to Custom.'}
        </p>
      </fieldset>
      <fieldset className="fe-set">
        <legend>Colours on black</legend>
        <ColourField k="ink" current={cols} />
        <ColourField k="soft" current={cols} />
        <ColourField k="accent" current={cols} />
      </fieldset>
      <div className="fe-row2">
        <SelectField
          id="fe-font"
          label="Font"
          at="theme.font"
          value={t.font}
          options={FONTS}
          onPick={() => {}}
          disabled
        />
        <SelectField
          id="fe-weight"
          label="Clock weight"
          at="theme.clockWeight"
          value={t.clockWeight}
          options={M.WEIGHTS.map((w) => [w, String(w)] as const)}
          onPick={(v) =>
            editor.edit('Theme changed', (doc) => {
              doc.theme.clockWeight = Number(v);
            })
          }
        />
      </div>
      <p className="fe-help">More fonts need bundling on the Mirror first.</p>
      <TintFields />
    </>
  );
}
