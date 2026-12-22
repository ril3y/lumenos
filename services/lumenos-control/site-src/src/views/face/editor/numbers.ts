// Field text -> model numbers, as the old editor rounded them.

/** Seconds text -> whole hundreds of milliseconds. */
export const secs = (v: string) => Math.round(Number(v) * 10) * 100;

/** Text -> a whole number (NaN stays NaN). */
export const ints = (v: string) => Math.round(Number(v));

/** Clamp to [lo, hi]. */
export const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
