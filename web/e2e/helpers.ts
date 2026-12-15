import { readFileSync } from 'node:fs';
import type { Page } from '@playwright/test';
import { STATE } from './global-setup';

export function server(): { origin: string; token: string } {
  return JSON.parse(readFileSync(STATE, 'utf8'));
}

export async function api<T = unknown>(method: string, url: string, body?: unknown): Promise<T> {
  const { origin, token } = server();
  const response = await fetch(origin + url, {
    method,
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`${method} ${url} → ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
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
