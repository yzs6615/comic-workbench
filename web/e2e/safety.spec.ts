// Data safety and small windows, from the 2026-12 review: an edit made in one chapter never lands in
// another, a refused save is never finalised, the capsule fits a laptop window, dialogs keep focus.
import { expect, test, type Page, type Route } from '@playwright/test';
import path from 'node:path';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const RAW = path.join(DATA, 'raw', '灯下的修锁铺', '第01话 开张');

interface Bubble { id: number; translation: string; state: string; font: { size: number } }
interface Detail { page: { id: number }; bubbles: Bubble[] }
interface Session { path: string; pages: { id: number }[] }

async function session() {
  return (await api<{ session: Session }>('GET', '/api/session/state')).session;
}
async function detail(index = 0) {
  const id = (await session()).pages[index].id;
  return api<Detail>('GET', `/api/session/pages/${id}`);
}
async function job(id: string) {
  let state = await api<{ status: string; error: string | null }>('GET', `/api/jobs/${id}`);
  while (state.status === 'running') {
    await new Promise((r) => setTimeout(r, 120));
    state = await api('GET', `/api/jobs/${id}`);
  }
  if (state.status !== 'done') throw new Error(state.error ?? 'job failed');
}
/** Whether a request is a translation save. */
function translationSave(route: Route) {
  const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
  return body.op === 'update' && !!body.fields && 'translation' in body.fields;
}

/** A new practice chapter opened from the home page, on its first line. */
async function practice(page: Page) {
  await api('PUT', '/api/prefs', {
    theme: 'light', largeText: false, autoFind: false, tint: true, foldRoles: false,
    // foldLettering is the 嵌字 section's open state: open, so the size stepper shows.
    foldLettering: true, railOpen: true, inspectorOpen: true, reviewMode: 'anomalies',
  });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  await page.getByRole('button', { name: '试用示例' }).first().click();
  await page.locator('.cv-page').waitFor();
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
}

// Leave the shared settings and the recent list as the other files expect them: these tests open
// many practice chapters, which would push the sample projects off the home page's recent list.
test.afterAll(async () => {
  await api('PUT', '/api/prefs', { foldLettering: false, reviewMode: 'anomalies' });
  for (const name of ['排练场的两句对白', '排练场（校对稿）', '修锁铺的一天', '义演之夜', '第42话 雨夜的约定']) {
    await api('POST', '/api/projects/open', { path: path.join(DATA, 'projects', `${name}.comicproj`) });
  }
  await api('POST', '/api/session/close');
});

test('a size step made just before leaving is saved to its own chapter, never to the next one', async ({ page }) => {
  await practice(page);
  const first = await session();
  const before = (await detail()).bubbles[0];
  // One step up, then straight home and into another practice chapter (same page and line ids).
  await page.getByRole('button', { name: '字号增大' }).click();
  await page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' }).click();
  await page.getByRole('button', { name: '试用示例' }).first().click();
  await page.locator('.cv-page').waitFor();
  const second = await session();
  expect(second.path).not.toBe(first.path);
  expect((await detail()).bubbles[0].font.size).toBe(before.font.size);
  // The step went to the chapter it was made in.
  await api('POST', '/api/projects/open', { path: first.path });
  expect((await detail()).bubbles[0].font.size).toBe(before.font.size + 1);
});

test('after another window opens a different chapter, this page writes nothing into it', async ({ page }) => {
  await practice(page);
  const shown = await session();
  // "Another window": the service now has another chapter open, with the same page and line ids.
  await api('POST', '/api/projects/practice');
  const other = await session();
  expect(other.path).not.toBe(shown.path);
  const untouched = await detail();
  await page.keyboard.type('！');
  await expect(page.locator('.toast').filter({ hasText: '工程已经切换' }).first()).toBeVisible();
  await page.getByRole('button', { name: '字号增大' }).click();
  await page.keyboard.press('Control+Enter');
  await page.waitForTimeout(400);
  const after = await detail();
  expect((await session()).path).toBe(other.path);
  expect(after.bubbles.map((b) => [b.translation, b.state, b.font.size]))
    .toEqual(untouched.bubbles.map((b) => [b.translation, b.state, b.font.size]));
});

test('a translation save held up on its way never lands in the chapter opened after it', async ({ page }) => {
  await practice(page);
  const first = await session();
  const [one] = (await detail()).bubbles;
  // The save leaves, and the connection holds it.
  const held: Route[] = [];
  await page.route('**/api/session/pages/*/edit', async (route) => {
    if (translationSave(route)) held.push(route);
    else await route.continue();
  });
  await page.keyboard.type('！');
  await expect.poll(() => held.length).toBe(1);
  // Leaving waits a moment for it, says so, and stays; a second try leaves without it.
  const home = page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' });
  await home.click();
  await expect(page.locator('.sb-message')).toContainText('还在保存', { timeout: 8000 });
  await expect(page.locator('.cv-page')).toBeVisible();
  await home.click();
  await page.getByRole('button', { name: '试用示例' }).first().click();
  await page.locator('.cv-page').waitFor();
  const second = await session();
  expect(second.path).not.toBe(first.path);
  const before = await detail();
  // The held save finally arrives: refused, as it belongs to the earlier opening.
  await held[0].continue();
  await page.unroute('**/api/session/pages/*/edit');
  await expect(page.locator('.toast').filter({ hasText: '工程已经切换' }).first()).toBeVisible();
  expect((await detail()).bubbles.map((b) => b.translation)).toEqual(before.bubbles.map((b) => b.translation));
  await api('POST', '/api/projects/open', { path: first.path });
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
});

