// Data safety and small windows, from the 2026-12 review: an edit made in one chapter never lands in
// another, a refused save is never finalised, the capsule fits a laptop window, dialogs keep focus.
import { expect, test, type Page, type Route } from '@playwright/test';
import path from 'node:path';
import { DATA } from './global-setup';
import { api, apiResponse, openWorkbench, updateLine } from './helpers';

const RAW = path.join(DATA, 'raw', '灯下的修锁铺', '第01话 开张');

interface Bubble { id: number; source: string; translation: string; state: string; font: { size: number } }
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
  await updateLine((await detail()).page.id, one.id, { translation: 'OTHER NEW' });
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
  await updateLine((await detail()).page.id, one.id, { translation: 'THIRD' });
  await page.keyboard.type('!');
  await expect(note).toContainText('「THIRD」');
  await note.getByRole('button', { name: '保留我的' }).click();
  await expect(note).toBeHidden();
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('OTHER NEW!!');
});

/** The practice chapter with a blank page after it, line 1 the setup of line 2 (secret 结束). */
async function twoPages(page: Page) {
  await api('PUT', '/api/prefs', {
    theme: 'light', largeText: false, autoFind: false, tint: true, foldRoles: false,
    foldLettering: false, railOpen: true, inspectorOpen: true, reviewMode: 'anomalies',
  });
  await api('POST', '/api/projects/practice');
  const started = await api<{ id: string }>('POST', '/api/import/run', { paths: [path.join(RAW, '001.png')], intoCurrent: true });
  await job(started.id);
  await foreshadow();
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  return (await detail()).bubbles;
}

test('a refused change stays with its line through another line, another page and a folded panel', async ({ page }) => {
  const [one, two] = await twoPages(page);
  const field = page.locator('#f-translation');
  const row = (id: number) => page.locator(`.insp-list .ln[data-id="${id}"]`);
  await row(one.id).click();
  await field.focus();
  await page.keyboard.press('End');
  await page.keyboard.type('结束');
  const note = page.locator('.refused-note');
  await expect(note).toContainText('谜底「结束」');
  const typed = `${one.translation}结束`;
  // Another line, chosen in the list: the refused words wait with line 1, marked.
  await row(two.id).click();
  await expect(field).toHaveValue(two.translation);
  await expect(note).toHaveCount(0);
  await expect(row(one.id).locator('.ln-mark')).toHaveText('未保存');
  await row(one.id).click();
  await expect(field).toHaveValue(typed);
  await expect(note).toContainText('谜底「结束」');
  // Another page and back.
  await page.getByRole('button', { name: '下一页（→）' }).click();
  await expect(page.locator('.cap-odometer b')).toHaveText('02');
  await page.getByRole('button', { name: '上一页（←）' }).click();
  await expect(page.locator('.cap-odometer b')).toHaveText('01');
  await row(one.id).click();
  await expect(field).toHaveValue(typed);
  // The panel folded away and opened again.
  await page.getByRole('button', { name: '收起对白栏' }).click();
  await expect(field).toHaveCount(0);
  await page.getByRole('button', { name: '展开对白栏' }).click();
  await row(one.id).click();
  await expect(field).toHaveValue(typed);
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
  // Leaving names where it is; 继续修改 goes back to that line, the cursor in 译文.
  await row(two.id).click();
  await page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' }).click();
  const ask = page.getByRole('dialog', { name: '有一处修改没有保存' });
  await expect(ask).toContainText('第 1 页有 1 句对白的修改还没有保存');
  await expect(ask).toContainText('谜底「结束」');
  await ask.getByRole('button', { name: '继续修改' }).click();
  await expect(ask).toBeHidden();
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(one.id));
  await expect(field).toBeFocused();
  await expect(field).toHaveValue(typed);
  await api('PUT', '/api/prefs', { inspectorOpen: true });
});

test('a refusal that answers after another line was chosen is kept with its own line', async ({ page }) => {
  const [one, two] = await twoPages(page);
  const field = page.locator('#f-translation');
  const row = (id: number) => page.locator(`.insp-list .ln[data-id="${id}"]`);
  await row(one.id).click();
  let release!: () => void;
  const late = new Promise<void>((resolve) => { release = resolve; });
  let held = 0;
  await page.route('**/api/session/pages/*/edit', async (route) => {
    if (!translationSave(route)) return route.continue();
    held += 1;
    const response = await route.fetch();
    await late;
    await route.fulfill({ response });
  });
  await field.focus();
  await page.keyboard.press('End');
  await page.keyboard.type('结束');
  await expect.poll(() => held).toBe(1);
  await row(two.id).click();
  await expect(field).toHaveValue(two.translation);
  release();
  await expect(row(one.id).locator('.ln-mark')).toHaveText('未保存');
  await expect(page.locator('.refused-note')).toHaveCount(0);
  await row(one.id).click();
  await expect(field).toHaveValue(`${one.translation}结束`);
  await expect(page.locator('.refused-note')).toContainText('谜底「结束」');
  await page.unroute('**/api/session/pages/*/edit');
  expect(held).toBe(1);
});

test('closing the window from 整章校对 asks about its draft: stay, give up, or save and close', async ({ page }) => {
  // Stands in for the desktop shell: the window's close is only counted.
  await page.addInitScript(() => {
    const w = window as unknown as { __closed: number; pywebview: unknown };
    w.__closed = 0;
    const api = new Proxy({}, {
      get: (_target, name) => {
        if (name === 'then') return undefined;
        return async () => {
          if (name === 'close') w.__closed += 1;
          if (name === 'info') return { platform: 'win32', maximized: false, nativeFrame: true };
          if (name === 'pick_images' || name === 'pick_projects') return [];
          if (name === 'read_clipboard') return '';
          if (name === 'toggle_maximize' || name === 'start_drag' || name === 'start_resize') return false;
          return null;
        };
      },
    });
    w.pywebview = { api };
  });
  await practice(page);
  const closed = () => page.evaluate(() => (window as unknown as { __closed: number }).__closed);
  const words = async () => (await detail()).bubbles.map((b) => b.translation);
  const before = await words();
  await page.keyboard.press('Control+k');
  await page.keyboard.type('整章校对');
  await page.keyboard.press('Enter');
  const room = page.getByRole('dialog', { name: '整章校对' });
  await expect(room).toBeVisible();
  const main = room.getByLabel(/^(译图|铺垫)译文$/);
  await main.fill('校对里改过的译文');
  const ask = page.getByRole('dialog', { name: '有一处修改没有保存' });
  const closeAsked = () => page.evaluate(() => window.__cwShell!.closeRequested());
  // 继续修改: the room stays, with the draft and the cursor in it; the window is not closed.
  await closeAsked();
  await expect(ask).toContainText('整章校对里改过的内容还没有保存');
  await ask.getByRole('button', { name: '继续修改' }).click();
  await expect(ask).toBeHidden();
  await expect(room).toBeVisible();
  await expect(main).toHaveValue('校对里改过的译文');
  await expect(main).toBeFocused();
  expect(await closed()).toBe(0);
  expect(await words()).toEqual(before);
  // 放弃修改并离开: closed without it.
  await closeAsked();
  await ask.getByRole('button', { name: '放弃修改并离开' }).click();
  await expect.poll(closed).toBe(1);
  expect(await words()).toEqual(before);
  // 重试保存: this room's 保存, then closed.
  await main.fill('校对里改过的译文');
  await closeAsked();
  await ask.getByRole('button', { name: '重试保存' }).click();
  await expect.poll(closed).toBe(2);
  expect(await words()).toContain('校对里改过的译文');
});

