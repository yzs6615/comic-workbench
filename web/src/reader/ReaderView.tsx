// 双语阅读器 (reader_dialog.ReaderDialog): a chapter of a book on the shelf, page by page or as one
// continuous strip, drawn as the exports deliver it. Hold the mouse or Space for the original;
// click a bubble to correct its line in place. Where reading stopped, and the bookmarks, are kept
// in the shelf like the desktop reader. Every keyboard action lands in 0ms: nothing here animates.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { LeafTabs } from '../components/LeafTabs';
import { Menu, type MenuEntry } from '../editor/Menu';
import { api, ApiError, assetUrl } from '../lib/api';
import { comboOf, isTyping } from '../lib/hotkeys';
import { registerPending } from '../lib/pending';
import { shell } from '../lib/shell';
import type { ReaderBookmark, ReaderData, ReaderPage, ReaderPageDetail, ReadingMode } from '../lib/types';
import { useWorkbench } from '../store';
import { ReaderEdit, type EditTarget } from './ReaderEdit';

/** A mark given up (放弃修改并离开) before its turn came: never sent, and nothing to say about it. */
class GivenUp extends Error {}

export const ZOOMS = [50, 75, 100, 125, 150, 175, 200, 250, 300]; // 100 = 适合窗口
const GAP = 10;               // between pages in continuous reading
const PAD = 16;               // around the page turned to, in single-page reading…
const FOOT = 76;              // …whose foot stays clear of the floating capsule
const COLUMN = 1.1;           // the reading column of a strip: this many window heights wide…
const COLUMN_MIN = 560;       // …and never narrower than this
const TURN_NOTCH = 120;       // the wheel turns a page wholly in view after one notch…
const TURN_PAST_END = 240;    // …and one scrolled to its end after two more
const TURN_PAUSE_MS = 140;
const HOLD_MS = 350;          // press and hold: the original
const SAVE_MS = 220;          // where reading stopped is written this long after it settles
const LEAVING_WAIT = 4000;     // an opening waits at most this long for the place the last reader left

/** The place the reader last left in this window, on its way to be written: the next opening waits
 *  for it, so it never overtakes that place and leaves it refused. */
let lastLeaving: Promise<unknown> = Promise.resolve();
export const CONTROLS =
  '左右方向键翻页，Ctrl 加左右方向键切章。滚轮滚动或翻页，Ctrl 加滚轮缩放，放大后按 Shift 加左右方向键横移。' +
  'Ctrl+0 恢复适合窗口。按住空格或鼠标查看原图，松开恢复。按回车选择本页对白。';
export const HINT = '左右键翻页 · 滚轮滚动或翻页 · 点气泡改对白 · 按住空格看原图';

interface Box { x: number; y: number; w: number; h: number }
interface Layout { indices: number[]; rects: Box[]; width: number; height: number }
type Place = (lay: Layout, el: HTMLDivElement) => void;
type MenuKind = 'chapters' | 'bookmarks' | 'pages' | 'zoom' | 'lines';

/** ReadingArea._layout: a normal page fits the window; a tall strip keeps the reading width. */
function layoutOf(pages: ReaderPage[], mode: ReadingMode, index: number, zoom: number, vw: number, vh: number): Layout {
  const width = Math.max(1, vw);
  const paged = mode === 'paged';
  const indices = paged ? (pages.length ? [Math.min(Math.max(0, index), pages.length - 1)] : []) : pages.map((_, i) => i);
  const pad = paged ? PAD : 0;
  const foot = paged ? FOOT : 0;
  const fitHeight = vh - pad - foot;
  const rects: Box[] = [];
  let y = pad;
  let content = width;
  for (const i of indices) {
    const pw = Math.max(1, pages[i].width);
    const ph = Math.max(1, pages[i].height);
    const room = width - (paged ? 2 * pad : 0);
    // Strips are read in a column about as wide as the window is tall, not stretched edge to edge.
    let w = Math.min(room, Math.max(COLUMN_MIN, Math.round(vh * COLUMN)));
    if (paged && ph <= 2 * pw && fitHeight > 0) w = Math.min(room, Math.max(1, Math.floor((fitHeight * pw) / ph)));
    w = Math.max(1, Math.round((w * zoom) / 100));
    const h = Math.max(1, Math.round((w * ph) / pw));
    content = Math.max(content, w + (paged ? 2 * pad : 0));
    const top = paged && h < fitHeight ? pad + Math.floor((fitHeight - h) / 2) : y;
    rects.push({ x: Math.max(paged ? pad : 0, (width - w) / 2), y: top, w, h });
    y = top + h + GAP;
  }
  const last = rects.length ? rects[rects.length - 1].y : 0;
  const height = paged ? Math.max(vh, y - GAP + foot) : Math.max(y - GAP, last + vh);
  return { indices, rects, width: content, height };
}

/** ReadingArea.position: the page at the top edge, and how far down it the window is (0..1). */
function positionOf(lay: Layout, top: number): [number, number] {
  if (!lay.indices.length) return [0, 0];
  let k = 0;
  while (k + 1 < lay.rects.length && lay.rects[k + 1].y <= top) k++;
  const r = lay.rects[k];
  return [lay.indices[k], Math.min(1, Math.max(0, (top - r.y) / r.h))];
}

function placeAt(index: number, offset: number): Place {
  return (lay, el) => {
    const k = lay.indices.indexOf(index);
    if (k < 0) return;
    const r = lay.rects[k];
    el.scrollTop = Math.round(r.y + offset * r.h);
  };
}

