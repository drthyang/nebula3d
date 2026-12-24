export function tempNum(t: string | null): number {
  const m = t?.match(/(\d+(?:\.\d+)?)/);
  return m ? Number(m[1]) : 1e9;
}
