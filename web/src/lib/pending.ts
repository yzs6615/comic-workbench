// Every change that is typed but not yet saved registers here: the right panel's fields (a typing
// delay, a refused save), a size step, the requests already on their way, and the sheets with a
// draft of their own (整章校对, 阅读器里的修改, 识别结果 …). Every way of leaving the work — leaving
// the chapter, opening another one, closing the window, the tab going away — first settles all of
// them here and, if one cannot be saved, asks (store.settleEdits). Nothing is lost or written
// somewhere else, whichever way the user leaves.
import { useEffect, useRef } from 'react';

type Flusher = {
  /** Save now; resolves false when the save was refused (the change is kept in its field). */
  flush: () => Promise<boolean>;
  /** Asked for by the user (重试保存): send a refused change once more. Never called by itself. */
  retry?: () => Promise<boolean>;
  /** Whether there is anything typed and not yet saved. */
  dirty: () => boolean;
  /** Give the unsaved change up (the user chose to leave without it). */
  discard?: () => void;
  /** The page is going away: send what is left in a request that outlives it. */
  beacon?: () => void;
  /** What is unsaved, in a sentence for the question on leaving. */
  describe?: () => string;
  /** 继续修改: bring the unsaved change back in front, with the cursor in it. */
  focus?: () => void;
};

const flushers = new Set<Flusher>();

export function registerPending(flusher: Flusher): () => void {
  flushers.add(flusher);
  return () => void flushers.delete(flusher);
}

/** Save everything typed and wait for every save on its way; false if any was refused. */
export async function flushAll(): Promise<boolean> {
  const results = await Promise.all([...flushers].map((f) => f.flush().catch(() => false)));
  return results.every(Boolean);
}

/** Leaving the chapter: like flushAll, but a save that has not answered within ``wait`` ms is
 *  reported as 'slow' instead of holding the user on this page with no word. A late answer can no
 *  longer land in another chapter: the service refuses requests from an earlier opening. */
export async function settle({ wait = 5000, retry = false } = {}): Promise<'ok' | 'refused' | 'slow'> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const slow = new Promise<'slow'>((resolve) => { timer = setTimeout(() => resolve('slow'), wait); });
  const done = (retry ? retryAll() : flushAll()).then((ok) => (ok ? 'ok' as const : 'refused' as const));
  try {
    return await Promise.race([done, slow]);
  } finally {
    clearTimeout(timer);
  }
}

/** 重试保存: each refused change is sent once more, and everything on its way is waited for. */
export async function retryAll(): Promise<boolean> {
  const results = await Promise.all([...flushers].map((f) => (f.retry ?? f.flush)().catch(() => false)));
  return results.every(Boolean);
}

export function hasUnsaved(): boolean {
  return [...flushers].some((f) => f.dirty());
}

/** The unsaved changes, said for the question on leaving (most recent holder first). */
export function describeUnsaved(): string[] {
  return [...flushers].reverse().filter((f) => f.dirty()).map((f) => f.describe?.() ?? '').filter(Boolean);
}

/** 继续修改: the most recently opened holder of an unsaved change takes the cursor. */
export function focusUnsaved(): boolean {
  const holder = [...flushers].reverse().find((f) => f.dirty() && f.focus);
  holder?.focus?.();
  return Boolean(holder);
}

/** A sheet's own draft (saved with its own button): leaving the work asks about it like any other.
 *  ``save`` is 重试保存 (true once saved), ``discard`` gives the draft up, ``focus`` shows it. */
export function useUnsaved(dirty: boolean, holder: {
  save?: () => Promise<boolean>;
  discard?: () => void;
  focus?: () => void;
  describe: string;
}) {
  const live = useRef({ dirty, holder, given: false });
  if (!dirty) live.current.given = false;
  live.current.dirty = dirty;
  live.current.holder = holder;
  useEffect(() => registerPending({
    flush: () => Promise.resolve(!live.current.dirty || live.current.given),
    retry: async () => {
      const { holder: h } = live.current;
      if (!live.current.dirty || live.current.given) return true;
      return h.save ? h.save().catch(() => false) : false;
    },
    dirty: () => live.current.dirty && !live.current.given,
    discard: () => {
      live.current.given = true;
      live.current.holder.discard?.();
    },
    describe: () => live.current.holder.describe,
    focus: () => live.current.holder.focus?.(),
  }), []);
}

export function discardAll() {
  flushers.forEach((f) => f.discard?.());
}

// The tab or window is going away (closed, reloaded): what is still typed leaves in a request that
// the browser lets finish after the page is gone. Only once it is really going (pagehide): at
// beforeunload the user may still choose to stay, and the change then goes on in its usual order.
function beaconAll() {
  flushers.forEach((f) => f.beacon?.());
}
window.addEventListener('pagehide', beaconAll);
window.addEventListener('beforeunload', (event) => {
  // Anything the service has not taken yet: once the page is gone, a refusal of the last request
  // would have nobody to tell, so ask before it can be lost.
  if (hasUnsaved()) {
    event.preventDefault();
    event.returnValue = '';
  }
});