test('a recognised source does not replace one changed elsewhere meanwhile: both shown, the choice', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  // Recognition is stood in for: it read 'OCR replacement' while the line still held its old source.
  await page.route('**/api/ocr/languages', (route) => route.fulfill({ json: { languages: [{ tag: 'ja', name: '日本語' }] } }));
  await page.route('**/recognize', (route) => route.fulfill({ json: { text: 'OCR replacement', current: one.source } }));
  const source = async () => (await detail()).bubbles[0].source;
  const recognise = async () => {
    await page.getByRole('button', { name: '识别选区…' }).click();
    const language = page.getByRole('dialog', { name: '用 Windows 文字识别' });
    const result = page.getByRole('dialog', { name: '识别出的原文' });
    await expect(language.or(result)).toBeVisible();
    if (await language.isVisible()) await language.getByRole('button', { name: '识别', exact: true }).click();
    await expect(result).toBeVisible();
    return result;
  };
  let sheet = await recognise();
  await updateLine(d.page.id, one.id, { source: 'Fresh from other' });
  await sheet.getByRole('button', { name: '替换原文' }).click();
  await expect(sheet).toContainText('别处的原文「Fresh from other」');
  await expect(sheet.getByRole('button', { name: '仍然替换' })).toBeVisible();
  expect(await source()).toBe('Fresh from other');
  // 保留现在的原文: nothing replaced.
  await sheet.getByRole('button', { name: '保留现在的原文' }).click();
  await expect(sheet).toBeHidden();
  expect(await source()).toBe('Fresh from other');
  // Again; 仍然替换 replaces it, knowingly.
  sheet = await recognise();
  await sheet.getByRole('button', { name: '替换原文' }).click();
  await expect(sheet).toContainText('别处的原文「Fresh from other」');
  await sheet.getByRole('button', { name: '仍然替换' }).click();
  await expect(sheet).toBeHidden();
  await expect.poll(source).toBe('OCR replacement');
});

test('taking the other version leaves nothing unsaved: leaving does not ask', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  const field = page.locator('#f-translation');
  await field.focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`${one.translation}！`);
  await updateLine(d.page.id, one.id, { translation: 'OTHER_1' });
  await page.keyboard.type('DRAFT_1');
  const note = page.locator('.conflict-note');
  await expect(note).toContainText('「OTHER_1」');
  await note.getByRole('button', { name: '改用这一版' }).click();
  await expect(field).toHaveValue('OTHER_1');
  // Another line and back: the newer text.
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await expect(field).toHaveValue('OTHER_1');
  await expect(page.locator(`.insp-list .ln[data-id="${one.id}"]`)).not.toContainText('未保存');
  expect((await detail()).bubbles[0].translation).toBe('OTHER_1');
  // Nothing typed since: straight home, no question.
  await page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' }).click();
  await expect(page.getByRole('button', { name: '试用示例' }).first()).toBeVisible();
  await expect(page.getByRole('dialog', { name: '有一处修改没有保存' })).toHaveCount(0);
});

test('a project dropped on the window is a way out: it asks about a refused change, and waits while a sheet is open', async ({ page }) => {
  await practice(page);
  await foreshadow();
  const first = await session();
  const [one] = (await detail()).bubbles;
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('结束');
  await expect(page.locator('.refused-note')).toBeVisible();
  const other = path.join(DATA, 'projects', '修锁铺的一天.comicproj');
  const drop = () => page.evaluate((p) => window.__cwShell?.dropped([p]), other);
  // A sheet open (the palette): the drop waits, nothing is imported, the draft stays.
  await page.keyboard.press('Control+k');
  await expect(page.locator('.palette, [role="dialog"]').first()).toBeVisible();
  await drop();
  await expect(page.locator('.toast').filter({ hasText: '先完成或关闭当前打开的面板' }).first()).toBeVisible();
  expect((await session()).path).toBe(first.path);
  await page.keyboard.press('Escape');
  // Dropped onto the editor, it would open another chapter: asked first, by line.
  await drop();
  const ask = page.getByRole('dialog', { name: '有一处修改没有保存' });
  await expect(ask).toBeVisible();
  await expect(ask).toContainText('第 1 页有 1 句');
  await ask.getByRole('button', { name: '继续修改' }).click();
  await expect(ask).toBeHidden();
  expect((await session()).path).toBe(first.path);
  await expect(page.locator('#f-translation')).toHaveValue(`${one.translation}结束`);
  await expect(page.locator('#f-translation')).toBeFocused();
  // Only 放弃修改并离开 lets the drop open the other chapter.
  await drop();
  await ask.getByRole('button', { name: '放弃修改并离开' }).click();
  await expect.poll(async () => (await session()).path).toContain('修锁铺的一天');
  await api('POST', '/api/projects/open', { path: first.path });
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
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

test('本页机器草稿全部定稿 makes final only the drafts seen when chosen, not one back meanwhile', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  expect([one.state, two.state]).toEqual(['machine', 'machine']);
  // Line 1 made final here; the field moves on to line 2.
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(two.id));
  await expect(page.locator('.sb-message')).toContainText('已定稿。还有 1 句没定稿');   // the line just made final is not counted
  // Line 2 rewritten by hand; its save is held up on its way.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const sent: string[] = [];
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const op = (route.request().postDataJSON() as { op: string }).op;
    sent.push(op);
    if (translationSave(route)) await held;
    await route.continue();
  });
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^校对/ }).click();
  await page.getByRole('menu', { name: '校对' }).locator('[role^="menuitem"]').filter({ hasText: /^本页机器草稿全部定稿/ }).click();
  // Meanwhile line 1 goes back to a machine draft (an undo, as in another window).
  await api('POST', '/api/session/undo');
  expect((await detail()).bubbles[0].state).toBe('machine');
  release();
  await expect.poll(async () => (await detail()).bubbles[1].translation).toBe(`${two.translation}！`);
  await page.waitForTimeout(600);
  // Line 1 was not seen as a draft when 定稿 was chosen: it is not made final.
  expect((await detail()).bubbles[0].state).toBe('machine');
  expect(sent).not.toContain('confirmPage');
  await expect(page.locator('.sb-message')).toContainText('这次没有定稿');
});

