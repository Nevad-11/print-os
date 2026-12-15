/** Shelf packing of visible, axis-aligned bounds. Do not mutate until all pieces fit. */
export function arrange(
  parts: { id: string; width: number; depth: number; height: number }[],
  x: number,
  y: number,
  z: number,
  gap = 5,
) {
  if (!(x > 0 && y > 0 && z > 0)) return null;
  let left = 0,
    top = 0,
    row = 0;
  const result = new Map<string, [number, number]>();
  for (const p of [...parts].sort((a, b) => b.depth - a.depth)) {
    if (p.width > x || p.height > z) return null;
    if (left + p.width > x) {
      top += row + gap;
      left = row = 0;
    }
    if (top + p.depth > y) return null;
    result.set(p.id, [left - x / 2, top - y / 2]);
    left += p.width + gap;
    row = Math.max(row, p.depth);
  }
  return result;
}
