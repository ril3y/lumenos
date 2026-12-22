// One colour scheme in the Scheme radio group.
import type { CSSProperties } from 'react';
import { M, type Colors } from './editor/model';
import { useFaceEditor } from './editor/useFaceEditor';

const KEYS = ['ink', 'soft', 'accent'] as const;

export function Swatch({ preset, current }: { preset: string; current: Colors }) {
  const editor = useFaceEditor();
  const t = editor.doc.theme;
  const colors =
    preset === 'custom'
      ? t.colors || current
      : preset === 'scene'
        ? M.SCENE
        : editor.catalog.presets[preset]!;
  const name = preset === 'scene' ? 'Scene' : preset[0]!.toUpperCase() + preset.slice(1);
  return (
    <button
      type="button"
      role="radio"
      className="fe-swatch"
      aria-checked={String(t.preset === preset) as 'true' | 'false'}
      data-at="theme.preset"
      aria-invalid={editor.invalid('theme.preset')}
      onClick={() =>
        editor.edit('Theme changed', (doc) => {
          doc.theme.preset = preset;
          doc.theme.colors = preset === 'custom' ? { ...current } : null;
        })
      }
    >
      <span className="fe-dots">
        {KEYS.map((k) => (
          <i key={k} style={{ '--c': colors?.[k] } as CSSProperties} />
        ))}
      </span>
      <span>{name}</span>
    </button>
  );
}