test('Ctrl+Enter goes on from the chapter as it is now: a line undone in another window is the one left', async ({ page }) => {
  await practice(page);
  const [one, two] = (await detail()).bubbles;
  const chosen = page.locator('.insp-list .ln[aria-selected="true"]');
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  // Another window takes line 1's 定稿 back; this one is not told.
  await api('POST', '/api/session/undo');
  expect((await detail()).bubbles[0].state).toBe('machine');
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');
  await expect(page.locator('.sb-message')).toContainText('已定稿。还有 1 句没定稿');
  await expect(chosen).toHaveAttribute('data-id', String(one.id));
});

test('a line refused for a source changed elsewhere shows that source, to be looked over and made final', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  await updateLine(d.page.id, one.id, { source: '外部已保存的新原文' });
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect(page.getByRole('alert')).toContainText('原文已经在别处改过');
  await expect(page.locator('#f-source')).toHaveValue('外部已保存的新原文');
  expect((await detail()).bubbles[0].state).toBe('machine');
  // Looked over as it is now: Ctrl+Enter makes it final.
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
});

test('Ctrl+Enter on a line shown final here but undone in another window stays on it, to be looked over', async ({ page }) => {
  await api('PUT', '/api/prefs', { autoContinue: false });
  await practice(page);
  const [, two] = (await detail()).bubbles;
  const chosen = page.locator('.insp-list .ln[aria-selected="true"]');
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  // Another window takes line 2's 定稿 back: it is now the only line left, and this one is not told.
  await api('POST', '/api/session/undo');
  expect((await detail()).bubbles.map((b) => b.state)).toEqual(['confirmed', 'machine']);
  const sent: string[] = [];
  await page.route('**/api/session/pages/*/edit', async (route) => {
    sent.push((route.request().postDataJSON() as { op: string }).op);
    await route.continue();
  });
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect(page.locator('.sb-message')).toContainText('这句的定稿在别处撤回了');
  await expect(page.locator('.sb-message')).not.toContainText('都已定稿');
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  expect(sent).not.toContain('confirm');
  expect((await detail()).bubbles[1].state).toBe('machine');
  // Looked over as it is now: Ctrl+Enter makes it final.
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');
  await page.unroute('**/api/session/pages/*/edit');
});

test('a page read begun before a save of this window landed never puts the older words back', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  const saves = watchSaves(page);
  await updateLine(d.page.id, one.id, { source: '外部已保存的新原文' });
  // The page read again after the refusal below is held up, its answer made before the save.
  let arrived = () => {};
  const asked = new Promise<void>((resolve) => { arrived = resolve; });
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let hold = true;
  await page.route(`**/api/session/pages/${d.page.id}`, async (route) => {
    if (!hold || route.request().method() !== 'GET') return route.continue();
    hold = false;
    const response = await route.fetch();
    arrived();
    await held;
    await route.fulfill({ response });
  });
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect(page.getByRole('alert')).toContainText('原文已经在别处改过');
  await asked;
  // Meanwhile a new translation is typed and saved.
  await page.locator('#f-translation').fill('新近保存的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('新近保存的译文');
  release();
  await page.waitForTimeout(600);
  await expect(page.locator('#f-translation')).toHaveValue('新近保存的译文');
  // The next change goes on from it: saved, not refused as made against older words.
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('新近保存的译文！');
  expect(saves.every((status) => status === 200)).toBe(true);
  await page.unroute(`**/api/session/pages/${d.page.id}`);
});

test('定稿并指定语言 for a line deleted in another window goes away and gives the editor its keys back', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^翻译/ }).click();
  await page.getByRole('menu', { name: '翻译' }).locator('[role^="menuitem"]').filter({ hasText: /^定稿并指定语言/ }).click();
  const sheet = page.getByRole('dialog', { name: '定稿并指定语言' });
  await expect(sheet).toBeVisible();
  // Another window deletes the line.
  await api('POST', `/api/session/pages/${d.page.id}/edit`, { op: 'delete', ids: [one.id] });
  await sheet.getByRole('button', { name: '定稿' }).click();
  await expect(sheet).toBeHidden();
  await expect(page.locator('.insp-list .ln')).toHaveCount(d.bubbles.length - 1);
  // The editor answers its keys again.
  await page.locator('.cv').focus();
  await page.keyboard.press('F1');
  await expect(page.getByRole('dialog', { name: '操作指南与快捷键' })).toBeVisible();
  await page.keyboard.press('Escape');
  expect((await detail()).bubbles.every((b) => b.state !== 'confirmed')).toBe(true);
});

/** Holds this page's reads (GET) once armed: each is answered by the service, then kept until let go. */
async function holdReads(page: Page, pageId: number) {
  const held: (() => void)[] = [];
  const state = { on: false };
  await page.route(`**/api/session/pages/${pageId}`, async (route) => {
    if (!state.on || route.request().method() !== 'GET') return route.continue();
    const response = await route.fetch();
    await new Promise<void>((resolve) => held.push(resolve));
    await route.fulfill({ response });
  });
  return { held, state };
}

test('a page read again after a refusal never takes the choice back: Ctrl+Enter acts on the line chosen since', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  const chosen = page.locator('.insp-list .ln[aria-selected="true"]');
  await updateLine(d.page.id, one.id, { source: '外部已保存的新原文' });
  const reads = await holdReads(page, d.page.id);
  reads.state.on = true;
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect(page.getByRole('alert')).toContainText('原文已经在别处改过');
  await expect.poll(() => reads.held.length).toBe(1);
  // Line 2 chosen meanwhile, the cursor in its translation.
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  await page.locator('#f-translation').focus();
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  reads.state.on = false;
  reads.held[0]();
  await page.waitForTimeout(500);
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');
  expect((await detail()).bubbles[0].state).toBe('machine');
  await page.unroute(`**/api/session/pages/${d.page.id}`);
});

