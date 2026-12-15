import { readFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { STATE } from './global-setup';

export function server(): { origin: string; token: string } {
  return JSON.parse(readFileSync(STATE, 'utf8'));
}

/** A request as the page makes it: a write names the chapter opening it is for (X-Open-Id), the
 *  one open when it is sent; ``open`` names another (or '' for none) to test a refusal. */
export async function api<T = unknown>(method: string, url: string, body?: unknown, open?: string, extra: Record<string, string> = {}): Promise<T> {
  const response = await apiResponse(method, url, body, open, extra);
  if (!response.ok) throw new Error(`${method} ${url} → ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export async function apiResponse(method: string, url: string, body?: unknown, open?: string, extra: Record<string, string> = {}): Promise<Response> {
  const { origin, token } = server();
  const headers: Record<string, string> = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', ...extra };
  if (open === undefined && method !== 'GET') {
    const state = await fetch(origin + '/api/session/state', { headers: { Authorization: `Bearer ${token}` } });
    open = ((await state.json()) as { session: { openId?: string } | null }).session?.openId ?? '';
  }
  if (open !== undefined && method !== 'GET') headers['X-Open-Id'] = open;
  return fetch(origin + url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
}

const WORDS = ['source', 'translation', 'speaker', 'listener'];

/** A change of a line's words as the page sends it (another window, for a test): each typed field
 *  names the text it replaces, read now; the service refuses a change that names nothing. */
export async function updateLine<T = unknown>(pageId: number, id: number, fields: Record<string, unknown>, open?: string): Promise<T> {
  const page = await api<{ bubbles: Record<string, unknown>[] }>('GET', `/api/session/pages/${pageId}`);
  const bubble = page.bubbles.find((b) => b.id === id);
  if (!bubble) throw new Error(`no line ${id} on page ${pageId}`);
  const expect = Object.fromEntries(Object.keys(fields).filter((f) => WORDS.includes(f)).map((f) => [f, bubble[f]]));
  return api<T>('POST', `/api/session/pages/${pageId}/edit`, { op: 'update', id, fields, expect }, open);
}

/** Open the workbench as the desktop shell would: token in the fragment; ?chrome=1 shows — □ ×. */
export async function openWorkbench(page: Page, { chrome = true } = {}) {
  const { origin, token } = server();
  await page.goto(`${origin}/${chrome ? '?chrome=1' : ''}#t=${token}`);
  await page.locator('.app').waitFor();
  await page.evaluate(() => document.fonts.ready);
}

/** Wait until every image on the page has decoded (thumbnails and the specimen). */
export async function imagesSettled(page: Page) {
  await page.waitForFunction(() =>
    Array.from(document.images).every((img) => {
      // A lazy image below the fold never loads until scrolled to: not part of the picture.
      const r = img.getBoundingClientRect();
      const offscreen = r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth || !r.width;
      if (img.loading === 'lazy' && offscreen) return true;
      return img.complete && (img.naturalWidth > 0 || !img.getAttribute('src'));
    }),
  );
}