function inside(points: [number, number][], x: number, y: number) {
  let hit = false;
  for (let i = 0, j = points.length - 1; i < points.length; j = i++) {
    const [xi, yi] = points[i];
    const [xj, yj] = points[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}

const two = (n: number) => String(n).padStart(2, '0');
const message = (error: unknown) => (error instanceof ApiError || error instanceof Error ? error.message : String(error));
const oneLine = (text: string) => text.split(/\s+/).join(' ').trim();

export function ReaderView() {
  const wb = useWorkbench();
  const request = wb.reading;
  const [data, setData] = useState<ReaderData | null>(null);
  const [mode, setMode] = useState<ReadingMode>('paged');
  const [zoom, setZoom] = useState(100);
  const [index, setIndex] = useState(0);
  const [jump, setJump] = useState(0);
  const [box, setBox] = useState({ w: 0, h: 0 });
  const [view, setView] = useState({ top: 0, page: 0 });
  const [original, setOriginal] = useState(false);
  const [held, setHeld] = useState(false);
  const [space, setSpace] = useState(false);
  const [details, setDetails] = useState<Record<number, ReaderPageDetail & { stamp: string }>>({});
  const [hover, setHover] = useState<{ pageId: number; id: number } | null>(null);
  const [menu, setMenu] = useState<{ kind: MenuKind; rect: DOMRect; owner: HTMLElement | null } | null>(null);
  const [editing, setEditingState] = useState<EditTarget | null>(null);
  /** The edit sheet open now (closeEdit): set at once, so a late answer can tell it is not its own. */
  const editingNow = useRef<EditTarget | null>(null);
  const setEditing = (target: EditTarget | null) => {
    editingNow.current = target;
    setEditingState(target);
  };
  /** Counts the bookmark and read-mark requests of this window: an answer overtaken by a later
   *  one (sent after it, answered before it) never puts back what that one replaced. */
  const markSent = useRef(0);
  const markShown = useRef(0);
  const readSent = useRef(0);
  const readShown = useRef(0);
  /** A chapter change on its way: another asked meanwhile (Ctrl+→ pressed twice) is let go of. */
  const switching = useRef(false);
  /** A chapter on its way (from the first step of its loading to the last): the chapter still shown
   *  is not turned or corrected meanwhile — it is being left, and a correction could no longer be saved. */
  const changing = useRef(false);
  /** The same, for the page: while another chapter is on its way the one shown takes no scrolling. */
  const [leavingChapter, setLeavingChapter] = useState(false);
  /** Bookmarks and read marks, one at a time in the order made (inTurn); how many are not done. */
  const marking = useRef<Promise<unknown>>(Promise.resolve());
  const marksOut = useRef(0);
  const [loading, setLoading] = useState(true);

  const rootRef = useRef<HTMLDivElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const linesButton = useRef<HTMLButtonElement>(null);
  const pending = useRef<Place | null>(null);
  const generation = useRef(0);
  const inflight = useRef(new Map<string, Promise<ReaderPageDetail | null>>());
  const pages = useMemo(() => data?.pages ?? [], [data]);
  // Images are cached by the browser: their address names the chapter, since page ids repeat.
  const chapterKey = data?.chapter?.id ?? 0;
  // The opening every request below is made for; images name it in ?r= (they cannot send headers).
  const reading = data?.reading ?? '';
  const readingRef = useRef('');
  /** Set when the reader is left: a chapter that arrives after that is closed, never shown. */
  const gone = useRef(false);
  const layout = useMemo(() => layoutOf(pages, mode, index, zoom, box.w, box.h), [pages, mode, index, zoom, box]);
  const live = useRef({ data, layout, mode, zoom, box, view, pages });
  live.current = { data, layout, mode, zoom, box, view, pages };
  // The store changes with every render: what outlives a render reads it through a ref.
  const wbRef = useRef(wb);
  wbRef.current = wb;
  const fail = useCallback((error: unknown) => wbRef.current.say(message(error), 'warn', 6000), []);

  // -- where reading stopped (ReaderDialog._save, 220ms after the position settles)

  const saved = useRef('');
  const saveTimer = useRef(0);
  /** The place last shown, kept as it settles: what leaving writes once the page itself is gone. */
  const shownAt = useRef<{ chapterId: number; pageId: number; offset: number; mode: ReadingMode } | null>(null);
  /** Counts the places sent: the service writes none over a later one that arrived first. */
  const sent = useRef(0);
  const placeNow = useCallback(() => {
    const { data: d, layout: lay, mode: m, box: b } = live.current;
    const el = scroller.current;
    if (!d?.chapter || !d.pages.length || !el || !b.w || pending.current) return null;
    const [i, offset] = positionOf(lay, el.scrollTop);
    return { chapterId: d.chapter.id, pageId: d.pages[i].id, offset, mode: m };
  }, []);
  /** The place being written now: what comes after it (leaving, another chapter) waits for it. */
  const writing = useRef<Promise<void>>(Promise.resolve());
  /** The place the service has taken (answered): the tab going away sends any other one. */
  const landed = useRef('');
  /** Places sent (or waiting to be) and not answered yet. */
  const unanswered = useRef(0);
  const saveNow = useCallback(() => {
    window.clearTimeout(saveTimer.current);
    // Read from the page while it is there; when it is being left (no page any more), the place it
    // last showed: leaving within the 220ms never loses where reading stopped.
    const body = scroller.current ? placeNow() : shownAt.current;
    const key = body ? JSON.stringify(body) : '';
    if (!body || key === saved.current) return writing.current;   // the one on its way is waited for
    saved.current = key;
    const reading = readingRef.current;
    unanswered.current += 1;
    const run = writing.current.then(async () => {
      try {
        await api('POST', '/api/reader/progress', { ...body, seq: ++sent.current }, { reading });
        landed.current = key;
      } catch (error) {
        if (saved.current === key) saved.current = '';
        wbRef.current.say(`进度未保存：${message(error)}`, 'warn', 6000);
      } finally {
        unanswered.current -= 1;
      }
    });
    writing.current = run;
    return run;
  }, [placeNow]);

  // The tab going away (reload, close) sends the place last shown, if the service has not taken it
  // yet, in a request that outlives the page: no unmount comes then to write it.
  useEffect(() => registerPending({
    flush: () => Promise.resolve(true),
    dirty: () => false,
    beacon: () => {
      const body = placeNow() ?? shownAt.current;
      const key = body ? JSON.stringify(body) : '';
      const reading = readingRef.current;
      // Nothing to send only when this place is the one taken and nothing is on its way: a place
      // still on its way (turned to, then back) would otherwise be what reading resumes at, or be
      // dropped with the page.
      if (!body || !reading || (key === landed.current && !unanswered.current)) return;
      window.clearTimeout(saveTimer.current);
      saved.current = key;
      void api('POST', '/api/reader/progress', { ...body, seq: ++sent.current }, { reading, keepalive: true })
        .catch(() => undefined);
    },
  }), [placeNow, saveNow]);

  const sync = useCallback(() => {
    const el = scroller.current;
    // Another chapter on its way: the place in this one was written when it was asked for, and is
    // not moved now (no place of the chapter being left is sent after it).
    if (!el || pending.current || changing.current) return;
    const [page] = positionOf(live.current.layout, el.scrollTop);
    setView((v) => (v.top === el.scrollTop && v.page === page ? v : { top: el.scrollTop, page }));
    shownAt.current = placeNow() ?? shownAt.current;
    window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => void saveNow(), SAVE_MS);
  }, [placeNow, saveNow]);

  // Positions wait for the window's size; then each layout lands where it was asked to.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el || !box.w) return;
    const run = pending.current;
    pending.current = null;
    run?.(layout, el);
    sync();
  }, [layout, jump, box.w, sync]);

  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const observer = new ResizeObserver(() => {
      const w = el.clientWidth;
      const h = el.clientHeight;
      const before = live.current.box;
      if (before.w === w && before.h === h) return;
      if (!pending.current && before.w) {
        const [i, offset] = positionOf(live.current.layout, el.scrollTop);
        pending.current = placeAt(i, offset);
      }
      setBox({ w, h });
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const focusArea = () => scroller.current?.focus({ preventScroll: true });

  /** ReadingArea.go_to (with the mode it is read in). */
  const goTo = useCallback((page: number, offset = 0, nextMode: ReadingMode = live.current.mode) => {
    // Every way of turning (keys, the page picker, a bookmark, the mode): not while the chapter is
    // being left for another — the place could no longer be kept.
    if (changing.current) return;
    const count = live.current.pages.length;
    if (!count) return;
    const i = Math.min(Math.max(0, page), count - 1);
    pending.current = placeAt(i, offset);
    setMode(nextMode);
    setIndex(i);
    setJump((n) => n + 1);
  }, []);

  // -- chapters (ReaderDialog._chapter_changed / change_chapter)

  const load = useCallback(
    async (call: () => Promise<ReaderData>, edge?: 'first' | 'last') => {
      const from = readingRef.current;
      changing.current = true;
      setLeavingChapter(true);
      try {
        await saveNow();
        // A bookmark or read mark made here is sent (and answered) for this chapter first.
        await marking.current;
      } catch (error) {
        changing.current = false;
        setLeavingChapter(false);
        throw error;
      }
      setLoading(true);
      generation.current += 1; // what was asked of the chapter being left is dropped on arrival
      inflight.current.clear();
      try {
        const d = await call();
        // Left before the chapter arrived: let go of the opening the service made for it, by name.
        if (gone.current) {
          if (d.reading) void api('POST', '/api/reader/close', undefined, { reading: d.reading }).catch(() => undefined);
          return;
        }
        const at = d.position;
        let page = at ? Math.max(0, d.pages.findIndex((p) => p.id === at.pageId)) : 0;
        let offset = at?.offset ?? 0;
        if (edge) {
          page = edge === 'first' ? 0 : Math.max(0, d.pages.length - 1);
          offset = 0;
        }
        saved.current = '';
        shownAt.current = null;
        readingRef.current = d.reading;
        setData(d);
        setDetails({});
        setHover(null);
        setOriginal(false);
        pending.current = d.pages.length ? placeAt(page, offset) : null;
        setMode(at?.mode ?? live.current.mode);
        setIndex(page);
        setJump((n) => n + 1);
        requestAnimationFrame(focusArea);
      } catch (error) {
        // Left meanwhile: nothing here to tell (an open overtaken by one in another window, say).
        if (gone.current) return;
        fail(error);
        // Refused for an opening no longer this window's own (another chapter was opened here since):
        // the chapter shown now stays.
        if (error instanceof ApiError && error.status === 404 && readingRef.current === from) wbRef.current.closeReader();
      } finally {
        changing.current = false;
        setLeavingChapter(false);
        setLoading(false);
      }
    },
    [fail, saveNow],
  );

  useEffect(() => {
    if (!request) return;
    // When it was asked: an open held up on its way never replaces one asked later (another window).
    const asked = Date.now();
    // After the place the reader left just before is written (at most a few seconds' wait).
    const before = Promise.race([lastLeaving, new Promise((resolve) => window.setTimeout(resolve, LEAVING_WAIT))]);
    void load(() => before.then(() =>
      api<ReaderData>('POST', '/api/reader/open', { bookId: request.bookId, chapterId: request.chapterId, sent: asked })));
    wb.say(HINT, 'info', 6000);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request?.stamp]);

  // Leaving: write where reading stopped, then let go of the chapter. Only this opening: a close
  // that arrives late never closes the chapter opened again since (here or in another window).
  useEffect(() => {
    gone.current = false; // mounted (again, under React's development double mount)
    return () => {
      gone.current = true;
      const opening = readingRef.current;
      // No opening learned yet: nothing to close here (the chapter, when it arrives, is let go of
      // by name in load); a close naming none would be refused anyway.
      if (!opening) return;
      const written = saveNow();
      // The reader opened next in this window (the title bar's 首页 or 作品书架, then 继续阅读 at
      // once) waits for this place: an opening made first would leave it refused on its way.
      lastLeaving = written.catch(() => undefined);
      void written.finally(() => void api('POST', '/api/reader/close', undefined, { reading: opening }).catch(() => undefined));
    };
  },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const openChapter = async (chapterId: number, edge?: 'first' | 'last') => {
    if (switching.current) return;
    switching.current = true;
    try {
      await load(() => api<ReaderData>('POST', '/api/reader/go', { chapterId }, { reading: readingRef.current }), edge);
    } finally {
      switching.current = false;
    }
  };

  const chapterAt = data?.chapter ? data.chapters.findIndex((c) => c.id === data.chapter!.id) : -1;
  const changeChapter = (delta: number) => {
    const target = chapterAt + delta;
    if (!data || target < 0 || target >= data.chapters.length) {
      wb.say(delta < 0 ? '已经是第一章。' : '已经是最后一章。');
      return;
    }
    void openChapter(data.chapters[target].id, delta > 0 ? 'first' : 'last');
  };

  const step = (delta: number) => {
    if (changing.current) return;
    const page = live.current.view.page + delta;
    if (page >= 0 && page < pages.length) goTo(page);
    else changeChapter(delta);
    focusArea();
  };

  // -- zoom (ReadingArea.set_zoom: the point under the anchor stays put)

  const zoomTo = (next: number, anchor?: { x: number; y: number }) => {
    const el = scroller.current;
    const lay = live.current.layout;
    if (!el || !lay.indices.length || next === live.current.zoom) return;
    const ax = anchor?.x ?? el.clientWidth / 2;
    const ay = anchor?.y ?? el.clientHeight / 2;
    const y = ay + el.scrollTop;
    let k = 0;
    while (k + 1 < lay.rects.length && lay.rects[k + 1].y <= y) k++;
    const r = lay.rects[k];
    const page = lay.indices[k];
    const xr = (ax + el.scrollLeft - r.x) / r.w;
    const yr = (y - r.y) / r.h;
    pending.current = (after, target) => {
      const b = after.rects[after.indices.indexOf(page)];
      if (!b) return;
      target.scrollLeft = Math.round(b.x + xr * b.w - ax);
      target.scrollTop = Math.round(b.y + yr * b.h - ay);
    };
    setZoom(next);
  };
  const zoomStep = (delta: number, anchor?: { x: number; y: number }) => {
    const at = ZOOMS.indexOf(live.current.zoom);
    zoomTo(ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, at + delta))], anchor);
  };

  // -- the wheel: scroll, turn the page at either end, Ctrl to zoom

  const turn = useRef({ push: 0, at: -Infinity });
  const wheelRef = useRef<(event: WheelEvent) => void>(() => undefined);
  wheelRef.current = (event: WheelEvent) => {
    const el = scroller.current;
    if (changing.current) {
      event.preventDefault();
      return;
    }
    if (!el || !live.current.layout.indices.length || !event.deltaY || menu || editing) return;
    const rect = el.getBoundingClientRect();
    if (event.ctrlKey) {
      event.preventDefault();
      turn.current.push = 0;
      zoomStep(event.deltaY < 0 ? 1 : -1, { x: event.clientX - rect.left, y: event.clientY - rect.top });
      return;
    }
    const max = el.scrollHeight - el.clientHeight;
    const atEdge = event.deltaY < 0 ? el.scrollTop <= 0 : el.scrollTop >= max - 1;
    if (event.shiftKey || event.altKey || !atEdge) {
      turn.current.push = 0;
      return;
    }
    event.preventDefault();
    const now = performance.now();
    const t = turn.current;
    if (now - t.at < TURN_PAUSE_MS) return;
    const delta = -event.deltaY * (event.deltaMode === 1 ? 40 : event.deltaMode === 2 ? 800 : 1.2);
    if (t.push * delta < 0) t.push = 0;
    t.push += delta;
    if (Math.abs(t.push) >= (max > 0 ? TURN_PAST_END : TURN_NOTCH)) {
      t.push = 0;
      t.at = now;
      step(delta < 0 ? 1 : -1);
    }
  };
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const onWheel = (event: WheelEvent) => wheelRef.current(event);
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  // -- the lines of a page: what a click can land on, and 本页对白

  // Page ids repeat from chapter to chapter: an answer is kept only for the chapter it was asked in,
  // and a page already being asked for is not asked again.
  const fetchDetail = useCallback(async (page: ReaderPage) => {
    const asked = generation.current;
    const key = `${page.id}:${page.stamp}`;
    const pending = inflight.current.get(key);
    if (pending) return pending;
    const request = api<ReaderPageDetail>('GET', `/api/reader/pages/${page.id}`, undefined, { reading: readingRef.current })
      .then((detail) => {
        if (asked !== generation.current) return null;
        setDetails((all) => ({ ...all, [page.id]: { ...detail, stamp: page.stamp } }));
        return detail;
      })
      .catch((error) => {
        if (asked === generation.current) fail(error);
        return null;
      })
      .finally(() => {
        if (inflight.current.get(key) === request) inflight.current.delete(key);
      });
    inflight.current.set(key, request);
    return request;
  }, [fail]);

  const top = view.top;
  const visible = useMemo(() => {
    const out: number[] = [];
    layout.rects.forEach((r, k) => {
      if (r.y + r.h >= top - box.h && r.y <= top + 2 * box.h) out.push(k);
    });
    return out;
  }, [layout, top, box.h]);

  useEffect(() => {
    for (const k of visible) {
      const page = pages[layout.indices[k]];
      if (page && details[page.id]?.stamp !== page.stamp) void fetchDetail(page);
    }
  }, [visible, pages, layout, details, fetchDetail]);

  // The neighbours of the page turned to are fetched ahead, so turning shows them at once.
  useEffect(() => {
    if (mode !== 'paged') return;
    for (const i of [index + 1, index - 1]) {
      const page = pages[i];
      if (page) new Image().src = assetUrl(`/api/reader/pages/${page.id}/image`, { c: chapterKey, k: page.stamp, r: reading });
    }
  }, [mode, index, pages, chapterKey, reading]);

  const hitAt = (clientX: number, clientY: number) => {
    const el = scroller.current;
    if (!el) return null;
    const bounds = el.getBoundingClientRect();
    const x = clientX - bounds.left + el.scrollLeft;
    const y = clientY - bounds.top + el.scrollTop;
    const lay = live.current.layout;
    const k = lay.rects.findIndex((r) => x >= r.x && x < r.x + r.w && y >= r.y && y < r.y + r.h);
    if (k < 0) return null;
    const r = lay.rects[k];
    const page = pages[lay.indices[k]];
    const detail = details[page.id];
    if (!detail) return null;
    const px = ((x - r.x) * page.width) / r.w;
    const py = ((y - r.y) * page.height) / r.h;
    for (let n = detail.regions.length - 1; n >= 0; n--) {
      if (inside(detail.regions[n].points, px, py)) return { pageId: page.id, id: detail.regions[n].id };
    }
    return null;
  };

  // -- press and hold for the original; a click on a bubble corrects its line

  const press = useRef<{ x: number; y: number } | null>(null);
  const holdTimer = useRef(0);
  const heldRef = useRef(false);
  const cancelHold = () => {
    window.clearTimeout(holdTimer.current);
    press.current = null;
    heldRef.current = false;
    setHeld(false);
  };

  /** Counts the lines asked to be corrected: only the last one asked opens, once its page's place
   *  is written — never one asked before it, over it or over its words. */
  const editAsked = useRef(0);
  const edit = async (target: { pageId: number; id: number }) => {
    if (changing.current || editingNow.current) return;
    const asked = ++editAsked.current;
    const reading = readingRef.current;
    await saveNow();
    const page = pages.findIndex((p) => p.id === target.pageId);
    const detail = details[target.pageId] ?? (await fetchDetail(pages[page]));
    // Another chapter on its way, or here, since it was asked: the line belongs to one being left.
    if (changing.current || readingRef.current !== reading || gone.current) return;
    // Another line asked for since (its sheet opens instead), or a sheet already open (with what is
    // typed in it): this one is let go.
    if (asked !== editAsked.current || editingNow.current) return;
    const line = detail?.lines.find((l) => l.id === target.id);
    setHover(null);
    setEditing({ pageId: target.pageId, bubbleId: target.id, page: page + 1, line: line?.number ?? 0, reading: readingRef.current });
  };

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    const el = event.currentTarget;
    const bounds = el.getBoundingClientRect();
    if (event.button !== 0 || event.clientX - bounds.left >= el.clientWidth || event.clientY - bounds.top >= el.clientHeight) return;
    el.focus({ preventScroll: true });
    if (!live.current.layout.indices.length) return;
    el.setPointerCapture(event.pointerId);
    press.current = { x: event.clientX, y: event.clientY };
    window.clearTimeout(holdTimer.current);
    holdTimer.current = window.setTimeout(() => {
      heldRef.current = true;
      setHeld(true);
      setHover(null);
    }, HOLD_MS);
  };

  const onPointerUp = (event: React.PointerEvent<HTMLDivElement>) => {
    const start = press.current;
    if (!start || event.button !== 0) return;
    const click = !heldRef.current && Math.abs(event.clientX - start.x) + Math.abs(event.clientY - start.y) < 8;
    cancelHold();
    if (!click) return;
    const target = hitAt(event.clientX, event.clientY);
    if (target) void edit(target);
  };

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (press.current || event.buttons) return;
    const target = hitAt(event.clientX, event.clientY);
    setHover((h) => (h?.id === target?.id && h?.pageId === target?.pageId ? h : target));
  };

  // -- the keyboard (ReadingArea.keyPressEvent), the reading area's own

  const keys = useRef<(event: KeyboardEvent) => void>(() => undefined);
  keys.current = (event: KeyboardEvent) => {
    // Leaving the reader, waiting for its marks to be written (the window inert): no page is turned,
    // no chapter changed and no menu opened meanwhile.
    if (event.defaultPrevented || event.isComposing || editing || menu || wb.leaving) return;
    const target = event.target as HTMLElement | null;
    const root = rootRef.current;
    if (!root || isTyping(target)) return;
    const inReader = target === document.body || (target !== null && root.contains(target));
    if (!inReader) return;
    const combo = comboOf(event);
    if (combo === 'Escape') {
      event.preventDefault();
      void leave();
      return;
    }
    const inArea = target === scroller.current || target === document.body || target === root;
    if (!inArea) return;
    const el = scroller.current;
    const has = live.current.layout.indices.length > 0;
    switch (combo) {
      case 'ArrowLeft':
      case 'PageUp':
        step(-1);
        break;
      case 'ArrowRight':
      case 'PageDown':
        step(1);
        break;
      case 'Ctrl+ArrowLeft':
        changeChapter(-1);
        break;
      case 'Ctrl+ArrowRight':
        changeChapter(1);
        break;
      case 'Shift+ArrowLeft':
      case 'Shift+ArrowRight':
        if (el) el.scrollLeft += combo === 'Shift+ArrowRight' ? 80 : -80;
        break;
      case 'Ctrl+0':
        zoomTo(100);
        break;
      case 'Ctrl+=':
      case 'Ctrl++':
      case 'Ctrl+Shift++':
        zoomStep(1);
        break;
      case 'Ctrl+-':
        zoomStep(-1);
        break;
      case 'Space':
        if (has) setSpace(true);
        break;
      case 'Enter':
        openLines();
        break;
      default:
        return;
    }
    event.preventDefault();
  };
  useEffect(() => {
    const down = (event: KeyboardEvent) => keys.current(event);
    const up = (event: KeyboardEvent) => {
      if (event.key === ' ') setSpace(false);
    };
    const blur = () => {
      setSpace(false);
      cancelHold();
    };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', blur);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
      window.removeEventListener('blur', blur);
    };
  }, []);

  // -- the controls

  // The way out asked last (返回书架, 在编辑器中打开本章): one asked before it, still waiting for this
  // chapter's place to be written, goes nowhere once it is answered — and nothing does once the
  // reader was left another way (the title bar, then another chapter opened, say).
  const outAsked = useRef(0);
  const leave = async () => {
    const asked = ++outAsked.current;
    await saveNow();
    if (gone.current || asked !== outAsked.current) return;
    wb.closeReader();
  };

  const openMenu = (kind: MenuKind, element: HTMLElement | null) => {
    if (!element) return;
    setMenu((m) => (m?.kind === kind ? null : { kind, rect: element.getBoundingClientRect(), owner: element }));
  };

  const openLines = () => {
    if (changing.current) return;
    const page = pages[live.current.view.page];
    if (!page) return;
    const reading = readingRef.current;
    const show = async () => {
      const detail = details[page.id]?.stamp === page.stamp ? details[page.id] : await fetchDetail(page);
      if (!detail || changing.current || readingRef.current !== reading) return;
      if (!detail.lines.length) {
        wb.say('本页没有对白，请先在编辑器中找对白。');
        return;
      }
      openMenu('lines', linesButton.current);
    };
    void show();
  };

  // Marks and bookmarks go out one at a time, in the order they were made: a request held up on
  // its way never lands after a later one (the last one made is the one the chapter keeps). Leaving
  // the reader, or this chapter for another, waits for them: none is sent for a chapter left.
  // 放弃修改并离开 gives up the marks not sent yet: one still waiting its turn then goes nowhere.
  const marksGiven = useRef(0);
  const inTurn = <T,>(work: () => Promise<T>): Promise<T> => {
    marksOut.current += 1;
    const given = marksGiven.current;
    const mine = () => (given === marksGiven.current ? work() : Promise.reject(new GivenUp()));
    const run = marking.current.then(mine, mine).finally(() => {
      marksOut.current -= 1;
    });
    marking.current = run.catch(() => undefined);
    return run;
  };
  useEffect(() => registerPending({
    flush: () => marking.current.then(() => true),
    dirty: () => marksOut.current > 0,
    discard: () => {
      marksGiven.current += 1;
    },
    describe: () => '书签或已读标记还在保存。',
  }), []);

  const setRead = async (isRead: boolean) => {
    if (!data?.chapter || changing.current) return;
    const id = data.chapter.id;
    const mine = ++readSent.current;
    try {
      await inTurn(() => api('PUT', `/api/shelf/chapters/${id}/read`, { isRead }));
      // Overtaken by a later mark already shown (read, then unread again): that one stands.
      if (mine < readShown.current) return;
      readShown.current = mine;
      // Written to the chapter it was marked in: one opened since keeps its own state.
      setData((d) => d && {
        ...d,
        chapter: d.chapter && (d.chapter.id === id ? { ...d.chapter, isRead } : d.chapter),
        chapters: d.chapters.map((c) => (c.id === id ? { ...c, isRead } : c)),
      });
    } catch (error) {
      if (!(error instanceof GivenUp)) fail(error);
    }
  };

  const addBookmark = async () => {
    const el = scroller.current;
    // Another chapter on its way: a mark made now could only be sent after this chapter is left.
    if (!el || !pages.length || changing.current) return;
    const [i, offset] = positionOf(layout, el.scrollTop);
    // Where the cursor was: given back to the page afterwards only if it is still there (a sheet
    // opened meanwhile keeps it).
    const trigger = document.activeElement;
    const pageId = pages[i].id;
    try {
      const reading = readingRef.current;
      const mine = ++markSent.current;
      const result = await inTurn(() => api<{ message: string; bookmarks: ReaderBookmark[] }>('POST', '/api/reader/bookmarks', {
        pageId,
        offset,
      }, { reading }));
      // The chapter's own list: a reply that arrives after another chapter was opened is that one's no more.
      if (readingRef.current !== reading) {
        wb.say('书签已加在刚才那一章。');
        return;
      }
      // The list as a later request left it is newer than this one's: kept.
      if (mine > markShown.current) {
        markShown.current = mine;
        setData((d) => d && { ...d, bookmarks: result.bookmarks });
      }
      wb.say(result.message);
    } catch (error) {
      if (!(error instanceof GivenUp)) fail(error);
    }
    const now = document.activeElement;
    if (!editingNow.current && (now === trigger || now === document.body || now === null)) focusArea();
  };

  const removeBookmark = async (mark: ReaderBookmark) => {
    if (changing.current) return;
    try {
      const reading = readingRef.current;
      const mine = ++markSent.current;
      const result = await inTurn(() => api<{ bookmarks: ReaderBookmark[] }>('DELETE', `/api/reader/bookmarks/${mark.id}`, undefined, { reading }));
      if (readingRef.current !== reading) return;
      if (mine > markShown.current) {
        markShown.current = mine;
        setData((d) => d && { ...d, bookmarks: result.bookmarks });
      }
      wb.say(`已移出书签：${mark.label}`);
    } catch (error) {
      if (!(error instanceof GivenUp)) fail(error);
    }
  };

  /** ReaderDialog._go_bookmark: a place part-way down a page is read as a strip. */
  const goBookmark = (mark: ReaderBookmark) => {
    if (mark.page === null) return;
    goTo(mark.page - 1, mark.offset, mark.offset > 0 && mode === 'paged' ? 'continuous' : mode);
    focusArea();
  };

  const relink = async () => {
    const chapter = data?.chapter;
    if (!chapter) return;
    const path = await shell.pickProject();
    if (!path) return;
    try {
      await api('POST', `/api/shelf/chapters/${chapter.id}/relink`, { path });
      wb.say('已重新定位本章工程。');
      await openChapter(chapter.id);
    } catch (error) {
      fail(error);
    }
  };

  const openInEditor = async () => {
    const chapter = data?.chapter;
    if (!chapter) return;
    const asked = ++outAsked.current;
    await saveNow();
    if (gone.current || asked !== outAsked.current) return;
    await wb.openProject(chapter.path);
  };

  /** A line's edit sheet closes only itself: a late answer from one closed before (放弃, say) never
   *  closes the sheet opened since for another line, with its unsaved words. */
  const closeEdit = (target: EditTarget) => {
    if (editingNow.current !== target) return false;
    editingNow.current = null;
    setEditing(null);
    requestAnimationFrame(focusArea);
    return true;
  };

  const onSaved = (result: { stamp: string; current: boolean; message: string }, target: EditTarget) => {
    const pageId = target.pageId;
    const own = closeEdit(target);
    setData((d) => d && { ...d, pages: d.pages.map((p) => (p.id === pageId ? { ...p, stamp: result.stamp } : p)) });
    setDetails((all) => {
      const next = { ...all };
      delete next[pageId];
      return next;
    });
    if (result.current) void wb.refreshSession();
    if (own) wb.say(result.message);
  };

  // -- what the bars say (ReaderDialog._position_changed)

  const current = Math.min(view.page, Math.max(0, pages.length - 1));
  const hasPages = pages.length > 0;
  const chapters = data?.chapters ?? [];
  const prevChapter = current === 0 && chapterAt > 0;
  const nextChapter = current + 1 >= pages.length && chapterAt >= 0 && chapterAt + 1 < chapters.length;
  const canBack = (hasPages && current > 0) || prevChapter;
  const canNext = (hasPages && current + 1 < pages.length) || nextChapter;
  const showOriginal = original || held || space;
  const marks = data?.bookmarks ?? [];

  const menuEntries = (kind: MenuKind): MenuEntry[] => {
    if (!data) return [];
    if (kind === 'chapters') {
      return [
        { heading: `《${data.book.title}》 · 共 ${data.chapters.length} 章` },
        ...data.chapters.map((c, n) => ({
          label: `${two(n + 1)}　${c.title}`,
          checked: c.id === data.chapter?.id,
          hint: !c.exists ? '待定位' : c.isRead ? '已读' : undefined,
          onSelect: () => void openChapter(c.id),
        })),
      ];
    }
    if (kind === 'bookmarks') {
      const reachable = marks.filter((m) => m.page !== null);
      if (!marks.length) return [{ label: '本章还没有书签', onSelect: () => undefined, disabled: true }];
      return [
        { heading: '本章书签' },
        ...reachable.map((m) => ({ label: m.label, onSelect: () => goBookmark(m) })),
        'sep',
        { heading: '移出书签' },
        ...marks.map((m) => ({ label: m.label, danger: true, onSelect: () => void removeBookmark(m) })),
      ];
    }
    if (kind === 'pages') {
      return pages.map((p, n) => ({
        label: `第 ${n + 1} 页`,
        hint: p.name,
        checked: n === current,
        onSelect: () => {
          goTo(n);
          focusArea();
        },
      }));
    }
    if (kind === 'zoom') {
      return ZOOMS.map((z) => ({
        label: z === 100 ? '适合窗口' : `${z}%`,
        hint: z === 100 ? 'Ctrl+0' : undefined,
        checked: z === zoom,
        onSelect: () => {
          zoomTo(z);
          focusArea();
        },
      }));
    }
    const page = pages[current];
    const detail = page ? details[page.id] : undefined;
    return [
      { heading: `第 ${current + 1} 页 · 按阅读顺序` },
      ...(detail?.lines ?? []).map((l) => {
        const text = oneLine((showOriginal ? l.source : l.translation) || l.source || l.translation || '空白对白');
        return {
          label: `${l.number}　${text.length > 36 ? `${text.slice(0, 36)}…` : text}`,
          onSelect: () => void edit({ pageId: page.id, id: l.id }),
        };
      }),
    ];
  };

  const emptyLines = (data?.message || (loading ? '' : '这一章还没有页面。')).split('\n');
  const missing = Boolean(data?.chapter) && !hasPages && emptyLines[0].startsWith('无法打开本章');

  return (
    <div className="reader" ref={rootRef} data-mode={mode}>
      <header className="rd-bar">
        <button type="button" className="rd-back" onClick={() => void leave()} title="返回书架　Esc">
          <Icon name="arrowLeft" size={14} />
          <span>书架</span>
        </button>
        <span className="rd-rule" />
        <div className="rd-where">
          <span className="rd-book serif" title={data?.book.title}>{data ? `《${data.book.title}》` : '　'}</span>
          <button
            type="button"
            className="rd-chapter"
            aria-haspopup="menu"
            aria-expanded={menu?.kind === 'chapters'}
            aria-label="章节目录"
            disabled={!chapters.length}
            title="章节目录。自动记住阅读位置；在阅读区按 Ctrl + 左右方向键切换章节。"
            onClick={(event) => openMenu('chapters', event.currentTarget)}
          >
            <span className="rd-chapter-title">{data?.chapter?.title ?? '尚未添加章节'}</span>
            {chapterAt >= 0 && <span className="num rd-chapter-no">{two(chapterAt + 1)}/{two(chapters.length)}</span>}
            <Icon name="chevronDown" size={12} />
          </button>
        </div>
        <div className="rd-tools">
          <LeafTabs<ReadingMode>
            label="阅读方式"
            value={mode}
            options={[
              { value: 'paged', label: <><Icon name="pageSingle" size={13} />单页翻阅</>, title: '单页翻阅：适合普通漫画' },
              { value: 'continuous', label: <><Icon name="pageScroll" size={13} />连续滚动</>, title: '连续滚动：适合长条漫画' },
            ]}
            onChange={(next) => {
              const el = scroller.current;
              if (!el || !hasPages) {
                setMode(next);
                return;
              }
              const [page, offset] = positionOf(layout, el.scrollTop);
              goTo(page, offset, next);
              focusArea();
            }}
          />
          <span className="rd-rule" />
          <label className="rd-switch" title="打开后一直看原图。只想临时对照，可在阅读区按住空格。">
            <InkSwitch checked={original} label="看原图" disabled={!hasPages} onChange={(on) => { setOriginal(on); focusArea(); }} />
            <span>看原图</span>
          </label>
          <label className="rd-switch">
            <InkSwitch checked={Boolean(data?.chapter?.isRead)} label="本章已读" disabled={!data?.chapter} onChange={(on) => void setRead(on)} />
            <span>本章已读</span>
          </label>
          <span className="rd-rule" />
          <button type="button" className="rd-icon" aria-label="加书签" title="加书签：收藏当前位置" disabled={!hasPages} onClick={() => void addBookmark()}>
            <Icon name="bookmarkPlus" size={15} />
          </button>
          <button
            type="button"
            className="rd-marks"
            aria-haspopup="menu"
            aria-expanded={menu?.kind === 'bookmarks'}
            aria-label="本章书签"
            disabled={!data?.chapter}
            onClick={(event) => openMenu('bookmarks', event.currentTarget)}
          >
            <Icon name="bookmark" size={14} />
            <span>书签</span>
            <span className="num">{two(marks.length)}</span>
          </button>
          <span className="rd-rule" />
          <button
            type="button"
            className="rd-icon"
            aria-label="在编辑器中打开本章"
            title="在编辑器中打开本章"
            disabled={!data?.chapter || missing}
            onClick={() => void openInEditor()}
          >
            <Icon name="pen" size={14} />
          </button>
        </div>
      </header>

      <div className="rd-stage screentone">
        <div
          ref={scroller}
          className={`rd-scroll ${hover && !showOriginal ? 'over-line' : ''}`}
          data-switching={leavingChapter || undefined}
          tabIndex={0}
          role="document"
          aria-label={hasPages ? `漫画阅读区，第 ${current + 1} 页，共 ${pages.length} 页` : emptyLines[0]}
          aria-description={CONTROLS}
          title={hasPages ? `点气泡改对白。${CONTROLS}` : undefined}
          onScroll={sync}
          onPointerDown={onPointerDown}
          onPointerUp={onPointerUp}
          onPointerCancel={cancelHold}
          onPointerMove={onPointerMove}
          onPointerLeave={() => setHover(null)}
          onContextMenu={(event) => event.preventDefault()}
        >
          <div className="rd-sheet" style={{ width: layout.width, height: hasPages ? layout.height : 0 }}>
            {visible.map((k) => {
              const i = layout.indices[k];
              const page = pages[i];
              const r = layout.rects[k];
              const lit = hover?.pageId === page.id && !showOriginal ? details[page.id]?.regions.find((g) => g.id === hover.id) : undefined;
              return (
                <div key={page.id} className="rd-page" style={{ left: r.x, top: r.y, width: r.w, height: r.h }} data-page={i + 1} data-page-id={page.id}>
                  <img
                    className="rd-source"
                    src={assetUrl(`/api/reader/pages/${page.id}/image`, { layer: 'source', c: chapterKey, k: page.stamp, r: reading })}
                    alt={showOriginal ? `第 ${i + 1} 页原图` : ''}
                    draggable={false}
                  />
                  <img
                    className="rd-lettered"
                    src={assetUrl(`/api/reader/pages/${page.id}/image`, { c: chapterKey, k: page.stamp, r: reading })}
                    alt={showOriginal ? '' : `第 ${i + 1} 页`}
                    draggable={false}
                    data-hidden={showOriginal || undefined}
                  />
                  {lit && (
                    <svg className="rd-lines" viewBox={`0 0 ${page.width} ${page.height}`} preserveAspectRatio="none" aria-hidden="true">
                      <polygon points={lit.points.map((p) => p.join(',')).join(' ')} />
                    </svg>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {!hasPages && !loading && (
          <div className="rd-empty" role="status">
            <Icon name="bookOpen" size={22} />
            <p className="rd-empty-title">{emptyLines[0]}</p>
            {emptyLines.slice(1).map((line) => (
              <p key={line} className="rd-empty-detail">{line}</p>
            ))}
            <div className="rd-empty-actions">
              {missing && (
                <button type="button" className="btn btn-sm" onClick={() => void relink()}>
                  <Icon name="folderOpen" size={13} />
                  重新定位工程…
                </button>
              )}
              <button type="button" className="btn btn-sm btn-quiet" onClick={() => void leave()}>
                返回书架
              </button>
            </div>
          </div>
        )}

        {showOriginal && hasPages && <span className="rd-badge" aria-live="polite">原图</span>}

        <div className="capsule-bar rd-capsule" role="toolbar" aria-label="阅读" onPointerDown={(event) => event.stopPropagation()}>
          <div className="cap-pages" role="group" aria-label="翻页">
            <button
              type="button"
              className={`cap-tool ${prevChapter ? 'rd-turn' : ''}`}
              aria-label={prevChapter ? '上一章' : '上一页'}
              title={prevChapter ? '前往上一章末页　Ctrl+←' : '上一页　← 或 Page Up'}
              disabled={!canBack}
              onClick={() => step(-1)}
            >
              <Icon name="chevronLeft" size={15} />
              {prevChapter && <span>上一章</span>}
            </button>
            <button
              type="button"
              className="cap-odometer cap-jump num"
              aria-label={hasPages ? `跳到页：第 ${current + 1} 页，共 ${pages.length} 页` : '跳到页'}
              aria-haspopup="menu"
              disabled={!hasPages}
              onClick={(event) => openMenu('pages', event.currentTarget)}
            >
              <b>{hasPages ? two(current + 1) : '––'}</b>
              <span>/</span>
              {two(pages.length)}
            </button>
            <button
              type="button"
              className={`cap-tool ${nextChapter ? 'rd-turn' : ''}`}
              aria-label={nextChapter ? '下一章' : '下一页'}
              title={nextChapter ? '前往下一章首页　Ctrl+→' : '下一页　→ 或 Page Down'}
              disabled={!canNext}
              onClick={() => step(1)}
            >
              {nextChapter && <span>下一章</span>}
              <Icon name="chevronRight" size={15} />
            </button>
          </div>
          <span className="cap-rule" />
          <div className="cap-zoom" role="group" aria-label="缩放">
            <button type="button" className="cap-tool" aria-label="缩小（Ctrl+-）" title="缩小　Ctrl+-" disabled={!hasPages || zoom === ZOOMS[0]} onClick={() => { zoomStep(-1); focusArea(); }}>
              <Icon name="zoomOut" size={15} />
            </button>
            <button
              type="button"
              className="cap-percent num"
              aria-label="阅读缩放"
              aria-haspopup="menu"
              title="在阅读区按 Ctrl 加滚轮缩放，Ctrl+0 恢复适合窗口。"
              disabled={!hasPages}
              onClick={(event) => openMenu('zoom', event.currentTarget)}
            >
              {zoom === 100 ? '适合' : `${zoom}%`}
            </button>
            <button type="button" className="cap-tool" aria-label="放大（Ctrl+=）" title="放大　Ctrl+=" disabled={!hasPages || zoom === ZOOMS[ZOOMS.length - 1]} onClick={() => { zoomStep(1); focusArea(); }}>
              <Icon name="zoomIn" size={15} />
            </button>
          </div>
          <span className="cap-rule" />
          <button
            ref={linesButton}
            type="button"
            className="cap-lines"
            aria-haspopup="menu"
            title="在阅读区按回车，选择要查看或修改的对白。"
            disabled={!hasPages}
            onClick={openLines}
          >
            本页对白
            <span className="kbd">Enter</span>
          </button>
        </div>
      </div>

      {menu && (
        <Menu
          x={menu.rect.left}
          y={menu.rect.bottom}
          anchor={menu.rect}
          owner={menu.owner}
          label={{ chapters: '章节目录', bookmarks: '本章书签', pages: '跳到页', zoom: '阅读缩放', lines: '按阅读顺序选择对白' }[menu.kind]}
          entries={menuEntries(menu.kind)}
          onClose={() => {
            setMenu(null);
            requestAnimationFrame(() => {
              if (!document.activeElement || document.activeElement === document.body) focusArea();
            });
          }}
        />
      )}

      {editing && (
        <ReaderEdit
          key={`${editing.reading}:${editing.pageId}:${editing.bubbleId}`}
          target={editing}
          onClose={() => void closeEdit(editing)}
          onSaved={(result) => onSaved(result, editing)}
        />
      )}
    </div>
  );
}