test('a page read overtaken by a save every time it is read again is dropped, never shown', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  const saves = watchSaves(page);
  await updateLine(d.page.id, one.id, { source: '外部已保存的新原文' });
  const reads = await holdReads(page, d.page.id);
  reads.state.on = true;
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect(page.getByRole('alert')).toContainText('原文已经在别处改过');
  // Five times over: while the page is being read, a new translation is saved.
  for (let n = 1; n <= 5; n += 1) {
    await expect.poll(() => reads.held.length).toBe(n);
    await page.locator('#f-translation').fill(`第${n}稿`);
    await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`第${n}稿`);
    if (n === 5) reads.state.on = false;
    reads.held[n - 1]();
  }
  await page.waitForTimeout(600);
  await expect(page.locator('#f-translation')).toHaveValue('第5稿');
  await page.locator('#f-translation').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('第5稿！');
  expect(saves.every((status) => status === 200)).toBe(true);
  await page.unroute(`**/api/session/pages/${d.page.id}`);
});

test('定稿并指定语言 on a page deleted in another window: the sheet goes, the chapter is read again', async ({ page }) => {
  await practice(page);
  const d = await detail();
  await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^翻译/ }).click();
  await page.getByRole('menu', { name: '翻译' }).locator('[role^="menuitem"]').filter({ hasText: /^定稿并指定语言/ }).click();
  const sheet = page.getByRole('dialog', { name: '定稿并指定语言' });
  await expect(sheet).toBeVisible();
  await api('POST', `/api/session/pages/${d.page.id}/delete`);
  expect((await session()).pages).toEqual([]);
  await sheet.getByRole('button', { name: '定稿' }).click();
  await expect(sheet).toBeHidden();
  await expect(page.locator('.rail-page')).toHaveCount(0);
  await page.keyboard.press('F1');
  await expect(page.getByRole('dialog', { name: '操作指南与快捷键' })).toBeVisible();
  await page.keyboard.press('Escape');
});

/** Holds this page's saves of one field until released; returns the release. */
async function holdSaves(page: Page, field: 'source' | 'translation') {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op === 'update' && body.fields && field in body.fields) await held;
    await route.continue();
  });
  return () => release();
}

test('Ctrl+Enter on the canvas makes final the wording seen at the press, not one saved elsewhere meanwhile', async ({ page }) => {
  await practice(page);
  const [one] = (await detail()).bubbles;
  // The source is corrected, the field left for the canvas; that save is held up.
  const release = await holdSaves(page, 'source');
  await page.locator('#f-source').focus();
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await page.keyboard.press('Escape');
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Enter');
  // Meanwhile another window saves a new translation of the line.
  await updateLine((await detail()).page.id, one.id, { translation: '别处的新译文' });
  release();
  await expect.poll(async () => (await detail()).bubbles[0].source).toBe(`${one.source}！`);
  await page.waitForTimeout(600);
  const now = (await detail()).bubbles[0];
  expect(now.translation).toBe('别处的新译文');
  expect(now.state).not.toBe('confirmed');                     // never seen here: not made final
});

test('定稿并指定语言 cannot be cancelled once pressed: it waits for the save, then makes final what it showed', async ({ page }) => {
  await practice(page);
  const [one] = (await detail()).bubbles;
  const release = await holdSaves(page, 'translation');
  await page.keyboard.press('End');
  await page.keyboard.type('！');
  await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^翻译/ }).click();
  await page.getByRole('menu', { name: '翻译' }).locator('[role^="menuitem"]').filter({ hasText: /^定稿并指定语言/ }).click();
  const sheet = page.getByRole('dialog', { name: '定稿并指定语言' });
  await expect(sheet.locator('.ca-line')).toContainText(`${one.translation}！`);   // the typed wording, as seen
  await sheet.getByRole('button', { name: '定稿' }).click();
  await expect(sheet.getByRole('button', { name: '取消' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(sheet).toBeVisible();
  release();
  await expect(sheet).toBeHidden();
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  expect((await detail()).bubbles[0].translation).toBe(`${one.translation}！`);
});

/** Holds the answer to the first edit of this kind (``op``) this page sends until released. */
async function holdOp(page: Page, op: string) {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const state = { asked: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string };
    if (body.op !== op || ++state.asked > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  return { release: () => release(), state };
}
const holdConfirm = (page: Page) => holdOp(page, 'confirm');

test('a refused 定稿 answering after another line was chosen leaves that line chosen: Ctrl+Enter acts on it', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  const chosen = page.locator('.insp-list .ln[aria-selected="true"]');
  await updateLine(d.page.id, one.id, { source: '外部已保存的新原文' });
  const hold = await holdConfirm(page);
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Control+Enter');
  await expect.poll(() => hold.state.asked).toBe(1);
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  await page.locator('#f-translation').focus();
  hold.release();
  await expect(page.getByRole('alert')).toContainText('原文已经在别处改过');
  await page.waitForTimeout(600);
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');
  expect((await detail()).bubbles[0].state).not.toBe('confirmed');
  await page.unroute('**/api/session/pages/*/edit');
});

test('a 定稿 answering after another page was chosen makes its line final and leaves the view where it is', async ({ page }) => {
  await api('PUT', '/api/prefs', {
    theme: 'light', largeText: false, autoFind: false, tint: true, foldRoles: false,
    foldLettering: false, railOpen: true, inspectorOpen: true, reviewMode: 'anomalies',
  });
  await api('POST', '/api/projects/practice');
  const started = await api<{ id: string }>('POST', '/api/import/run', { paths: [path.join(RAW, '001.png')], intoCurrent: true });
  await job(started.id);
  const second = (await session()).pages[1].id;
  const made = await api<{ selected: number }>('POST', `/api/session/pages/${second}/edit`,
    { op: 'create', points: [[40, 40], [260, 40], [260, 150], [40, 150]] });
  await updateLine(second, made.selected, { source: '第二页的原文', translation: '第二页的译文' });
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  const [one] = (await detail()).bubbles;
  expect(one.state).toBe('machine');
  const chosen = page.locator('.insp-list .ln[aria-selected="true"]');
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').focus();
  const hold = await holdConfirm(page);
  await page.keyboard.press('Control+Enter');
  await expect.poll(() => hold.state.asked).toBe(1);
  // Page 2 and its line chosen meanwhile, the cursor in its translation.
  await page.locator('.rail-page').nth(1).click();
  await page.locator(`.insp-list .ln[data-id="${made.selected}"]`).click();
  await page.locator('#f-translation').focus();
  hold.release();
  await expect.poll(async () => (await detail()).bubbles.find((b) => b.id === one.id)?.state).toBe('confirmed');
  await page.waitForTimeout(600);
  await expect(chosen).toHaveAttribute('data-id', String(made.selected));
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail(1)).bubbles[0].state).toBe('confirmed');
  expect((await detail()).bubbles.filter((b) => b.state === 'confirmed').map((b) => b.id)).toEqual([one.id]);
  await page.unroute('**/api/session/pages/*/edit');
});