test('a late save reply does not pull the view back to the page it came from', async ({ page }) => {
  await api('PUT', '/api/prefs', { autoFind: false, foldLettering: true, inspectorOpen: true, railOpen: true });
  await api('POST', '/api/projects/practice');
  const started = await api<{ id: string }>('POST', '/api/import/run',
    { paths: ['001.png', '002.png'].map((n) => path.join(RAW, n)), intoCurrent: true });
  await job(started.id);
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  // The reply to this save comes back late, after the user has turned the page.
  let release!: () => void;
  const late = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/session/pages/*/edit', async (route) => {
    if (!translationSave(route)) return route.continue();
    const response = await route.fetch();
    await late;
    await route.fulfill({ response });
  });
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`${one.translation}！`);
  await page.getByRole('button', { name: '下一页（→）' }).click();
  await expect(page.locator('.cap-odometer b')).toHaveText('02');
  release();
  await page.waitForTimeout(500);
  await expect(page.locator('.cap-odometer b')).toHaveText('02');
  await page.unroute('**/api/session/pages/*/edit');
});

test('a translation the service refused to save is not finalised by Ctrl+Enter', async ({ page }) => {
  await practice(page);
  const [one] = (await detail()).bubbles;
  // The next translation saves fail, as a full disk or a lost connection would.
  let refuse = true;
  await page.route('**/api/session/pages/*/edit', async (route) => {
    if (refuse && translationSave(route)) {
      await route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: '磁盘已满，保存失败。' }) });
    } else {
      await route.continue();
    }
  });
  await page.keyboard.type('！');
  await page.keyboard.press('Control+Enter');
  await page.waitForTimeout(400);
  // Nothing finalised, the old text untouched, the new text still in the field, the line still chosen.
  const kept = (await detail()).bubbles[0];
  expect(kept.state).not.toBe('confirmed');
  expect(kept.translation).toBe(one.translation);
  await expect(page.locator('#f-translation')).toHaveValue(`${one.translation}！`);
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(one.id));
  // Once saving works again, Ctrl+Enter saves the new text first and finalises that.
  refuse = false;
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  expect((await detail()).bubbles[0].translation).toBe(`${one.translation}！`);
});

for (const [width, height] of [[1280, 720], [1152, 720], [1024, 700]] as const) {
  test(`the capsule and the title bar fit at ${width}×${height}, the main button whole`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await practice(page);
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
    const stage = (await page.locator('.capsule-bar').evaluate((el) => el.parentElement!.getBoundingClientRect().toJSON())) as DOMRect;
    const bar = (await page.locator('.capsule-bar').boundingBox())!;
    expect(bar.x).toBeGreaterThanOrEqual(stage.x);
    expect(bar.x + bar.width).toBeLessThanOrEqual(stage.x + stage.width + 0.5);
    const main = page.locator('.cap-main');
    await expect(main).toBeVisible();
    const box = (await main.boundingBox())!;
    expect(box.x + box.width).toBeLessThanOrEqual(bar.x + bar.width + 0.5);
    const clipped = await main.evaluate((el) => {
      const text = el.querySelector('.cap-main-text') as HTMLElement;
      return text.scrollWidth > text.clientWidth + 1;
    });
    expect(clipped).toBe(false);
    // The title bar keeps its place and steps on one line, nothing running under the search box.
    const way = await page.locator('.tb-way').evaluate((el) => ({ need: el.scrollWidth, room: el.clientWidth }));
    expect(way.need).toBeLessThanOrEqual(way.room);
    const home = (await page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' }).boundingBox())!;
    expect(home.height).toBeLessThan(home.width + 8); // one line, not 首 over 页
    // Whatever no longer fits waits behind 更多.
    const fit = Number(await page.locator('.capsule-bar').getAttribute('data-fit'));
    if (fit >= 2) {
      await page.getByRole('button', { name: '更多工具' }).click();
      await expect(page.locator('.cap-overflow')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(page.locator('.cap-overflow')).toBeHidden();
    }
  });
}

test('F1 guide keeps Tab inside itself and gives focus back when closed', async ({ page }) => {
  await practice(page);
  await page.locator('.cv').focus();
  await page.keyboard.press('F1');
  const guide = page.getByRole('dialog', { name: '操作指南与快捷键' });
  await expect(guide).toBeVisible();
  await expect.poll(() => guide.evaluate((el) => el.contains(document.activeElement))).toBe(true);
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press('Tab');
    expect(await guide.evaluate((el) => el.contains(document.activeElement))).toBe(true);
  }
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press('Shift+Tab');
    expect(await guide.evaluate((el) => el.contains(document.activeElement))).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(guide).toBeHidden();
  await expect(page.locator('.cv')).toBeFocused();
});
