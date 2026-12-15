// Page geometry and reading-order navigation, ported line for line from canvas.py and app.py.
import type { BubbleData, Lines, Point } from '../lib/types';

/** canvas._area: the shoelace area of an outline. */
export function area(points: Point[]): number {
  let sum = 0;
  for (let i = 0; i < points.length; i += 1) {
    const [x, y] = points[i];
    const [nx, ny] = points[(i + 1) % points.length];
    sum += x * ny - y * nx;
  }
  return Math.abs(sum) / 2;
}

/** QPainterPath.contains for a polygon (odd-even fill, Qt's default for addPolygon). */
export function contains(points: Point[], x: number, y: number): boolean {
  let inside = false;
  for (let i = 0, j = points.length - 1; i < points.length; j = i, i += 1) {
    const [xi, yi] = points[i];
    const [xj, yj] = points[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** ComicCanvas.region_at: the topmost region under a page point (later regions sit on top). */
export function regionAt(bubbles: BubbleData[], x: number, y: number): number | null {
  for (let i = bubbles.length - 1; i >= 0; i -= 1) {
    if (bubbles[i].points.length >= 3 && contains(bubbles[i].points, x, y)) return bubbles[i].id;
  }
  // The translation of lettering on the artwork, lettered beside it, belongs to that region too.
  for (let i = bubbles.length - 1; i >= 0; i -= 1) {
    if (onCaption(bubbles[i], x, y)) return bubbles[i].id;
  }
  return null;
}

/** Whether (x, y) is in the box beside lettering on the artwork that holds its translation. */
export function onCaption(bubble: BubbleData, x: number, y: number): boolean {
  const box = bubble.caption ?? bubble.layout;
  return !!bubble.beside && !!box && box.length >= 3 && contains(box, x, y);
}

export function bounds(points: Point[]) {
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
  for (const [x, y] of points) {
    left = Math.min(left, x);
    top = Math.min(top, y);
    right = Math.max(right, x);
    bottom = Math.max(bottom, y);
  }
  return { left, top, right, bottom };
}

function compare(a: [number, number], b: [number, number]) {
  return a[0] - b[0] || a[1] - b[1];
}

/**
 * Workbench.neighbour_line: (page id, bubble id) `step` lines on from the selected one in reading
 * order, across pages, or null. `unfinished` skips final lines; `wrap` goes round the chapter.
 */
export function neighbourLine(
  lines: Lines,
  pageIds: number[],
  pageId: number | null,
  selectedId: number | null,
  step: number,
  { unfinished = false, wrap = false } = {},
): [number, number] | null {
  const rank = new Map(pageIds.map((id, i) => [id, i]));
  const seen = new Map<number, number>();
  const keys: { key: [number, number]; page: number; bubble: number; final: boolean }[] = [];
  for (const [page, bubble, final] of lines.lines) {
    const n = seen.get(page) ?? 0;
    seen.set(page, n + 1);
    keys.push({ key: [rank.get(page) ?? -1, n], page, bubble, final });
  }
  let here = keys.find((k) => k.bubble === selectedId)?.key;
  if (!here) {
    const page = pageId === null ? -1 : (rank.get(pageId) ?? -1);
    here = step > 0 ? [page, -0.5] : [page, Infinity];
  }
  const wanted = keys.filter((k) => !(unfinished && k.final));
  let ahead = wanted.filter((k) => (step > 0 ? compare(k.key, here!) > 0 : compare(k.key, here!) < 0));
  if (!ahead.length && wrap) ahead = wanted.filter((k) => compare(k.key, here!) !== 0);
  if (!ahead.length) return null;
  const pick = step > 0 ? ahead[0] : ahead[ahead.length - 1];
  return [pick.page, pick.bubble];
}

/** ChapterWorkflow.jump_to_next: the first of `places` after the selected line, wrapping round. */
export function nextPlace(
  places: [number, number][],
  lines: Lines,
  pageIds: number[],
  pageId: number | null,
  selectedId: number | null,
): { place: [number, number]; index: number; total: number } | null {
  if (!places.length) return null;
  const order = new Map(pageIds.map((id, i) => [id, i]));
  const rank = new Map(lines.lines.map(([, bubble], i) => [bubble, i]));
  const ranked = places
    .map(([page, bubble]) => ({ key: [order.get(page) ?? -1, rank.get(bubble) ?? -1] as [number, number], page, bubble }))
    .sort((a, b) => compare(a.key, b.key));
  const here: [number, number] = [pageId === null ? -1 : (order.get(pageId) ?? -1), selectedId === null ? -1 : (rank.get(selectedId) ?? -1)];
  const pick = ranked.find((r) => compare(r.key, here) > 0) ?? ranked[0];
  return { place: [pick.page, pick.bubble], index: ranked.indexOf(pick) + 1, total: ranked.length };
}

export function pathData(points: Point[], toScreen: (p: Point) => Point): string {
  if (points.length < 2) return '';
  let d = '';
  points.forEach((p, i) => {
    const [x, y] = toScreen(p);
    d += `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`;
  });
  return `${d}Z`;
}
