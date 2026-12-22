// The one-time key as a QR code: one black <path> of 1×1 modules inside a 4-module quiet zone.
import { useMemo } from 'react';
import qrcode from '@site/qrcode.js';

function qrPath(text: string): { size: number; d: string } {
  const data = qrcode(0, 'M');
  data.addData(text, 'Byte');
  data.make();
  const n = data.getModuleCount();
  let d = '';
  for (let row = 0; row < n; row++) {
    for (let col = 0; col < n; col++) {
      if (data.isDark(row, col)) d += `M${col + 4} ${row + 4}h1v1h-1z`;
    }
  }
  return { size: n + 8, d };
}

export function KeyQr({ value }: { value: string }) {
  const { size, d } = useMemo(() => qrPath(value), [value]);
  return (
    <svg viewBox={`0 0 ${size} ${size}`} aria-label="One-time API key QR code">
      <path d={d} fill="black" />
    </svg>
  );
}
