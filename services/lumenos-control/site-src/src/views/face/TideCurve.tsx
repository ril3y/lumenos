// The Mirror's tide curve (apps/tides.js tideCurve, viewBox 0 0 200 36, stretched): one cycle,
// low to high to low, with the dot at the phase.
const pt = (t: number): [number, number] => [8 + 184 * t, 18 + 11 * Math.cos(t * Math.PI * 2)];

const PATH = Array.from({ length: 49 }, (_, i) => {
  const [x, y] = pt(i / 48);
  return (i ? 'L' : 'M') + x.toFixed(1) + ' ' + y.toFixed(1);
}).join('');
const [DOT_X, DOT_Y] = pt(0.3);

export function TideCurve() {
  return (
    <svg className="s-curve" viewBox="0 0 200 36" preserveAspectRatio="none" aria-hidden="true">
      <path d={PATH} />
      <circle cx={DOT_X.toFixed(1)} cy={DOT_Y.toFixed(1)} r="3.5" />
    </svg>
  );
}
