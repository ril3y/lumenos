// The Theme tab: scheme, colours on black, font and clock weight, background tint.
import { ColourField } from './ColourField';
import { SelectField } from './editor/fields/SelectField';
import { M } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { Swatch } from './Swatch';
import { TintFields } from './TintFields';

const FONTS = [['manrope', 'Manrope']] as const;
const WEIGHTS = M.WEIGHTS.map((weight) => [weight, String(weight)] as const);

export function ThemePanel() {
  const { doc, catalog } = useLoadedEditor();
  const { edit } = useEditorActions();
  const theme = doc.theme;
  const colors = theme.colors || catalog.presets[theme.preset] || M.SCENE;
  return (
    <>
      <fieldset className="fe-set">
        <legend>Scheme</legend>
        <div className="fe-swatches" role="radiogroup" aria-label="Scheme">
          {M.PRESETS.map((preset) => (
            <Swatch key={preset} preset={preset} current={colors} />
          ))}
        </div>
        <p className="fe-help">
          {theme.preset === 'scene'
            ? 'Scene follows day, sunset and night, as today.'
            : 'Editing a colour switches to Custom.'}
        </p>
      </fieldset>
      <fieldset className="fe-set">
        <legend>Colours on black</legend>
        <ColourField role="ink" current={colors} />
        <ColourField role="soft" current={colors} />
        <ColourField role="accent" current={colors} />
      </fieldset>
      <div className="fe-row2">
        <SelectField
          id="fe-font"
          label="Font"
          at="theme.font"
          value={theme.font}
          options={FONTS}
          onPick={() => {}}
          disabled
        />
        <SelectField
          id="fe-weight"
          label="Clock weight"
          at="theme.clockWeight"
          value={theme.clockWeight}
          options={WEIGHTS}
          onPick={(weight) =>
            edit('Theme changed', (next) => {
              next.theme.clockWeight = Number(weight);
            })
          }
        />
      </div>
      <p className="fe-help">More fonts need bundling on the Mirror first.</p>
      <TintFields />
    </>
  );
}