test('words typed into a line deleted in another window stay where they can be copied until given up', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  await api('POST', `/api/session/pages/${d.page.id}/edit`, { op: 'delete', ids: [one.id] });
  await page.locator('#f-translation').fill('只在这里打的新译文');
  const kept = page.getByRole('complementary', { name: '没能写入的文字' });
  await expect(kept.locator('.lw-text')).toHaveText('只在这里打的新译文');
  await expect(kept.locator('.lw-from')).toHaveText(`原第 1 页 · 对白 ${one.id}`);
  await page.waitForTimeout(8000);                             // long after any notice has gone
  await expect(kept.locator('.lw-text')).toHaveText('只在这里打的新译文');
  expect(await kept.locator('.lw-text').evaluate((el) => getComputedStyle(el).userSelect)).toBe('text');
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith('cw-lost-words:')).length)).toBe(1);
  // 放弃 asks once more on the same button; then they go.
  await kept.getByRole('button', { name: '放弃' }).click();
  await expect(kept).toBeVisible();
  await kept.getByRole('button', { name: '确定放弃' }).click();
  await expect(kept).toHaveCount(0);
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith('cw-lost-words:')).length)).toBe(0);
});

test('two saves of a line deleted elsewhere keep its last words once, not twice', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  // The first save of line 1 is held up before it reaches the service.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let first = true;
  await page.route('**/api/session/pages/*/edit', async (route) => {
    if (translationSave(route) && first) {
      first = false;
      await held;
    }
    await route.continue();
  });
  const field = page.locator('#f-translation');
  await field.fill('版本一');
  await page.waitForTimeout(700);                              // its save is out, and held
  await api('POST', `/api/session/pages/${d.page.id}/edit`, { op: 'delete', ids: [one.id] });
  await field.fill('版本二');
  await page.waitForTimeout(700);
  release();
  const kept = page.getByRole('complementary', { name: '没能写入的文字' });
  await expect(kept.locator('.lw-item')).toHaveCount(1);
  await page.waitForTimeout(800);
  await expect(kept.locator('.lw-item')).toHaveCount(1);
  await expect(kept.locator('.lw-text')).toHaveText('版本二');
  await page.unroute('**/api/session/pages/*/edit');
  await kept.getByRole('button', { name: '放弃' }).click();
  await kept.getByRole('button', { name: '确定放弃' }).click();
});

test('本页机器草稿全部定稿 answering after another line was chosen leaves it chosen: the hand-made line stays unconfirmed', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  // Line 1 rewritten by hand here (no longer a machine draft); line 2 stays one.
  await page.locator('#f-translation').fill('手改过的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('手改过的译文');
  expect((await detail()).bubbles[0].state).not.toBe('machine');
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  const hold = await holdOp(page, 'confirmPage');
  await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^校对/ }).click();
  await page.getByRole('menu', { name: '校对' }).locator('[role^="menuitem"]').filter({ hasText: /^本页机器草稿全部定稿/ }).click();
  await expect.poll(() => hold.state.asked).toBe(1);
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');   // written, answer held
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  await page.locator('#f-translation').focus();
  hold.release();
  await page.waitForTimeout(600);
  const chosen = page.locator('.insp-list .ln[aria-selected="true"]');
  await expect(chosen).toHaveAttribute('data-id', String(two.id));
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.keyboard.press('Control+Enter');
  await page.waitForTimeout(600);
  expect((await detail()).bubbles[0].state).not.toBe('confirmed');
  await page.unroute('**/api/session/pages/*/edit');
});

/** Holds the answer to the first ``method`` request to ``url`` (done by the service) until released. */
async function holdReply(page: Page, url: string, method = 'POST') {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const state = { asked: 0 };
  await page.route(url, async (route) => {
    if (route.request().method() !== method || ++state.asked > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  return { release: () => release(), state };
}

test('关闭当前工程 holds the editor still while the close is on its way: nothing can be typed into it', async ({ page }) => {
  await practice(page);
  const [one] = (await detail()).bubbles;
  const field = page.locator('#f-translation');
  const before = await field.inputValue();
  const hold = await holdReply(page, '**/api/session/close');
  await page.keyboard.press('Control+k');
  await page.keyboard.type('关闭当前工程');
  await page.keyboard.press('Enter');
  await expect.poll(() => hold.state.asked).toBe(1);             // closed, its answer on its way
  await expect(page.locator('.leave-hold')).toHaveCount(1);
  await expect(field).toHaveAttribute('readonly', '');
  await field.focus();
  await page.keyboard.type('关闭途中打的字');
  await expect(field).toHaveValue(before);
  hold.release();
  await expect(page.locator('.home')).toBeVisible();
  await expect(page.locator('.leave-hold')).toHaveCount(0);
  await page.unroute('**/api/session/close');
  expect(one.translation).toBe(before);
});

test('首页 while a save is on its way: the editor takes no other line or words until it has landed', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const state = { asked: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    if (!translationSave(route) || ++state.asked > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.locator('#f-translation').fill('第一句的新稿');
  await expect.poll(() => state.asked).toBe(1);                  // saved; the answer held
  await page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.leave-hold')).toHaveCount(1);
  // Line 2 cannot be chosen, nor anything typed, while the leaving waits.
  const box = (await page.locator(`.insp-list .ln[data-id="${two.id}"]`).boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(one.id));
  await expect(page.locator('#f-translation')).toHaveAttribute('readonly', '');
  release();
  await expect(page.locator('.home')).toBeVisible();
  await page.unroute('**/api/session/pages/*/edit');
  const after = await api<{ bubbles: { id: number; translation: string }[] }>('GET', `/api/session/pages/${d.page.id}`);
  expect(after.bubbles[0].translation).toBe('第一句的新稿');
  expect(after.bubbles[1].translation).toBe(two.translation);
});

test('an undo answering after another line was chosen leaves that line chosen, the cursor in it', async ({ page }) => {
  await practice(page);
  const [one, two] = (await detail()).bubbles;
  await page.keyboard.press('Control+Enter');                     // line 1 made final; on to line 2
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').focus();
  await page.keyboard.press('Escape');                            // back to the canvas
  const hold = await holdReply(page, '**/api/session/undo');
  await page.keyboard.press('Control+z');
  await expect.poll(() => hold.state.asked).toBe(1);
  await expect.poll(async () => (await detail()).bubbles[0].state).not.toBe('confirmed');   // undone, answer held
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  await page.locator('#f-translation').focus();
  hold.release();
  await page.waitForTimeout(700);
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(two.id));
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.unroute('**/api/session/undo');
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

/** 关闭当前工程 from the palette, its answer held: the close is under way. */
async function closingHeld(page: Page) {
  const hold = await holdReply(page, '**/api/session/close');
  await page.keyboard.press('Control+k');
  await page.keyboard.type('关闭当前工程');
  await page.keyboard.press('Enter');
  await expect.poll(() => hold.state.asked).toBe(1);
  await expect(page.locator('.leave-hold')).toHaveCount(1);
  return hold;
}

test('while the chapter is being closed Ctrl+K opens nothing, and no command opens a sheet', async ({ page }) => {
  await practice(page);
  const hold = await closingHeld(page);
  await page.keyboard.press('Control+k');
  await page.waitForTimeout(250);
  await expect(page.getByRole('dialog', { name: '命令面板' })).toHaveCount(0);
  await page.keyboard.press('Control+,');
  // A command on its way to the editor (as the palette sends one) opens no sheet either.
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('cw:editor', { detail: 'notes' })));
  await page.waitForTimeout(300);
  await expect(page.locator('.sheet:not(.busy)')).toHaveCount(0);
  await expect(page.getByRole('dialog', { name: '章节资料与人物关系' })).toHaveCount(0);
  await expect(page.locator('.st-head')).toHaveCount(0);
  hold.release();
  await expect(page.locator('.home')).toBeVisible();
  await expect(page.locator('.leave-hold')).toHaveCount(0);
  await page.unroute('**/api/session/close');
});

test('while the chapter is being closed the keyboard cannot reach it: no line chosen, nothing made final', async ({ page }) => {
  await practice(page);
  const [one] = (await detail()).bubbles;
  const edits: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && /\/api\/session\/pages\/\d+\/edit$/.test(request.url())) edits.push(request.url());
  });
  const hold = await closingHeld(page);
  const inWork = () => page.evaluate(() => !!document.activeElement?.closest('.titlebar, .app-body, .statusbar'));
  for (let n = 0; n < 6; n += 1) {
    await page.keyboard.press('Tab');
    expect(await inWork()).toBe(false);
  }
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('Control+Enter');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(300);
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(one.id));
  expect(edits).toEqual([]);
  hold.release();
  await expect(page.locator('.home')).toBeVisible();
  await page.unroute('**/api/session/close');
});

