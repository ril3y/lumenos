// One theme colour with its contrast on black; editing it switches the scheme to Custom.
import { CommitInput } from './editor/fields/CommitInput';
import { M, type Colors } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

const LABELS: Record<keyof Colors, string> = {
  ink: 'Text',
  soft: 'Secondary text',
  accent: 'Accent',
};

export function ColourField({ k, current }: { k: keyof Colors; current: Colors }) {
  const editor = useFaceEditor();
  const ok = M.luminance(current[k]) >= M.CONTRAST_FLOOR[k];
  const need = k === 'ink' ? '7:1' : '4.5:1';
  const at = 'theme.colors.' + k;
  return (
    <div className="fe-colour">
      <label htmlFor={'fe-c-' + k}>{LABELS[k]}</label>
      <CommitInput
        id={'fe-c-' + k}
        type="color"
        value={current[k]}
        data-at={at}
        aria-invalid={editor.invalid(at)}
        onCommit={(v) =>
          editor.edit('Theme changed', (doc) => {
            doc.theme.colors = { ...current, [k]: v.toLowerCase() };
            doc.theme.preset = 'custom';
          })
        }
      />
      <span className="fe-badge" data-ok={String(ok)}>
        {M.contrast(current[k]).toFixed(1) + ':1 · ' + (ok ? 'Pass' : 'Needs ' + need)}
      </span>
    </div>
  );
}
