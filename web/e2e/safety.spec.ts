// Data safety and small windows, from the 2026-12 review: an edit made in one chapter never lands in
// another, a refused save is never finalised, the capsule fits a laptop window, dialogs keep focus.
import { expect, test, type Page, type Route } from '@playwright/test';
import path from 'node:path';
import { DATA } from './global-setup';
import { api, apiResponse, openWorkbench } from './helpers';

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
async function job<T = unknown>(id: string): Promise<T> {
  let state = await api<{ status: string; error: string | null; result: T }>('GET', `/api/jobs/${id}`);
  while (state.status === 'running') {
    await new Promise((r) => setTimeout(r, 120));
    state = await api('GET', `/api/jobs/${id}`);
  }
  if (state.status !== 'done') throw new Error(state.error ?? 'job failed');
  return state.result;
}

/** 整章校对 makes line 1 the setup of line 2, with 结束 as the secret line 1 must not give away. */
async function foreshadow() {
  type Line = { id: number; target: string; base: string };
  const started = await api<{ id: string }>('POST', '/api/review/scan');
  const { lines } = await job<{ lines: Line[] }>(started.id);
  const [setup, reveal] = lines;
  await api('POST', '/api/review/save', {
    id: setup.id, base: setup.base, text: setup.target,
    partner: reveal.id, partnerBase: reveal.base, otherText: reveal.target, secret: '结束',
  });
  await api('POST', '/api/review/close');
}

/** Every translation save the page sends, with the status it got back. */
function watchSaves(page: Page) {
  const saves: number[] = [];
  page.on('response', (response) => {
    const request = response.request();
    if (request.method() !== 'POST' || !/\/api\/session\/pages\/\d+\/edit$/.test(request.url())) return;
    const body = request.postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op === 'update' && body.fields && 'translation' in body.fields) saves.push(response.status());
  });
  return saves;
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
  // Leaving waits a moment for it, then asks; only 放弃修改并离开 leaves without it.
  const home = page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' });
  await home.click();
  const ask = page.getByRole('dialog', { name: '上一处修改还在保存' });
  await expect(ask).toBeVisible({ timeout: 8000 });
  await expect(page.locator('.cv-page')).toBeVisible();
  await ask.getByRole('button', { name: '放弃修改并离开' }).click();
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

test('a save refused by a rule is sent once, not again by itself; Ctrl+Enter tries once more', async ({ page }) => {
  await practice(page);
  await foreshadow();
  const [one] = (await detail()).bubbles;
  const saves = watchSaves(page);
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('结束');
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0]).toBe(400);
  // Hands off the keyboard: nothing more is sent, and the refusal is said once.
  await page.waitForTimeout(3000);
  expect(saves).toHaveLength(1);
  await expect(page.locator('.toast.error')).toHaveCount(1);
  await expect(page.locator('#f-translation')).toHaveValue(`${one.translation}结束`);
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
  // Ctrl+Enter is a retry: one more request, refused again, nothing made final, the line stays.
  await page.keyboard.press('Control+Enter');
  await expect.poll(() => saves.length).toBe(2);
  await page.waitForTimeout(1500);
  expect(saves).toHaveLength(2);
  const kept = (await detail()).bubbles[0];
  expect([kept.translation, kept.state]).toEqual([one.translation, one.state]);
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(one.id));
  await expect(page.locator('#f-translation')).toBeFocused();
  // Rewritten, it is saved at once.
  await page.locator('#f-translation').fill('我们走吧，快！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('我们走吧，快！');
  expect(saves.at(-1)).toBe(200);
});

test('leaving with a refused change asks; a double click is one request, and only 放弃 gives it up', async ({ page }) => {
  await practice(page);
  await foreshadow();
  const first = await session();
  const [one] = (await detail()).bubbles;
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('结束');
  await expect(page.locator('.toast.error').first()).toBeVisible();
  const home = page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' });
  await home.dblclick();
  const ask = page.getByRole('dialog', { name: '有一处修改没有保存' });
  await expect(ask).toBeVisible();
  await expect(ask.getByRole('button', { name: '继续修改' })).toBeFocused();
  // 继续修改: back in the field, the text still there.
  await ask.getByRole('button', { name: '继续修改' }).click();
  await expect(ask).toBeHidden();
  await expect(page.locator('#f-translation')).toBeFocused();
  await expect(page.locator('#f-translation')).toHaveValue(`${one.translation}结束`);
  expect((await session()).path).toBe(first.path);
  // 重试保存 is refused by the same rule: asked again. Esc is 继续修改.
  await home.click();
  await ask.getByRole('button', { name: '重试保存' }).click();
  await expect(ask).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(ask).toBeHidden();
  await expect(page.locator('.cv-page')).toBeVisible();
  // Only 放弃修改并离开 leaves without it.
  await home.click();
  await ask.getByRole('button', { name: '放弃修改并离开' }).click();
  await expect(page.getByRole('button', { name: '试用示例' }).first()).toBeVisible();
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
});

test('a line changed in another window is not overwritten: both versions, and the choice', async ({ page }) => {
  await practice(page);
  const [one] = (await detail()).bubbles;
  const saves = watchSaves(page);
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`${one.translation}！`);
  // Another window of the same chapter rewrites the line.
  await api('POST', `/api/session/pages/${(await detail()).page.id}/edit`,
    { op: 'update', id: one.id, fields: { translation: 'OTHER NEW' } });
  await page.keyboard.type('？');
  const note = page.locator('.conflict-note');
  await expect(note).toBeVisible();
  await expect(note).toContainText('「OTHER NEW」');
  expect((await detail()).bubbles[0].translation).toBe('OTHER NEW');
  const sent = saves.length;
  expect(saves.at(-1)).toBe(409);
  // Nothing is sent over it by itself, not even when typing on.
  await page.keyboard.type('？');
  await page.waitForTimeout(1500);
  expect(saves).toHaveLength(sent);
  await expect(page.locator('#f-translation')).toHaveValue(`${one.translation}！？？`);
  // 改用这一版: their text in the field, and typing on from it saves.
  await note.getByRole('button', { name: '改用这一版' }).click();
  await expect(note).toBeHidden();
  await expect(page.locator('#f-translation')).toHaveValue('OTHER NEW');
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('!');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('OTHER NEW!');
  // Changed elsewhere again; 保留我的 saves the typed text over it, knowingly.
  await api('POST', `/api/session/pages/${(await detail()).page.id}/edit`,
    { op: 'update', id: one.id, fields: { translation: 'THIRD' } });
  await page.keyboard.type('!');
  await expect(note).toContainText('「THIRD」');
  await note.getByRole('button', { name: '保留我的' }).click();
  await expect(note).toBeHidden();
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('OTHER NEW!!');
});

test('a write to the chapter that names no opening is refused', async () => {
  await api('POST', '/api/projects/practice');
  const d = await detail();
  const refused = await apiResponse('POST', `/api/session/pages/${d.page.id}/edit`,
    { op: 'update', id: d.bubbles[0].id, fields: { translation: '没有批次' } }, '');
  expect(refused.status).toBe(409);
  expect(((await refused.json()) as { stale: boolean }).stale).toBe(true);
  expect((await detail()).bubbles[0].translation).toBe(d.bubbles[0].translation);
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