test('the same chapter opened again from the palette is edited in its new opening', async ({ page }) => {
  await api('POST', '/api/projects/practice');
  const file = (await session()).path;
  const stem = path.basename(file, '.comicproj');
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  const openFromPalette = async () => {
    await page.keyboard.press('Control+k');
    const palette = page.getByRole('dialog', { name: '命令面板' });
    await palette.getByRole('combobox').fill(stem);
    await palette.getByRole('option').filter({ has: page.locator('.truncate', { hasText: new RegExp(`^${stem.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`) }) }).first().click();
    await expect(palette).toHaveCount(0);
    await page.locator('.cv-page').waitFor();
  };
  await openFromPalette();
  const first = (await api<{ session: { openId: string } }>('GET', '/api/session/state')).session.openId;
  await api('POST', '/api/session/close');                       // another window closes it
  await openFromPalette();                                       // and it is opened again from here
  await expect.poll(async () => (await api<{ session: { openId: string } }>('GET', '/api/session/state')).session.openId)
    .not.toBe(first);
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').fill('重新打开后改的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('重新打开后改的译文');
  await expect(page.locator('.toast').filter({ hasText: '工程已经切换' })).toHaveCount(0);
});

test('large text switched twice while the first change is on its way: the last choice is the one kept', async ({ page }) => {
  await api('PUT', '/api/prefs', { largeText: false });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/prefs', async (route) => {
    if (route.request().method() !== 'PUT') return route.continue();
    if (++asked.n === 1) await held;
    await route.continue().catch(() => undefined);
  });
  await page.keyboard.press('Control+Shift+L');
  await expect.poll(() => asked.n).toBe(1);
  await page.keyboard.press('Control+Shift+L');
  await page.waitForTimeout(300);
  release();
  await expect.poll(() => asked.n).toBe(2);
  await page.waitForTimeout(500);
  expect((await api<{ prefs: { largeText: boolean } }>('GET', '/api/bootstrap')).prefs.largeText).toBe(false);
  await page.unroute('**/api/prefs');
});

/** A chapter opened from Ctrl+K's recent projects, by its file. */
async function openRecent(page: Page, file: string) {
  const stem = path.basename(file, '.comicproj');
  await page.keyboard.press('Control+k');
  const palette = page.getByRole('dialog', { name: '命令面板' });
  await palette.getByRole('combobox').fill(stem);
  const exact = new RegExp(`^${stem.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}$`);
  await palette.getByRole('option').filter({ has: page.locator('.truncate', { hasText: exact }) }).first().click();
  await expect(palette).toHaveCount(0);
  await expect(page.locator('.tb-crumb .here')).toHaveAttribute('title', file);
  await page.locator('.cv-page').waitFor();
}

