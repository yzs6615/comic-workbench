// Edits that are typed but not yet saved (a field's short typing delay, a size step), and the
// requests already on their way. Leaving the chapter, opening another one or closing the window
// first waits for all of them here, so the last change is never lost or written somewhere else.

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

export function discardAll() {
  flushers.forEach((f) => f.discard?.());
}

// The tab or window is going away (closed, reloaded): what is still typed leaves in a request that
// the browser lets finish after the page is gone.
function beaconAll() {
  flushers.forEach((f) => f.beacon?.());
}
window.addEventListener('pagehide', beaconAll);
window.addEventListener('beforeunload', (event) => {
  beaconAll();
  // A change whose save was refused cannot be sent again as it is: ask before it is lost.
  if (hasUnsaved()) {
    event.preventDefault();
    event.returnValue = '';
  }
});
