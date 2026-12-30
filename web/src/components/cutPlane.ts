/** First nearest sample, including on irregular or descending axes. */
export function nearestSample(axis: number[], value: number, origin = axis[0]): number {
  // Allow roundoff in forming the coordinates and subtracting them, even
  // near zero after a large offset from the origin (visualization/slices.py).
  const noise = 4 * Number.EPSILON * Math.max(Math.abs(value), Math.abs(value - origin));
  let best = 0;
  for (let i = 0; i < axis.length; i++) {
    if (axis[i] === value) return i;
    if (Math.abs(axis[i] - value) + noise < Math.abs(axis[best] - value)) best = i;
  }
  return best;
}

export const planeStep = ([first, last]: [number, number], n: number) =>
  n > 1 ? (last - first) / (n - 1) : 0;

/** Nearest plane on a regular axis, with midpoint ties going to the first index. */
export function nearestPlane(range: [number, number], n: number, value: number): number {
  const step = planeStep(range, n);
  if (step === 0) return 0;
  const first = range[0];
  const i = Math.floor((value - first) / step);
  if (i < 0) return 0;
  if (i >= n - 1) return n - 1;
  return i + nearestSample([first + i * step, first + (i + 1) * step], value, first);
}
