// One theme colour with its contrast on black; editing it switches the scheme to Custom.
import { CommitInput } from './editor/fields/CommitInput';
import { M, type Colors } from './editor/model';
import { useEditorActions } from './editor/useFaceEditor';
import { useField } from './editor/useField';

const LABELS: Record<keyof Colors, string> = {
  ink: 'Text',
  soft: 'Secondary text',
  accent: 'Accent',
};

export function ColourField({ role, current }: { role: keyof Colors; current: Colors }) {
  const { edit } = useEditorActions();
  const { ref, ...field } = useField('theme.colors.' + role);
  const passes = M.luminance(current[role]) >= M.CONTRAST_FLOOR[role];
  const needed = role === 'ink' ? '7:1' : '4.5:1';
  return (
    <div className="fe-colour">
      <label htmlFor={'fe-c-' + role}>{LABELS[role]}</label>
      <CommitInput
        id={'fe-c-' + role}
        type="color"
        value={current[role]}
        inputRef={ref}
        {...field}
        onCommit={(color) =>
          edit('Theme changed', (next) => {
            next.theme.colors = { ...current, [role]: color.toLowerCase() };
            next.theme.preset = 'custom';
          })
        }
      />
      <span className="fe-badge" data-ok={String(passes)}>
        {M.contrast(current[role]).toFixed(1) + ':1 · ' + (passes ? 'Pass' : 'Needs ' + needed)}
      </span>
    </div>
  );
}