test('a summary of the chapter left, answered after another was opened, never takes the window back to it', async ({ page }) => {
  await api('POST', '/api/projects/practice');
  const first = (await session()).path;
  await api('POST', '/api/projects/practice');
  const second = (await session()).path;
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/state', async (route) => {
    if (route.request().method() !== 'GET' || ++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await openRecent(page, first);
  await expect.poll(() => asked.n).toBeGreaterThan(0);          // its summary read, the answer held
  await openRecent(page, second);
  release();
  await page.waitForTimeout(600);
  await expect(page.locator('.tb-crumb .here')).toHaveAttribute('title', second);
  expect((await session()).path).toBe(second);
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').fill('第二章里改的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('第二章里改的译文');
  await page.unroute('**/api/session/state');
});

test('识别选区 with its words still being saved reads the line it was clicked on, whatever is chosen meanwhile', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  const typed = `${one.source}。`;
  await page.route('**/api/ocr/languages', (route) => route.fulfill({ json: { languages: [{ tag: 'ja', name: '日本語' }] } }));
  const read: string[] = [];
  await page.route('**/recognize', (route) => {
    read.push(route.request().url());
    return route.fulfill({ json: { text: '识别出的字', current: typed } });
  });
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op !== 'update' || !body.fields || !('source' in body.fields) || ++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.locator('#f-source').fill(typed);
  await page.getByRole('button', { name: '识别选区…' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  release();
  const language = page.getByRole('dialog', { name: '用 Windows 文字识别' });
  const result = page.getByRole('dialog', { name: '识别出的原文' });
  await expect(language.or(result)).toBeVisible();
  if (await language.isVisible()) await language.getByRole('button', { name: '识别', exact: true }).click();
  await expect(result).toBeVisible();
  expect(read).toHaveLength(1);
  expect(read[0]).toContain(`/bubbles/${one.id}/recognize`);
  await result.getByRole('button', { name: '替换原文' }).click();
  await expect(result).toBeHidden();
  await expect.poll(async () => (await detail()).bubbles[0].source).toBe('识别出的字');
  expect((await detail()).bubbles[1].source).toBe(two.source);
  await page.unroute('**/api/session/pages/*/edit');
  await page.unroute('**/recognize');
  await page.unroute('**/api/ocr/languages');
});

test('large text switched on in another window is not shown as on here, where the page is still painted without it', async ({ page }) => {
  await api('PUT', '/api/prefs', { largeText: false, theme: 'light' });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  const prefs = async () => (await api<{ prefs: { largeText: boolean; theme: string } }>('GET', '/api/bootstrap')).prefs;
  await api('PUT', '/api/prefs', { largeText: true });             // another window
  await page.keyboard.press('Control+Shift+T');                    // this one changes only the theme
  await expect.poll(async () => (await prefs()).theme).toBe('dark');
  await page.waitForTimeout(300);
  await page.keyboard.press('Control+Shift+L');                    // large text, as this page shows it: on
  await expect.poll(() => page.evaluate(() => document.documentElement.dataset.large)).toBe('true');
  await expect.poll(async () => (await prefs()).largeText).toBe(true);
  await api('PUT', '/api/prefs', { largeText: false, theme: 'light' });
});

test('a large-text change still waiting behind another when the page is reloaded is the one kept', async ({ page }) => {
  await api('PUT', '/api/prefs', { largeText: false });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/prefs', async (route) => {
    if (route.request().method() !== 'PUT' || ++asked.n > 1) return route.continue();
    const response = await route.fetch();                          // written; its answer held
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.keyboard.press('Control+Shift+L');
  await expect.poll(() => asked.n).toBe(1);
  await page.keyboard.press('Control+Shift+L');                    // waits behind the first
  await page.waitForTimeout(380);
  await page.reload();
  release();
  await expect.poll(async () => (await api<{ prefs: { largeText: boolean } }>('GET', '/api/bootstrap')).prefs.largeText).toBe(false);
  await page.unroute('**/api/prefs');
});

test('the chapter open when the page loaded, answered after another was opened here, never takes the window back to it', async ({ page }) => {
  await api('POST', '/api/projects/practice');
  const first = (await session()).path;
  await api('POST', '/api/projects/practice');
  const second = (await session()).path;
  await api('POST', '/api/projects/open', { path: first });          // open on the service as the page loads
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/bootstrap', async (route) => {
    if (++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await openWorkbench(page);
  await expect.poll(() => asked.n).toBe(1);
  await openRecent(page, second);
  release();
  await page.waitForTimeout(800);
  await expect(page.locator('.tb-crumb .here')).toHaveAttribute('title', second);
  expect((await session()).path).toBe(second);
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').fill('开页后打开的那章里改的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('开页后打开的那章里改的译文');
  await page.unroute('**/api/bootstrap');
});

test('a chapter summary read as the chapter opened, answered after a line was made final, leaves 撤销 usable', async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/state', async (route) => {
    if (route.request().method() !== 'GET' || ++asked.n > 1) return route.continue();
    const response = await route.fetch();                          // nothing to undo yet
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await practice(page);
  await expect.poll(() => asked.n).toBeGreaterThan(0);
  const undo = page.locator('.cap-history button').first();
  await page.locator('#f-translation').press('Control+Enter');
  await expect(undo).toBeEnabled();
  release();
  await page.waitForTimeout(800);
  await expect(undo).toBeEnabled();
  expect((await api<{ undo: { canUndo: boolean } }>('GET', '/api/session/state')).undo.canUndo).toBe(true);
  await page.unroute('**/api/session/state');
});

test('a large-text change sent before a reload and reaching the service after the reloaded page\'s own does not undo it', async ({ page }) => {
  await api('PUT', '/api/prefs', { largeText: false, theme: 'light' });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  const prefs = async () => (await api<{ prefs: { largeText: boolean; theme: string } }>('GET', '/api/bootstrap')).prefs;
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let first: Record<string, unknown> | null = null;
  const asked = { n: 0 };
  await page.route('**/api/prefs', async (route) => {
    if (route.request().method() !== 'PUT' || ++asked.n > 1) return route.continue();
    first = route.request().postDataJSON();                       // held on its way: not at the service yet
    await held;
    await route.abort().catch(() => undefined);
  });
  await page.keyboard.press('Control+Shift+L');                    // large text on: held before the service
  await expect.poll(() => asked.n).toBe(1);
  await page.keyboard.press('Control+Shift+T');                    // the theme, then large text off: both
  await page.keyboard.press('Control+Shift+L');                    // waiting behind it
  await page.reload();
  await page.locator('.app').waitFor();
  // Sent as the page went (the theme shows it arrived), large text off with it.
  await expect.poll(async () => (await prefs()).theme).toBe('dark');
  expect((await prefs()).largeText).toBe(false);
  release();
  // The first change, made before the others, reaching the service only now.
  expect(first).toMatchObject({ largeText: true });
  await api('PUT', '/api/prefs', first);
  expect((await prefs()).largeText).toBe(false);
  await page.unroute('**/api/prefs');
  await api('PUT', '/api/prefs', { largeText: false, theme: 'light' });
});

/** The start-up answer held: handled by ``then`` once released. */
async function holdBootstrap(page: Page, then: 'answer' | 'fail') {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/bootstrap', async (route) => {
    if (++asked.n > 1) return route.continue();
    const response = then === 'answer' ? await route.fetch() : null;
    await held;
    if (response) await route.fulfill({ response }).catch(() => undefined);
    else await route.abort('failed').catch(() => undefined);
  });
  return { asked, release: () => release() };
}

test('the start-up answer failing after another chapter was opened leaves that chapter open and editable', async ({ page }) => {
  await api('POST', '/api/projects/practice');
  const first = (await session()).path;
  await api('POST', '/api/projects/practice');
  const second = (await session()).path;
  await api('POST', '/api/projects/open', { path: first });
  const start = await holdBootstrap(page, 'fail');
  await openWorkbench(page);
  await expect.poll(() => start.asked.n).toBe(1);
  await openRecent(page, second);
  start.release();
  await expect(page.locator('.sb-message')).toContainText('没有读到工作台的启动信息');
  await expect(page.locator('.boot-error')).toHaveCount(0);
  await expect(page.locator('.tb-crumb .here')).toHaveAttribute('title', second);
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').fill('启动信息没读到时改的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('启动信息没读到时改的译文');
  await page.unroute('**/api/bootstrap');
});

