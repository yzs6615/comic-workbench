// Talks to server/app.py. The per-launch token arrives in the URL fragment (#t=…), is kept
// for this tab only, and is removed from the address so it never shows up anywhere else.
import type { Job } from './types';

const KEY_TOKEN = 'cw.token';
const KEY_API = 'cw.api';

function readLaunchParams() {
  const params = new URLSearchParams(location.hash.slice(1));
  const token = params.get('t');
  if (token) {
    sessionStorage.setItem(KEY_TOKEN, token);
    const api = params.get('api');
    if (api) sessionStorage.setItem(KEY_API, api.replace(/\/$/, ''));
    history.replaceState(null, '', location.pathname + location.search);
  }
  return {
    token: sessionStorage.getItem(KEY_TOKEN) ?? '',
    base: sessionStorage.getItem(KEY_API) ?? '',
  };
}

const launch = readLaunchParams();

export class ApiError extends Error {
  status: number;
  /** The request was made for a chapter that is no longer the open one; nothing was written. */
  stale: boolean;
  /** A typed change refused because the line changed elsewhere: what each field holds now. */
  conflict: Record<string, string> | null;
  constructor(message: string, status: number, stale = false, conflict: Record<string, string> | null = null) {
    super(message);
    this.status = status;
    this.stale = stale;
    this.conflict = conflict;
  }
}

export interface ApiOptions {
  /** The chapter opening this request belongs to (Session.openId). The server refuses the request
   *  if another chapter has been opened since, so it can never land in the wrong one. */
  open?: string | null;
  /** Let the request finish even if the page is being closed (the last save before leaving). */
  keepalive?: boolean;
  /** The reader opening this request belongs to (ReaderData.reading): refused once the reader was
   *  closed or another chapter opened in its place, here or in another window. */
  reading?: string | null;
}

/** Changes to the open chapter this page made that the service has answered: a summary read across
 *  one of them may have been taken before it, so it is not trusted (readSettled). Settings, the
 *  shelf, reading places and the like change nothing a chapter summary shows: they do not count. */
let written = 0;
const CHAPTER_WRITE = /^\/api\/(session\/|reader\/save|import\/)/;

export async function api<T>(method: string, path: string, body?: unknown, options: ApiOptions = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(launch.base + path, {
      method,
      headers: {
        Authorization: `Bearer ${launch.token}`,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...(options.open ? { 'X-Open-Id': options.open } : {}),
        ...(options.reading ? { 'X-Reading-Id': options.reading } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      keepalive: options.keepalive || undefined,
    });
  } catch {
    throw new ApiError('无法连接工作台本地服务。请关闭窗口后重新启动。', 0);
  }
  if (!response.ok) {
    let message = response.status === 401 ? '本地服务拒绝了请求：启动令牌无效，请重新启动工作台。' : `请求失败（${response.status}）`;
    let stale = false;
    let conflict: Record<string, string> | null = null;
    try {
      const data = await response.json();
      if (data?.detail && typeof data.detail === 'string') message = data.detail;
      else if (Array.isArray(data?.detail)) message = '请求内容不完整，请重试。';
      stale = data?.stale === true;
      if (data?.conflict && typeof data.conflict === 'object') conflict = data.conflict;
    } catch {
      /* plain-text error */
    }
    throw new ApiError(message, response.status, stale, conflict);
  }
  if (method !== 'GET' && CHAPTER_WRITE.test(path)) written += 1;
  return (await response.json()) as T;
}

/** A summary (the chapter's pages, its undo, its runs) read with nothing changed here while it was
 *  on its way. One that crossed a change of this page's (a page deleted, a line made final) may
 *  describe the chapter before it: it is read again; null if changes keep crossing it. */
export async function readSettled<T>(path: string, options: ApiOptions = {}, still: () => boolean = () => true): Promise<T | null> {
  for (let tries = 0; tries < 4; tries += 1) {
    // Whoever asked is gone (the editor of a chapter left): nothing is read again for it.
    if (!still()) return null;
    const before = written;
    const reply = await api<T>('GET', path, undefined, options);
    if (written === before) return reply;
  }
  return null;
}

/** api() bound to one chapter opening: every request it makes carries that chapter's openId. */
export type ScopedApi = <T>(method: string, path: string, body?: unknown, options?: Omit<ApiOptions, 'open'>) => Promise<T>;
export function scopedApi(open: string | null): ScopedApi {
  return <T,>(method: string, path: string, body?: unknown, options: Omit<ApiOptions, 'open'> = {}) =>
    api<T>(method, path, body, { ...options, open });
}

/** URL for an <img> that cannot send headers: the token rides in ?t=. */
export function assetUrl(path: string, query: Record<string, string | number> = {}): string {
  const params = new URLSearchParams({ ...Object.fromEntries(Object.entries(query).map(([k, v]) => [k, String(v)])), t: launch.token });
  return `${launch.base}${path}?${params}`;
}

export function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Poll a job until it finishes, reporting progress on the way. */
export async function waitJob<T>(job: Job<T>, onProgress: (job: Job<T>) => void): Promise<T> {
  let current = job;
  onProgress(current);
  while (current.status === 'running') {
    await sleep(180);
    current = await api<Job<T>>('GET', `/api/jobs/${current.id}`);
    onProgress(current);
  }
  if (current.status === 'error') throw new ApiError(current.error || '任务失败。', 500);
  return current.result as T;
}

export function hasToken() {
  return Boolean(launch.token);
}

/** Server-sent events from /api/events. EventSource cannot send headers, so the token rides in ?t=. */
export function openEvents(handlers: Record<string, (data: any) => void>): () => void {
  if (!launch.token) return () => {};
  let source: EventSource | null = null;
  let closed = false;
  let retry: ReturnType<typeof setTimeout> | undefined;
  const connect = () => {
    if (closed) return;
    source = new EventSource(`${launch.base}/api/events?t=${encodeURIComponent(launch.token)}`);
    for (const [kind, handler] of Object.entries(handlers)) {
      source.addEventListener(kind, (event) => {
        try {
          handler(JSON.parse((event as MessageEvent).data));
        } catch {
          /* a malformed event is ignored */
        }
      });
    }
    source.onerror = () => {
      // EventSource retries by itself; after a hard failure start over a little later.
      if (source?.readyState === EventSource.CLOSED) {
        source = null;
        retry = setTimeout(connect, 2000);
      }
    };
  };
  connect();
  return () => {
    closed = true;
    clearTimeout(retry);
    source?.close();
  };
}
