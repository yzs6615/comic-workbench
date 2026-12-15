// The page canvas: canvas.py ComicCanvas, interaction for interaction.
//
// Pixels: the page image, then one transparent lettering PNG per dialogue from the server (the
// exporter's own pixels), then the sound-effect layer. Vectors on top, in screen space: status
// tint, outlines, handles, masks, the stroke being drawn, crop marks.
//
// Mouse: left-drag pans (ScrollHandDrag) and a click (≤ 4 px) selects; on the selected outline a
// vertex within 6 px is dragged instead. In 圈选/切割 the left button draws. Double-click edits
// the translation. Right-click opens the menu for what is under the pointer. The wheel scrolls a
// page larger than the view and turns the page once there is nothing left to scroll; Ctrl+wheel
// zooms under the mouse. Space held shows the page as drawn. ←/→ turn pages.
import { useCallback, useEffect, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { assetUrl } from '../lib/api';
import type { BubbleData, PageDetail, Point } from '../lib/types';
import { STATUS_LABELS } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { area, bounds, onCaption, pathData, regionAt } from './geometry';

const TURN_NOTCH = 120;      // one wheel notch turns a page that is wholly in view
const TURN_PAST_END = 240;   // two more notches past the end of a page zoomed in
const TURN_PAUSE_MS = 140;   // least time between two turns
const MARGIN = 40;           // room beyond the page edge once zoomed in, for the crop marks
// Fill strength: what needs attention stands out, finished lettering stays readable (STATUS_ALPHA).
const STATUS_ALPHA: Record<string, number> = { doubt: 72, overflow: 72, check: 60, todo: 50, machine: 26, done: 12 };

interface View {
  scale: number;
  x: number;
  y: number;
}

type Gesture =
  | { kind: 'pan'; start: Point; origin: View; pointer: number }
  | { kind: 'vertex'; start: Point; id: number; index: number; draft: Point[]; pointer: number }
  | { kind: 'caption'; start: Point; id: number; shift: Point; pointer: number }
  | { kind: 'stroke'; points: Point[]; last: Point; pointer: number };

/** A page smaller than the view sits where zoom_fit puts it; a larger one scrolls within MARGIN. */
function clampAxis(pos: number, content: number, viewport: number, before = 0, after = 0) {
  if (content <= viewport - before - after) return before + (viewport - before - after - content) / 2;
  if (content <= viewport) return (viewport - content) / 2;
  return Math.min(MARGIN, Math.max(viewport - content - MARGIN, pos));
}

function wheelDelta(event: WheelEvent) {
  const legacy = (event as WheelEvent & { wheelDeltaY?: number }).wheelDeltaY;
  if (typeof legacy === 'number' && legacy !== 0) return legacy;
  return -event.deltaY * (event.deltaMode === 1 ? 40 : event.deltaMode === 2 ? 800 : 1.2);
}

/** Swap a layer's picture and geometry together, once the new picture is decoded: no flash. */
export function Layer({ src, x, y, w, h, hidden, ink }: { src: string; x: number; y: number; w: number; h: number; hidden?: boolean; ink?: number }) {
  const [shown, setShown] = useState({ src, x, y, w, h });
  useEffect(() => {
    if (src === shown.src && x === shown.x && y === shown.y) return;
    let alive = true;
    const image = new Image();
    image.src = src;
    image.decode().catch(() => undefined).then(() => alive && setShown({ src, x, y, w, h }));
    return () => {
      alive = false;
    };
  }, [src, x, y, w, h, shown.src, shown.x, shown.y]);
  return (
    <img
      className="cv-layer"
      data-ink={ink}
      src={shown.src}
      alt=""
      draggable={false}
      style={{ left: shown.x, top: shown.y, width: shown.w, height: shown.h, visibility: hidden ? 'hidden' : undefined }}
    />
  );
}

function pageUrl(detail: PageDetail) {
  return assetUrl(`/api/session/pages/${detail.page.id}/image`, { v: detail.page.version });
}

export function Canvas() {
  const wb = useWorkbench();
  const ed = useEditor();
  const { detail, selectedId, mode, draw, peek, original } = ed;
  const tint = wb.prefs.tint;
  const viewport = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [view, setView] = useState<View>({ scale: 1, x: 0, y: 0 });
  const fitted = useRef(true);
  const [gesture, setGesture] = useState<Gesture | null>(null);
  const gestureRef = useRef<Gesture | null>(null);
  gestureRef.current = gesture;
  const [hover, setHover] = useState<{ id: number | null; x: number; y: number } | null>(null);
  const lastPointer = useRef<Point | null>(null);
  const turn = useRef({ push: 0, at: 0 });
  // The page shown is the last one whose picture is decoded, so turning pages never flashes.
  const [shown, setShown] = useState<PageDetail | null>(null);
  const viewRef = useRef(view);
  viewRef.current = view;
  const sizeRef = useRef(size);
  sizeRef.current = size;

  const drawing = draw !== null && draw.kind !== 'merge' ? true : mode === 'cut';
  const page = shown?.page.id === detail?.page.id ? detail : shown;
  // 拟声词: while one is edited its draft layer replaces the page's, and its text box is outlined.
  const effectsPreview = ed.effectsPreview && page && ed.effectsPreview.pageId === page.page.id ? ed.effectsPreview : null;
  const effectsLayer = effectsPreview ? effectsPreview.layer : page?.effects.layer ?? null;
  const effectBox = effectsPreview?.box ?? null;
  const iw = page?.page.width ?? 0;
  const ih = page?.page.height ?? 0;

  // -- the view transform

  const clamp = useCallback(
    (v: View): View => ({
      scale: v.scale,
      x: clampAxis(v.x, iw * v.scale, sizeRef.current.w, 44, 44),
      y: clampAxis(v.y, ih * v.scale, sizeRef.current.h, 40, sizeRef.current.h > 360 ? 84 : 40),
    }),
    [iw, ih],
  );

  /** zoom_fit, leaving room for the crop marks and for the capsule floating at the foot. */
  const fitView = useCallback((): View | null => {
    const { w, h } = sizeRef.current;
    if (!iw || !ih || w < 4 || h < 4) return null;
    const side = 44;
    const top = 40;
    const bottom = h > 360 ? 84 : 40;
    const scale = Math.max(0.01, Math.min((w - side * 2) / iw, (h - top - bottom) / ih));
    return { scale, x: (w - iw * scale) / 2, y: top + (h - top - bottom - ih * scale) / 2 };
  }, [iw, ih]);

  const fit = useCallback(() => {
    fitted.current = true;
    const v = fitView();
    if (v) setView(v);
  }, [fitView]);

  /** zoom_by: around the mouse (wheel) or the middle of the view (buttons and keys). */
  const zoomBy = useCallback(
    (factor: number, anchor?: Point) => {
      if (!iw || !ih) return;
      const v = viewRef.current;
      const { w, h } = sizeRef.current;
      const minimum = Math.min(0.02, w / iw, h / ih);
      const target = Math.min(20, Math.max(minimum, v.scale * factor));
      if (Math.abs(target - v.scale) < 1e-9) return;
      fitted.current = false;
      const [ax, ay] = anchor ?? [w / 2, h / 2];
      const px = (ax - v.x) / v.scale;
      const py = (ay - v.y) / v.scale;
      setView(clamp({ scale: target, x: ax - px * target, y: ay - py * target }));
    },
    [clamp, iw, ih],
  );

  useLayoutEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      const next = { w: el.clientWidth, h: el.clientHeight };
      sizeRef.current = next;
      setSize(next);
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  // A new page is shown fitted to the window (set_page → zoom_fit), as soon as it is decoded.
  useEffect(() => {
    if (!detail) {
      setShown(null);
      return;
    }
    if (shown && shown.page.id === detail.page.id && shown.page.version === detail.page.version) {
      setShown(detail);
      return;
    }
    let alive = true;
    const image = new Image();
    image.src = pageUrl(detail);
    image.decode().catch(() => undefined).then(() => {
      if (!alive) return;
      fitted.current = true;
      setShown(detail);
    });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail]);

  // Keep fitted while fitted; otherwise keep the page in bounds.
  useLayoutEffect(() => {
    if (fitted.current) {
      const v = fitView();
      if (v) setView(v);
    } else {
      setView((v) => clamp(v));
    }
  }, [size, iw, ih, fitView, clamp, shown?.page.id]);

  useEffect(() => {
    ed.setZoom({ scale: view.scale, fit: fitted.current });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.scale]);

  // Preload the neighbouring pages so turning is instant.
  useEffect(() => {
    if (!detail) return;
    const pages = ed.session.pages;
    const here = pages.findIndex((p) => p.id === detail.page.id);
    for (const neighbour of [pages[here + 1], pages[here - 1]]) {
      if (neighbour) new Image().src = assetUrl(`/api/session/pages/${neighbour.id}/image`, { v: neighbour.version });
    }
  }, [detail, ed.session.pages]);

  const toScreen = useCallback((p: Point): Point => [view.x + p[0] * view.scale, view.y + p[1] * view.scale], [view]);
  const toPage = useCallback(
    (sx: number, sy: number, clampToPage = false): Point => {
      let x = (sx - view.x) / view.scale;
      let y = (sy - view.y) / view.scale;
      if (clampToPage) {
        x = Math.min(Math.max(0, x), iw);
        y = Math.min(Math.max(0, y), ih);
      }
      return [x, y];
    },
    [view, iw, ih],
  );
  const local = (event: { clientX: number; clientY: number }): Point => {
    const rect = viewport.current!.getBoundingClientRect();
    return [event.clientX - rect.left, event.clientY - rect.top];
  };

  const bubbles = page?.bubbles ?? [];
  const selectedBubble = bubbles.find((b) => b.id === selectedId) ?? null;

  /** ensureVisible(rect, 40, 40): scroll just enough to show a region. */
  const reveal = useCallback(
    (id: number) => {
      const bubble = (detail ?? shown)?.bubbles.find((b) => b.id === id);
      if (!bubble) return;
      const v = viewRef.current;
      const { w, h } = sizeRef.current;
      const b = bounds(bubble.points);
      let { x, y } = v;
      const left = v.x + b.left * v.scale - 40;
      const right = v.x + b.right * v.scale + 40;
      const top = v.y + b.top * v.scale - 40;
      const bottom = v.y + b.bottom * v.scale + 40;
      if (right > w) x -= right - w;
      if (left + (x - v.x) < 0) x -= left + (x - v.x);
      if (bottom > h) y -= bottom - h;
      if (top + (y - v.y) < 0) y -= top + (y - v.y);
      if (x !== v.x || y !== v.y) setView(clamp({ scale: v.scale, x, y }));
    },
    [clamp, detail, shown],
  );

  useImperativeHandle(
    ed.canvas,
    () => ({
      zoomBy: (factor) => zoomBy(factor),
      zoomTo: (scale) => zoomBy(scale / viewRef.current.scale),
      fit,
      reveal,
      focus: () => viewport.current?.focus({ preventScroll: true }),
      isBusy: () => gestureRef.current !== null && gestureRef.current.kind !== 'pan',
      pointer: () => lastPointer.current,
    }),
    [fit, reveal, zoomBy],
  );

  // -- the wheel (a non-passive listener, so the page itself never scrolls)

  const wheelState = useRef({ zoomBy, clamp, drawingStroke: false, stepPage: ed.stepPage, iw, ih });
  wheelState.current = { zoomBy, clamp, drawingStroke: gesture?.kind === 'stroke', stepPage: ed.stepPage, iw, ih };
  useEffect(() => {
    const el = viewport.current;
    if (!el) return;
    const onWheel = (event: WheelEvent) => {
      const s = wheelState.current;
      if (!s.iw) return;
      event.preventDefault();
      const delta = wheelDelta(event);
      if (event.ctrlKey || event.metaKey) {
        turn.current.push = 0;
        const rect = el.getBoundingClientRect();
        s.zoomBy(1.2 ** (delta / 120), [event.clientX - rect.left, event.clientY - rect.top]);
        return;
      }
      const v = viewRef.current;
      const { w, h } = sizeRef.current;
      const contentH = s.ih * v.scale;
      const contentW = s.iw * v.scale;
      if (event.shiftKey || (Math.abs(event.deltaX) > Math.abs(event.deltaY) && contentW > w)) {
        const dx = event.shiftKey ? event.deltaY || event.deltaX : event.deltaX;
        setView(s.clamp({ ...v, x: v.x - dx }));
        return;
      }
      if (!delta) return;
      const scrollable = contentH > h;
      const minY = h - contentH - MARGIN;
      const atEnd = !scrollable || (delta < 0 ? v.y <= minY + 0.5 : v.y >= MARGIN - 0.5);
      if (!atEnd || s.drawingStroke) {
        turn.current.push = 0;
        const dy = event.deltaMode === 1 ? event.deltaY * 40 : event.deltaY;
        fitted.current = false;
        setView(s.clamp({ ...v, y: v.y - dy }));
        return;
      }
      const t = turn.current;
      if (t.push * delta < 0) t.push = 0;               // the wheel changed direction
      t.push += delta;
      const now = performance.now();
      if (now - t.at < TURN_PAUSE_MS) {
        t.push = 0;                                     // the page just turned: let a fast spin settle
        return;
      }
      const needed = scrollable ? TURN_PAST_END : TURN_NOTCH;
      if (Math.abs(t.push) >= needed) {
        t.push = 0;
        t.at = now;
        s.stepPage(delta < 0 ? 1 : -1, { wheel: true });
      }
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  // -- pointer

  /** Whether the pointer is on the selected region's translation box beside lettering on the artwork. */
  const captionAt = (screen: Point): boolean => {
    if (!selectedBubble?.beside || mode !== 'normal' || drawing) return false;
    const [x, y] = toPage(...screen);
    return onCaption(selectedBubble, x, y);
  };

  const vertexAt = (screen: Point): number | null => {
    if (!selectedBubble || mode !== 'normal' || drawing) return null;
    let closest: number | null = null;
    let best = 6 ** 2;
    selectedBubble.points.forEach((p, index) => {
      const [x, y] = toScreen(p);
      const d = (x - screen[0]) ** 2 + (y - screen[1]) ** 2;
      if (d <= best) {
        closest = index;
        best = d;
      }
    });
    return closest;
  };

  const onPointerDown = (event: React.PointerEvent) => {
    if (event.button !== 0 || !page) return;
    const el = viewport.current!;
    el.focus({ preventScroll: true });
    ed.setMenu(null);
    const screen = local(event);
    if (drawing) {
      const [x, y] = toPage(...screen);
      if (x >= 0 && y >= 0 && x <= iw && y <= ih) {
        el.setPointerCapture(event.pointerId);
        setGesture({ kind: 'stroke', points: [toPage(...screen, true)], last: screen, pointer: event.pointerId });
      }
      event.preventDefault();
      return;
    }
    const index = vertexAt(screen);
    el.setPointerCapture(event.pointerId);
    if (index !== null && selectedBubble) {
      setGesture({ kind: 'vertex', start: screen, id: selectedBubble.id, index, draft: [...selectedBubble.points], pointer: event.pointerId });
    } else if (captionAt(screen) && selectedBubble) {
      setGesture({ kind: 'caption', start: screen, id: selectedBubble.id, shift: [0, 0], pointer: event.pointerId });
    } else {
      setGesture({ kind: 'pan', start: screen, origin: viewRef.current, pointer: event.pointerId });
    }
    setHover(null);
    event.preventDefault();
  };

  const onPointerMove = (event: React.PointerEvent) => {
    const screen = local(event);
    if (page) lastPointer.current = toPage(...screen);
    const g = gestureRef.current;
    if (!g) {
      if (!drawing && page) {
        const [x, y] = toPage(...screen);
        const id = regionAt(bubbles, x, y);
        setHover(id === null && hover?.id == null ? null : { id, x: screen[0], y: screen[1] });
      }
      return;
    }
    if (g.kind === 'pan') {
      fitted.current = false;
      setView(clamp({ ...g.origin, x: g.origin.x + screen[0] - g.start[0], y: g.origin.y + screen[1] - g.start[1] }));
    } else if (g.kind === 'vertex') {
      const draft = [...g.draft];
      draft[g.index] = toPage(...screen, true);
      setGesture({ ...g, draft });
    } else if (g.kind === 'caption') {
      const scale = viewRef.current.scale;
      setGesture({ ...g, shift: [(screen[0] - g.start[0]) / scale, (screen[1] - g.start[1]) / scale] });
    } else if (g.kind === 'stroke') {
      if (Math.hypot(screen[0] - g.last[0], screen[1] - g.last[1]) >= 2) {
        setGesture({ ...g, points: [...g.points, toPage(...screen, true)], last: screen });
      }
    }
  };

  const onPointerUp = (event: React.PointerEvent) => {
    const g = gestureRef.current;
    if (!g || event.pointerId !== g.pointer) return;
    viewport.current?.releasePointerCapture(event.pointerId);
    setGesture(null);
    const screen = local(event);
    if (g.kind === 'pan') {
      if (Math.abs(screen[0] - g.start[0]) + Math.abs(screen[1] - g.start[1]) <= 4 && page) {
        const [x, y] = toPage(...screen);
        ed.pick(regionAt(bubbles, x, y));
      }
      return;
    }
    if (g.kind === 'caption') {
      const scale = viewRef.current.scale;
      const [dx, dy] = [(screen[0] - g.start[0]) / scale, (screen[1] - g.start[1]) / scale];
      if (Math.abs(screen[0] - g.start[0]) + Math.abs(screen[1] - g.start[1]) > 3) {
        void ed.edit('moveCaption', { id: g.id, dx: Math.round(dx), dy: Math.round(dy) });
      }
      return;
    }
    if (g.kind === 'vertex') {
      const moved = Math.abs(screen[0] - g.start[0]) + Math.abs(screen[1] - g.start[1]) > 3;
      const points = [...g.draft];
      points[g.index] = toPage(...screen, true);
      const distinct = new Set(points.map((p) => `${p[0]},${p[1]}`)).size;
      if (moved && distinct >= 3 && area(points) >= 4) ed.reshape(g.id, points);
      return;
    }
    const points = [...g.points, toPage(...screen, true)];
    const last = points[points.length - 1];
    const before = points[points.length - 2];
    if (before && last[0] === before[0] && last[1] === before[1]) points.pop();
    if (points.length > 1 && points[points.length - 1][0] === points[0][0] && points[points.length - 1][1] === points[0][1]) points.pop();
    if (points.length >= 3 && area(points) >= 4) void ed.strokeDone(points);
    else if (draw?.kind !== 'split' && mode !== 'cut') ed.cancelDraw();
  };

  const onDoubleClick = (event: React.MouseEvent) => {
    if (event.button !== 0 || drawing || mode !== 'normal' || !page) return;
    const [x, y] = toPage(...local(event));
    const id = regionAt(bubbles, x, y);
    if (id !== null) ed.activate(id);
  };

  const onContextMenu = (event: React.MouseEvent) => {
    event.preventDefault();
    if (gestureRef.current?.kind === 'stroke' || !page) return;
    const [x, y] = toPage(...local(event));
    const id = regionAt(bubbles, x, y);
    if (id !== null) ed.select(id);
    viewport.current?.focus({ preventScroll: true });
    ed.setMenu({ x: event.clientX, y: event.clientY, kind: id === null ? 'page' : 'region', id, at: [x, y] });
  };

  // -- keys while the canvas has focus (keyPressEvent / keyReleaseEvent)

  const onKeyDown = (event: React.KeyboardEvent) => {
    const plain = !event.ctrlKey && !event.altKey && !event.metaKey && !event.shiftKey;
    if ((event.key === 'ArrowLeft' || event.key === 'ArrowRight') && plain) {
      if (!gestureRef.current || gestureRef.current.kind === 'pan') ed.stepPage(event.key === 'ArrowRight' ? 1 : -1);
    } else if (event.key === ' ' && !drawing) {
      if (!event.repeat) ed.setPeek(true);
    } else if (event.key === 'Enter' && plain && !drawing && selectedId !== null) {
      ed.activate(selectedId);
    } else if (event.key === 'Escape' && gestureRef.current?.kind === 'vertex') {
      setGesture(null);
    } else if (event.key === 'Escape' && mode !== 'normal') {
      setGesture(null);
      ed.setMode('normal');
    } else if (event.key === 'Escape' && draw) {
      setGesture(null);
      ed.cancelDraw();
      if (draw.kind === 'split' || draw.kind === 'merge') wb.say(draw.kind === 'split' ? '已取消拆分。' : '已取消合并。');
      else if (draw.kind === 'effect') wb.say('已取消圈选拟声词。');
    } else {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  };
  const onKeyUp = (event: React.KeyboardEvent) => {
    if (event.key === ' ') {
      ed.setPeek(false);
      event.preventDefault();
    }
  };

  // Leaving the window or the canvas ends a peek, like focusOutEvent.
  useEffect(() => {
    const off = () => ed.setPeek(false);
    window.addEventListener('blur', off);
    return () => window.removeEventListener('blur', off);
  }, [ed]);

  // -- drawing

  const hideInk = peek || original;
  const vectors = useMemo(() => {
    const captionShift = gesture?.kind === 'caption' ? gesture.shift : null;
    if (!page || peek) return null;
    const vertexDraft = gesture?.kind === 'vertex' ? gesture : null;
    const mergeTarget = draw?.kind === 'merge' ? draw : null;
    return bubbles.map((bubble: BubbleData) => {
      const isSelected = bubble.id === selectedId;
      const points = vertexDraft && vertexDraft.id === bubble.id ? vertexDraft.draft : bubble.points;
      const d = pathData(points, toScreen);
      if (!d) return null;
      if (mode === 'delete' && hover?.id === bubble.id) {
        return <path key={bubble.id} d={d} className="cv-doomed" />;
      }
      if (mergeTarget && (bubble.id === mergeTarget.other || (bubble.id === hover?.id && bubble.id !== mergeTarget.id))) {
        return <path key={bubble.id} d={d} className={`cv-merge ${bubble.id === mergeTarget.other ? 'on' : ''}`} />;
      }
      const tinted = tint && !original;
      const alpha = (STATUS_ALPHA[bubble.status] ?? 0) / 255 / (isSelected ? 2 : 1);
      return (
        <g key={bubble.id}>
          <path
            d={d}
            className={`cv-outline ${isSelected ? 'selected' : tinted ? 'tinted' : 'idle'}`}
            style={{
              fill: tinted ? `var(--status-${bubble.status})` : 'none',
              fillOpacity: tinted ? alpha : 0,
              stroke: isSelected ? undefined : tinted ? `var(--status-${bubble.status})` : undefined,
            }}
          />
          {isSelected && bubble.erase && <path d={pathData(bubble.erase, toScreen)} className="cv-mask erase" />}
          {isSelected && bubble.layout && (
            <path
              d={pathData(
                (bubble.beside ? bubble.caption ?? bubble.layout : bubble.layout).map(([x, y]) =>
                  (captionShift && bubble.beside ? [x + captionShift[0], y + captionShift[1]] : [x, y]) as Point),
                toScreen,
              )}
              className={`cv-mask layout ${bubble.beside ? 'caption' : ''}`}
            />
          )}
        </g>
      );
    });
  }, [page, peek, gesture, draw, bubbles, selectedId, toScreen, mode, hover?.id, tint, original]);

  const handles = !peek && selectedBubble && mode === 'normal' && !drawing && draw?.kind !== 'merge'
    ? (gesture?.kind === 'vertex' && gesture.id === selectedBubble.id ? gesture.draft : selectedBubble.points).map((p, i) => {
        const [x, y] = toScreen(p);
        return <circle key={i} cx={x} cy={y} r={3.5} className="cv-handle" />;
      })
    : null;

  const stroke = gesture?.kind === 'stroke' ? gesture.points : null;
  const pageRect = page ? { x: view.x, y: view.y, w: iw * view.scale, h: ih * view.scale } : null;
  const scanning = wb.scan.running && wb.scan.pageId === page?.page.id;
  // The batch out for translation: its balloons on this page sweep until their translation is back
  // (the model answers in the order asked, so the first `received` of the batch are in).
  const batchIds = wb.translate.running ? wb.translate.batchIds ?? [] : [];
  const arrived = new Set(batchIds.slice(0, wb.translate.received ?? 0));
  const translating = page ? page.bubbles.filter((b) => batchIds.includes(b.id) && b.points.length > 2) : [];
  const hovered = hover?.id != null && !gesture && !drawing && mode === 'normal' ? bubbles.find((b) => b.id === hover.id) : null;

  const cursor = gesture?.kind === 'pan' ? 'grabbing'
    : drawing ? 'crosshair'
    : mode === 'delete' || draw?.kind === 'merge' ? (hover?.id != null ? 'pointer' : 'default')
    : gesture?.kind === 'caption' || (hover && (vertexAt([hover.x, hover.y]) !== null || captionAt([hover.x, hover.y]))) ? 'move' : 'grab';

  return (
    <div
      ref={viewport}
      className={`cv ${peek ? 'peeking' : ''}`}
      tabIndex={0}
      role="application"
      aria-label="漫画画布"
      aria-description="左右键翻页，方括号选择对白，回车编辑译文。按住空格查看原图。"
      style={{ cursor }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => setGesture(null)}
      onPointerLeave={() => setHover(null)}
      onDoubleClick={onDoubleClick}
      onContextMenu={onContextMenu}
      onKeyDown={onKeyDown}
      onKeyUp={onKeyUp}
      onBlur={() => ed.setPeek(false)}
    >
      {page && pageRect && (
        <>
          <div
            className="cv-stage"
            style={{ width: iw, height: ih, transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }}
          >
            <img className="cv-page" src={pageUrl(page)} alt={`第 ${page.page.index} 页`} draggable={false} width={iw} height={ih} />
            {page.bubbles.map((b) =>
              b.ink ? (
                <Layer
                  key={b.id}
                  src={assetUrl(`/api/session/pages/${page.page.id}/bubbles/${b.id}/ink.png`, { k: b.ink.key })}
                  x={b.ink.x + (gesture?.kind === 'caption' && gesture.id === b.id ? gesture.shift[0] : 0)}
                  y={b.ink.y + (gesture?.kind === 'caption' && gesture.id === b.id ? gesture.shift[1] : 0)}
                  w={b.ink.w}
                  h={b.ink.h}
                  hidden={hideInk}
                  ink={b.id}
                />
              ) : null,
            )}
            {effectsLayer && (
              <Layer
                src={assetUrl(`/api/session/pages/${page.page.id}/effects.png`, { k: effectsLayer.key })}
                x={effectsLayer.x}
                y={effectsLayer.y}
                w={effectsLayer.w}
                h={effectsLayer.h}
                hidden={hideInk}
              />
            )}
            {scanning && <div className="cv-scanline" />}
            {translating.map((b) => {
              const xs = b.points.map((p) => p[0]);
              const ys = b.points.map((p) => p[1]);
              const left = Math.min(...xs);
              const top = Math.min(...ys);
              return (
                <div
                  key={b.id}
                  className={`cv-translating ${arrived.has(b.id) ? 'got' : ''}`}
                  data-id={b.id}
                  style={{
                    left,
                    top,
                    width: Math.max(...xs) - left,
                    height: Math.max(...ys) - top,
                    clipPath: `polygon(${b.points.map(([x, y]) => `${x - left}px ${y - top}px`).join(', ')})`,
                  }}
                />
              );
            })}
          </div>
          <svg className="cv-vectors" width={size.w} height={size.h} aria-hidden="true">
            <Tonbo rect={pageRect} />
            {vectors}
            {draw?.kind === 'split' &&
              draw.parts.map((part, i) => (
                <g key={i}>
                  <path d={pathData(part, toScreen)} className="cv-part" />
                  <text x={toScreen(part[0])[0] + 4} y={toScreen(part[0])[1] - 6} className="cv-part-no">{i + 1}</text>
                </g>
              ))}
            {handles}
            {effectBox && (
              <rect
                className="cv-effect-box"
                x={toScreen([effectBox.x, effectBox.y])[0]}
                y={toScreen([effectBox.x, effectBox.y])[1]}
                width={effectBox.width * view.scale}
                height={effectBox.height * view.scale}
              />
            )}
            {stroke && stroke.length > 1 && (
              <path d={pathData(stroke, toScreen)} className="cv-stroke" />
            )}
          </svg>
          {wb.prefs.theme === 'dark' && <Rulers view={view} size={size} />}
        </>
      )}
      {hovered && hover && (
        <div className="cv-tip" style={{ left: hover.x + 14, top: hover.y + 18 }} role="tooltip">
          <b>对白 {hovered.index} · {STATUS_LABELS[hovered.status]}</b>
          {hovered.source.trim() && <span>原文：{hovered.source.length > 40 ? `${hovered.source.slice(0, 40)}…` : hovered.source}</span>}
          {hovered.translation.trim() && (
            <span>译文：{hovered.translation.length > 40 ? `${hovered.translation.slice(0, 40)}…` : hovered.translation}</span>
          )}
        </div>
      )}
      {!page && detail === null && ed.session.pages.length === 0 && <EmptyCanvas />}
    </div>
  );
}

/** 工艺 1 — Tonbo: corner double right-angles and edge-centre crosses around the page, 1px. */
function Tonbo({ rect }: { rect: { x: number; y: number; w: number; h: number } }) {
  const { x, y, w, h } = rect;
  const gap = 6;
  const len = 18;
  const step = 5;
  const corners: [number, number, number, number][] = [
    [x, y, -1, -1],
    [x + w, y, 1, -1],
    [x, y + h, -1, 1],
    [x + w, y + h, 1, 1],
  ];
  let d = '';
  for (const [cx, cy, sx, sy] of corners) {
    for (const k of [0, step]) {
      // horizontal arm, then vertical arm, each offset outward from the trim corner
      d += `M${cx + sx * (gap + k)} ${cy + sy * k}h${sx * len}`;
      d += `M${cx + sx * k} ${cy + sy * (gap + k)}v${sy * len}`;
    }
  }
  const mids: [number, number, 'h' | 'v'][] = [
    [x + w / 2, y - gap - 10, 'v'],
    [x + w / 2, y + h + gap + 10, 'v'],
    [x - gap - 10, y + h / 2, 'h'],
    [x + w + gap + 10, y + h / 2, 'h'],
  ];
  for (const [mx, my] of mids) d += `M${mx - 8} ${my}h16M${mx} ${my - 8}v16`;
  return (
    <g className="cv-tonbo">
      <path d={d} />
      {[3, 7].map((inset) => (
        <rect key={inset} className="cv-guide" x={x - inset} y={y - inset} width={w + inset * 2} height={h + inset * 2} />
      ))}
    </g>
  );
}

/** Night: fine rulers along the top and left edge of the canvas, in page pixels. */
function Rulers({ view, size }: { view: View; size: { w: number; h: number } }) {
  const unit = [10, 20, 50, 100, 200, 500].find((u) => u * view.scale >= 6) ?? 1000;
  const ticks = (length: number, offset: number) => {
    const out: { at: number; major: boolean }[] = [];
    const first = Math.ceil(-offset / view.scale / unit) * unit;
    for (let v = first; (v * view.scale + offset) < length; v += unit) {
      out.push({ at: v * view.scale + offset, major: v % (unit * 10) === 0 });
      if (out.length > 600) break;
    }
    return out;
  };
  return (
    <svg className="cv-rulers" width={size.w} height={size.h} aria-hidden="true">
      {ticks(size.w, view.x).map((t) => (
        <line key={`x${t.at}`} x1={t.at} x2={t.at} y1={0} y2={t.major ? 9 : 4} />
      ))}
      {ticks(size.h, view.y).map((t) => (
        <line key={`y${t.at}`} y1={t.at} y2={t.at} x1={0} x2={t.major ? 9 : 4} />
      ))}
    </svg>
  );
}

function EmptyCanvas() {
  const wb = useWorkbench();
  return (
    <div className="cv-empty">
      <p className="cv-empty-title">这个工程还没有页面</p>
      <p>把漫画原图拖进窗口，或者</p>
      <div className="cv-empty-actions">
        <button type="button" className="btn btn-primary" onClick={() => void wb.importImages()}>导入图片…</button>
        <button type="button" className="btn" onClick={() => void wb.importFolder()}>导入文件夹…</button>
      </div>
    </div>
  );
}
