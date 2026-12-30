// Text sizes the Mirror offers, keyed by the textScale value as the select stores it.
// Home's "At a glance" shows the same names.

export const TEXT_SIZES: readonly { value: string; label: string }[] = [
  { value: '0.85', label: 'Compact' },
  { value: '1', label: 'Default' },
  { value: '1.25', label: 'Large' },
  { value: '1.5', label: 'Extra large' },
];

/** The saved text scale (default 1) as the select's option value. */
export function textScaleValue(textScale: number | undefined): string {
  return String(textScale ?? 1);
}

/** The size's name, or the raw scale when it is not one of the offered sizes. */
export function textSizeName(textScale: number | undefined): string {
  const value = textScaleValue(textScale);
  return TEXT_SIZES.find((size) => size.value === value)?.label ?? value;
}