test('the start-up answer coming after the shelf was chosen stays on the shelf, with the book being named', async ({ page }) => {
  await api('POST', '/api/projects/practice');                    // open on the service as the page loads
  const start = await holdBootstrap(page, 'answer');
  await openWorkbench(page);
  await expect.poll(() => start.asked.n).toBe(1);
  await page.getByRole('tab', { name: /作品书架/ }).click();
  await page.locator('.ledger-add').click();
  const sheet = page.getByRole('dialog', { name: '新建作品' });
  await sheet.locator('input').fill('启动时起的作品名');
  start.release();
  await page.waitForTimeout(800);
  await expect(page.locator('.cv-page')).toHaveCount(0);
  await expect(sheet.locator('input')).toHaveValue('启动时起的作品名');
  await sheet.getByRole('button', { name: '取消' }).click();
  await page.unroute('**/api/bootstrap');
});

test('a line whose translation was taken from another window by 改用这一版 is made final by Ctrl+Enter', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  const field = page.locator('#f-translation');
  await field.fill('');
  await field.blur();
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('');
  await updateLine(d.page.id, one.id, { translation: '另一个窗口写的译文' });   // another window
  await field.fill('这边的另一版');
  await field.blur();
  const take = page.getByRole('button', { name: '改用这一版' });
  await expect(take).toBeVisible();
  await take.click();
  await expect(field).toHaveValue('另一个窗口写的译文');
  await field.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  expect((await detail()).bubbles[0].translation).toBe('另一个窗口写的译文');
});

test('a large-text change the service kept a later one over is painted as the switch now shows', async ({ page }) => {
  await api('PUT', '/api/prefs', { largeText: false });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/prefs', async (route) => {
    if (route.request().method() !== 'PUT' || ++asked.n > 1) return route.continue();
    await held;                                                    // held before the service
    await route.continue().catch(() => undefined);
  });
  await page.keyboard.press('Control+Shift+L');                    // on here, made first
  await expect.poll(() => asked.n).toBe(1);
  await expect.poll(() => page.evaluate(() => document.documentElement.dataset.large)).toBe('true');
  // Another window turns it on and off again, later.
  await api('PUT', '/api/prefs', { largeText: true, stamp: Date.now() });
  await api('PUT', '/api/prefs', { largeText: false, stamp: Date.now() + 1 });
  release();
  await expect.poll(() => page.evaluate(() => document.documentElement.dataset.large)).not.toBe('true');
  expect((await api<{ prefs: { largeText: boolean } }>('GET', '/api/bootstrap')).prefs.largeText).toBe(false);
  await page.unroute('**/api/prefs');
});

test('a summary read for a chapter left, crossed by a change in the one opened since, says nothing there', async ({ page }) => {
  await api('POST', '/api/projects/practice');
  const first = (await session()).path;
  await api('POST', '/api/projects/practice');
  const second = (await session()).path;
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/state', async (route) => {
    if (route.request().method() !== 'GET' || ++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await openRecent(page, first);
  await expect.poll(() => asked.n).toBeGreaterThan(0);
  await openRecent(page, second);
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  await page.locator('#f-translation').fill('第二章里先改的译文');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe('第二章里先改的译文');
  release();
  await page.waitForTimeout(1000);
  await expect(page.locator('.toast', { hasText: '工程已经切换' })).toHaveCount(0);
  await expect(page.locator('.sb-message', { hasText: '工程已经切换' })).toHaveCount(0);
  await page.unroute('**/api/session/state');
});

test('a size step sent, then taken back before its answer, is saved as taken back', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  const size = async () => (await api<{ bubbles: { id: number; font: { size: number } }[] }>('GET', `/api/session/pages/${d.page.id}`))
    .bubbles.find((b) => b.id === one.id)!.font.size;
  const before = await size();
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op !== 'update' || !body.fields || !('fontSize' in body.fields) || ++asked.n > 1) return route.continue();
    const response = await route.fetch();                          // written; its answer held
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  const stepper = page.getByRole('group', { name: '字号' });
  await stepper.getByRole('button', { name: '字号增大' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await expect.poll(size).toBe(before + 1);
  await stepper.getByRole('button', { name: '字号减小' }).click();   // back to where it was
  await page.waitForTimeout(400);
  release();
  await expect.poll(size).toBe(before);
  await page.unroute('**/api/session/pages/*/edit');
});

test('改用这一版 after the other window changed the line back shows the line as saved now, and Ctrl+Enter makes it final', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one] = d.bubbles;
  const shown = one.translation;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  const field = page.locator('#f-translation');
  await expect(field).toHaveValue(shown);
  await updateLine(d.page.id, one.id, { translation: '另一个窗口改的译文' });   // another window, no request held
  await field.fill('这边写的第三种');
  await field.blur();
  const take = page.getByRole('button', { name: '改用这一版' });
  await expect(take).toBeVisible();
  await updateLine(d.page.id, one.id, { translation: shown });                    // and back again, before the choice
  await take.click();
  await expect(field).toHaveValue(shown);
  await expect(page.locator('.sb-message')).toContainText('这句在别处又改了一次');
  await field.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  expect((await detail()).bubbles[0].translation).toBe(shown);
});

test('Alt+↓ pressed, then a line chosen by hand at once: that line stays chosen and only it is made final', async ({ page }) => {
  await api('PUT', '/api/prefs', {
    theme: 'light', largeText: false, autoFind: false, tint: true, foldRoles: false,
    foldLettering: false, railOpen: true, inspectorOpen: true, reviewMode: 'anomalies',
  });
  await api('POST', '/api/projects/practice');
  const started = await api<{ id: string }>('POST', '/api/import/run', { paths: [path.join(RAW, '001.png')], intoCurrent: true });
  await job(started.id);
  const pageTwo = (await session()).pages[1].id;
  const made = await api<{ selected: number }>('POST', `/api/session/pages/${pageTwo}/edit`,
    { op: 'create', points: [[40, 40], [260, 40], [260, 150], [40, 150]] });
  await updateLine(pageTwo, made.selected, { source: '第二页的原文', translation: '第二页的译文' });
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  const d = await detail();
  const [first, second] = d.bubbles;
  const next = (await detail(1)).bubbles[0];                                      // the first line of page 2
  await page.locator(`.insp-list .ln[data-id="${first.id}"]`).click();
  const field = page.locator('#f-translation');
  await field.fill('先改第一句');
  await field.press('Alt+ArrowDown');
  await page.locator(`.insp-list .ln[data-id="${second.id}"]`).click();           // no request held: just quick
  await page.waitForTimeout(800);
  await expect(page.locator(`.insp-list .ln[data-id="${second.id}"]`)).toHaveAttribute('aria-selected', 'true');
  await page.locator('#f-translation').press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles.find((b) => b.id === second.id)!.state).toBe('confirmed');
  expect((await detail()).bubbles.find((b) => b.id === first.id)!.translation).toBe('先改第一句');
  expect((await detail(1)).bubbles[0].state).toBe(next.state);
});
