import type { PageInfo, Pt, Rect4 } from "./types";

/** PDF user space (origin bottom-left, unrotated) <-> CSS pixels of the displayed page. */
export function toView(p: PageInfo, z: number, [x, y]: Pt): Pt {
  const [x0, y0, x1, y1] = p.box;
  switch (p.rotation) {
    case 90: return [(y - y0) * z, (x - x0) * z];
    case 180: return [(x1 - x) * z, (y - y0) * z];
    case 270: return [(y1 - y) * z, (x1 - x) * z];
    default: return [(x - x0) * z, (y1 - y) * z];
  }
}

export function toUser(p: PageInfo, z: number, [vx, vy]: Pt): Pt {
  const [x0, y0, x1, y1] = p.box;
  const x = vx / z, y = vy / z;
  switch (p.rotation) {
    case 90: return [x0 + y, y0 + x];
    case 180: return [x1 - x, y0 + y];
    case 270: return [x1 - y, y1 - x];
    default: return [x0 + x, y1 - y];
  }
}

export const norm = (a: Pt, b: Pt): Rect4 => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];

export function viewRect(p: PageInfo, z: number, r: Rect4) {
  const [x0, y0, x1, y1] = norm(toView(p, z, [r[0], r[1]]), toView(p, z, [r[2], r[3]]));
  return { x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
}

export const bounds = (q: Pt[]): Rect4 => [Math.min(...q.map((p) => p[0])), Math.min(...q.map((p) => p[1])), Math.max(...q.map((p) => p[0])), Math.max(...q.map((p) => p[1]))];
export const overlaps = (a: Rect4, b: Rect4) => a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];

/** Sub-quad of a text line between two character positions. */
export function charQuad(line: { quad: Pt[]; stops: number[] }, a: number, b: number): Pt[] {
  const [tl, tr, br, bl] = line.quad;
  const len = Math.hypot(tr[0] - tl[0], tr[1] - tl[1]) || 1;
  const d: Pt = [(tr[0] - tl[0]) / len, (tr[1] - tl[1]) / len];
  const s = a < line.stops.length ? line.stops[a] : len, e = b < line.stops.length ? line.stops[b] : len;
  const at = (o: Pt, l: number): Pt => [o[0] + d[0] * l, o[1] + d[1] * l];
  return [at(tl, s), at(tl, e), at(bl, e), at(bl, s)];
}

export function charAt(line: { quad: Pt[]; stops: number[] }, u: Pt): number {
  const [tl, tr] = line.quad;
  const len = Math.hypot(tr[0] - tl[0], tr[1] - tl[1]) || 1;
  const pos = ((u[0] - tl[0]) * (tr[0] - tl[0]) + (u[1] - tl[1]) * (tr[1] - tl[1])) / len;
  const st = [...line.stops, len];
  for (let i = 0; i < line.stops.length; i++) if (pos < (st[i] + st[i + 1]) / 2) return i;
  return line.stops.length;
}
