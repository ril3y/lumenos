// One colour scheme in the Scheme radio group.
import type { CSSProperties } from 'react';
import { M, type Colors } from './editor/model';
import { useEditorActions, useLoadedEditor } from './editor/useFaceEditor';
import { useField } from './editor/useField';

const ROLES = ['ink', 'soft', 'accent'] as const;

export function Swatch({ preset, current }: { preset: string; current: Colors }) {
  const { doc, catalog } = useLoadedEditor();
  const { edit } = useEditorActions();
  const field = useField('theme.preset');
  const theme = doc.theme;
  const colors =
    preset === 'custom'
      ? theme.colors || current
      : preset === 'scene'
        ? M.SCENE
        : catalog.presets[preset]!;
  const name = preset === 'scene' ? 'Scene' : preset[0]!.toUpperCase() + preset.slice(1);
  return (
    <button
      type="button"
      role="radio"
      className="fe-swatch"
      aria-checked={theme.preset === preset ? 'true' : 'false'}
      {...field}
      onClick={() =>
        edit('Theme changed', (next) => {
          next.theme.preset = preset;
          next.theme.colors = preset === 'custom' ? { ...current } : null;
        })
      }
    >
      <span className="fe-dots">
        {ROLES.map((role) => (
          <i key={role} style={{ '--c': colors?.[role] } as CSSProperties} />
        ))}
      </span>
      <span>{name}</span>
    </button>
  );
}
