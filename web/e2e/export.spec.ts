// Phase 3c — 导出整章 against the real service: Ctrl+Alt+E opens the nine formats as a 3×3
// plan-picker under the dialog's three headings, the download-ring folds and follows the pages
// (in 0ms when started from the keyboard), a chapter file asks before it is replaced, Ctrl+Shift+E
// exports the pages at once, EPUB asks the reading direction, the destination can move, one page
// goes through its own save dialog, and 整章校对's 导出整章… opens the sheet. Screens go to shots/.
import { expect, test, type Page } from '@playwright/test';
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, openWorkbench, updateLine } from './helpers';

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), 'shots');
const ELSEWHERE = path.join(DATA, '交付 e2e');

interface State { session: { path: string; name: string; pages: { id: number }[]; workflow: { exportUpToDate: boolean } } }
interface Detail { page: { id: number }; bubbles: { id: number; state: string; source: string; translation: string }[] }

/** The practice chapter, both speakers named and every line final: nothing left but exporting. */
async function practice(page: Page, theme: 'light' | 'dark') {
  await api('PUT', '/api/prefs', { theme, largeText: false, autoFind: false, autoContinue: false, tint: true, railOpen: true, inspectorOpen: true });
  await api('POST', '/api/projects/practice');
  const s = await api<State>('GET', '/api/session/state');
  const d = await api<Detail>('GET', `/api/session/pages/${s.session.pages[0].id}`);
  for (const b of d.bubbles) {
    await updateLine(d.page.id, b.id, { speaker: '阿明', listener: '小林' });
  }
  const drafts = await api<Detail>('GET', `/api/session/pages/${d.page.id}`);
  const machine = drafts.bubbles.filter((b) => b.state === 'machine' && b.translation.trim());
  const shown = Object.fromEntries(machine.map((b) => [String(b.id), b.translation]));
  const sources = Object.fromEntries(machine.map((b) => [String(b.id), b.source]));
  await api('POST', `/api/session/pages/${d.page.id}/edit`, { op: 'confirmPage', id: d.bubbles[0].id, drafts: shown, sources });
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  const project = s.session.path;
  const stem = path.basename(project, '.comicproj');
  return { stem, folder: path.join(path.dirname(project), `${stem} 导出`) };
}

const recordMoves = (page: Page) => page.evaluate(() => {
  const w = window as unknown as { __moves?: string[] };
  if (!w.__moves) {
    w.__moves = [];
    const note = (e: Event) => w.__moves!.push(`${(e as TransitionEvent).propertyName}@${(e.target as Element).getAttribute('class')}`);
    document.addEventListener('transitionstart', note, true);
    document.addEventListener('animationstart', note, true);
  }
  w.__moves.length = 0;
});
const recordedMoves = (page: Page) => page.evaluate(() => (window as unknown as { __moves: string[] }).__moves.slice());
const ringMoves = (moves: string[]) => moves.filter((m) => /@(btn btn-primary dl|dl-|track|bar)/.test(m));

/** 打开文件夹 / 打开位置 ask the service to open Explorer: caught here, so nothing opens. */
async function catchReveal(page: Page) {
  const opened: string[] = [];
  await page.route('**/api/reveal', async (route) => {
    opened.push(JSON.parse(route.request().postData() ?? '{}').path);
    await route.fulfill({ json: { ok: true } });
  });
  return opened;
}

test.describe.configure({ mode: 'serial' });

const before = new Set(readdirSync(path.join(DATA, 'projects')));

test.afterAll(async () => {
  await api('POST', '/api/session/close');
  for (const name of readdirSync(path.join(DATA, 'projects'))) {
    if (!before.has(name) && name.startsWith('初次练习')) rmSync(path.join(DATA, 'projects', name), { force: true, recursive: true });
  }
  rmSync(ELSEWHERE, { force: true, recursive: true });
  await api('PUT', '/api/prefs', { theme: 'light', autoFind: true });
});

test('Ctrl+Alt+E: nine formats in three rows; the ring follows the pages; a chapter file asks before it is replaced', async ({ page }) => {
  const { stem, folder } = await practice(page, 'light');
  const opened = await catchReveal(page);
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  await expect(sheet).toBeVisible();
  await expect(sheet).toContainText(/共 1 页\s+·\s+按当前版本和页序/);
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await expect(cards.locator('b')).toHaveText(['PNG', 'JPEG', 'WebP', 'CBZ', 'PDF', 'EPUB', 'PSD', 'JSON', 'TXT']);
  await expect(sheet.locator('.ex-groups span')).toHaveText(['成品图片', '阅读分享', '继续编辑']);
  await expect(cards.first()).toHaveAttribute('aria-checked', 'true');
  await expect(cards.first()).toBeFocused();
  await expect(sheet.locator('.ex-desc')).toHaveText('保留清晰线条和透明背景，适合交稿或继续处理。');
  await expect(sheet.locator('.ex-path')).toHaveAttribute('title', folder);
  await expect(sheet.locator('.ex-note')).toHaveText(/每页一份\s+·\s+1 个文件/);
  await expect(sheet.locator('.dl')).toHaveAccessibleName('导出 PNG');
  await page.screenshot({ path: path.join(SHOTS, '23-export-light.png') });

  // From the keyboard the frame is on the next card at once; JPEG goes to its own folder.
  await page.keyboard.press('ArrowRight');
  await expect(cards.nth(1)).toHaveAttribute('aria-checked', 'true');
  await expect(sheet.locator('.plans')).toHaveAttribute('data-instant', '');
  await expect(sheet.locator('.ex-path')).toHaveAttribute('title', path.join(folder, 'JPEG'));
  await expect(sheet.locator('.ex-desc')).toHaveText('用白色填充透明区域，适合快速分享。');

  // PDF with the mouse: the button folds round the ring, draws its check, the file is there.
  await cards.nth(4).click();
  await expect(sheet.locator('.ex-note')).toHaveText('整章合并为 1 个文件');
  await recordMoves(page);
  await sheet.locator('.dl').click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  await expect(sheet.locator('.ex-note')).toHaveText(`已导出到「${stem} 导出」：${stem}.pdf`);
  expect(ringMoves(await recordedMoves(page)).length).toBeGreaterThan(0);
  expect(existsSync(path.join(folder, `${stem}.pdf`))).toBe(true);
  await sheet.getByRole('button', { name: '打开文件夹' }).click();
  expect(opened).toEqual([folder]);

  // CBZ from the keyboard: Enter exports it, and nothing on the button moves (0ms).
  await cards.nth(4).focus();
  await page.keyboard.press('ArrowLeft');
  await expect(cards.nth(3)).toHaveAttribute('aria-checked', 'true');
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'idle');
  await page.waitForTimeout(600);
  await recordMoves(page);
  await page.keyboard.press('Enter');
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  await expect(sheet.locator('.ex-note')).toHaveText(`已导出到「${stem} 导出」：${stem}.cbz`);
  await page.waitForTimeout(400);
  expect(ringMoves(await recordedMoves(page))).toEqual([]);

  // Again: the book is there, so it asks first. Esc keeps it; 替换 writes it anew.
  await cards.nth(3).focus();
  await page.keyboard.press('Enter');
  const ask = sheet.getByRole('alertdialog', { name: '替换导出文件' });
  await expect(ask).toContainText(`「${stem}.cbz」已经存在，要替换它吗？`);
  await page.keyboard.press('Escape');
  await expect(ask).toHaveCount(0);
  await expect(sheet).toBeVisible();
  // Another program rewrites the book while the question is open: 替换 keeps that one and asks anew.
  await cards.nth(3).focus();
  await page.keyboard.press('Enter');
  await expect(ask).toBeVisible();
  const book = path.join(folder, `${stem}.cbz`);
  writeFileSync(book, 'rewritten by another program, a different length');
  await ask.getByRole('button', { name: '替换' }).click();
  await expect(ask).toContainText(`「${stem}.cbz」在询问之后又被改过，没有替换。要替换现在这份吗？`);
  expect(readFileSync(book, 'utf8')).toBe('rewritten by another program, a different length');
  await ask.getByRole('button', { name: '替换' }).click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  expect(readFileSync(book).subarray(0, 2).toString()).toBe('PK');

  // A question overtaken by another format before it was ready is dropped: 替换 answers only the
  // question shown, about the format chosen now, and never the earlier one.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/export/plan**', async (route) => {
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await cards.nth(3).focus();
  await page.keyboard.press('Enter');                       // the CBZ is there: a question on its way
  await page.keyboard.press('Enter');                       // pressed twice: still one question
  await page.keyboard.press('ArrowRight');                  // PDF chosen before it arrives
  await expect(cards.nth(4)).toHaveAttribute('aria-checked', 'true');
  release();
  await page.unroute('**/api/export/plan**');
  await page.waitForTimeout(400);
  await expect(ask).toHaveCount(0);
  const pdf = path.join(folder, `${stem}.pdf`);
  const [cbzAt, pdfAt] = [statSync(book).mtimeMs, statSync(pdf).mtimeMs];
  await page.keyboard.press('Enter');
  await expect(ask).toContainText(`「${stem}.pdf」已经存在，要替换它吗？`);
  await ask.getByRole('button', { name: '替换' }).click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  expect(statSync(book).mtimeMs).toBe(cbzAt);
  expect(statSync(pdf).mtimeMs).not.toBe(pdfAt);

  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await expect(page.locator('.sb-message')).toHaveText(`已导出到「${stem} 导出」：${stem}.pdf`);
  await expect(page.locator('.sb-offer')).toHaveText('打开文件夹');
});

test('a plan for a folder left behind never shows up: the question names, and 替换 writes, the folder chosen', async ({ page }) => {
  const { stem } = await practice(page, 'light');
  const [a, b] = [path.join(DATA, '导出 e2e A'), path.join(DATA, '导出 e2e B')];
  for (const [dir, text] of [[a, 'book A'], [b, 'book B']]) {
    rmSync(dir, { force: true, recursive: true });
    mkdirSync(dir, { recursive: true });
    writeFileSync(path.join(dir, `${stem}.cbz`), text);
  }
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(3).click();
  // A's plan is held up on its way; B is chosen and shown meanwhile.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/export/plan**', async (route) => {
    const response = await route.fetch();
    if (decodeURIComponent(route.request().url()).includes('导出 e2e A')) await held;
    await route.fulfill({ response });
  });
  page.once('dialog', (dialog) => void dialog.accept(a));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  page.once('dialog', (dialog) => void dialog.accept(b));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  const shown = sheet.locator('.ex-dest .ex-path');
  await expect(shown).toHaveAttribute('title', path.join(b, `${stem}.cbz`));
  await sheet.locator('.dl').click();
  const ask = sheet.getByRole('alertdialog', { name: '替换导出文件' });
  // The whole path, readable without hovering: the folders that tell A from B included.
  await expect(ask.locator('.ex-ask-path')).toHaveText(path.join(b, `${stem}.cbz`));
  // A's answer arrives late: nothing it says is shown, and 替换 still means B.
  release();
  await page.waitForTimeout(400);
  await expect(shown).toHaveAttribute('title', path.join(b, `${stem}.cbz`));
  await ask.getByRole('button', { name: '替换' }).click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  expect(readFileSync(path.join(a, `${stem}.cbz`), 'utf8')).toBe('book A');
  expect(readFileSync(path.join(b, `${stem}.cbz`)).subarray(0, 2).toString()).toBe('PK');
  await page.unroute('**/api/export/plan**');
  await page.keyboard.press('Escape');
  for (const dir of [a, b]) rmSync(dir, { force: true, recursive: true });
});

test('while an export is under way its format stays chosen, and what is said afterwards is about it', async ({ page }) => {
  const { stem, folder } = await practice(page, 'light');
  rmSync(folder, { force: true, recursive: true });
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(3).click();                                   // CBZ
  await expect(sheet.locator('.dl')).toHaveAccessibleName('导出 CBZ');
  // Its start is held up; meanwhile PDF is clicked.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/export/start', async (route) => {
    await held;
    await route.continue();
  });
  await sheet.locator('.dl').click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'loading');
  await cards.nth(4).click({ force: true });
  await expect(cards.nth(3)).toHaveAttribute('aria-checked', 'true');
  await expect(cards.nth(4)).toHaveAttribute('aria-checked', 'false');
  await expect(sheet.locator('.ex-dest .ex-path')).toHaveAttribute('title', path.join(folder, `${stem}.cbz`));
  release();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  await expect(sheet.locator('.dl')).toHaveAccessibleName('CBZ 已导出，再按一次重新导出');
  expect(existsSync(path.join(folder, `${stem}.cbz`))).toBe(true);
  expect(existsSync(path.join(folder, `${stem}.pdf`))).toBe(false);
  await page.unroute('**/api/export/start');
  await page.keyboard.press('Escape');
});

test('取消 while the replace check is on its way: nothing is exported, even once the file went away', async ({ page }) => {
  const { stem, folder } = await practice(page, 'light');
  const cbz = path.join(folder, `${stem}.cbz`);
  rmSync(folder, { force: true, recursive: true });
  mkdirSync(folder, { recursive: true });
  writeFileSync(cbz, 'old');
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(3).click();
  await expect(sheet.locator('.ex-dest .ex-path')).toHaveAttribute('title', cbz);
  // The check 导出 makes for the file already there is held up; the sheet is closed meanwhile.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/export/plan**', async (route) => {
    await held;
    await route.continue();
  });
  const starts: string[] = [];
  page.on('request', (request) => { if (request.url().includes('/api/export/start')) starts.push(request.url()); });
  await sheet.locator('.dl').click();
  await sheet.getByRole('button', { name: '取消', exact: true }).click();
  await expect(sheet).toBeHidden();
  rmSync(cbz);                                                 // another program takes the file away
  release();
  await page.waitForTimeout(800);
  expect(starts).toEqual([]);
  expect(existsSync(cbz)).toBe(false);
  await page.unroute('**/api/export/plan**');
});

test('改回工程旁的… lets go of what was said about the folder left: done, and the question about a file there', async ({ page }) => {
  const { stem } = await practice(page, 'light');
  const away = path.join(DATA, '导出 e2e C');
  rmSync(away, { force: true, recursive: true });
  mkdirSync(away, { recursive: true });
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(3).click();
  page.once('dialog', (dialog) => void dialog.accept(away));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  await expect(sheet.locator('.ex-dest .ex-path')).toHaveAttribute('title', path.join(away, `${stem}.cbz`));
  await sheet.locator('.dl').click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  await sheet.getByRole('button', { name: /改回工程旁的/ }).click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'idle');
  await expect(sheet.locator('.dl')).toHaveAccessibleName('导出 CBZ');
  await expect(sheet.getByRole('button', { name: '打开文件夹' })).toHaveCount(0);
  // Back to the other folder, where the file now is: the question about it goes with the folder.
  page.once('dialog', (dialog) => void dialog.accept(away));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  await expect(sheet.locator('.ex-dest .ex-path')).toHaveAttribute('title', path.join(away, `${stem}.cbz`));
  await sheet.locator('.dl').click();
  const ask = sheet.getByRole('alertdialog', { name: '替换导出文件' });
  await expect(ask).toBeVisible();
  await sheet.getByRole('button', { name: /改回工程旁的/ }).click();
  await expect(ask).toHaveCount(0);
  await expect(sheet.locator('.dl')).toHaveAccessibleName('导出 CBZ');
  await page.keyboard.press('Escape');
  rmSync(away, { force: true, recursive: true });
});

test('a plan asked for by an export sheet closed since never closes the one opened after it', async ({ page }) => {
  await practice(page, 'light');
  // The first sheet's plan is held up, then fails; that sheet is closed before it does.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let first = true;
  await page.route('**/api/export/plan**', async (route) => {
    if (!first) return route.continue();
    first = false;
    await held;
    await route.abort('connectionreset').catch(() => undefined);
  });
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  await expect(sheet).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(3).click();
  await expect(cards.nth(3)).toHaveAttribute('aria-checked', 'true');
  release();
  await page.waitForTimeout(800);
  await expect(sheet).toHaveCount(1);
  await expect(cards.nth(3)).toHaveAttribute('aria-checked', 'true');
  await page.unroute('**/api/export/plan**');
  await page.keyboard.press('Escape');
});

test('翻页方向 changed while the replace check is on its way: that export is given up, the next goes as shown', async ({ page }) => {
  const { stem, folder } = await practice(page, 'light');
  const epub = path.join(folder, `${stem}.epub`);
  rmSync(folder, { force: true, recursive: true });
  mkdirSync(folder, { recursive: true });
  writeFileSync(epub, 'old');
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(5).click();
  await expect(sheet.locator('.ex-dest .ex-path')).toHaveAttribute('title', epub);
  // The check 导出 makes for the file already there is held up.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let checks = 0;
  await page.route('**/api/export/plan**', async (route) => {
    checks += 1;
    if (checks === 1) await held;
    await route.continue();
  });
  const starts: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/export/start')) starts.push((request.postDataJSON() as { direction: string }).direction);
  });
  await sheet.locator('.dl').click();
  await expect.poll(() => checks).toBe(1);
  rmSync(epub);                                                // another program takes the file away
  await sheet.getByLabel('翻页方向').selectOption('ltr');
  release();
  await page.waitForTimeout(800);
  expect(starts).toEqual([]);                                  // the export asked for with 自动 is given up
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'idle');
  await sheet.locator('.dl').click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  expect(starts).toEqual(['ltr']);
  await page.unroute('**/api/export/plan**');
  await page.keyboard.press('Escape');
});

test('Ctrl+Shift+E exports the pages at once; EPUB reading direction; elsewhere; one page; from 整章校对 (night)', async ({ page }) => {
  const { stem, folder } = await practice(page, 'dark');
  const opened = await catchReveal(page);
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Shift+E');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  await expect(sheet.locator('.ex-note')).toHaveText(`已导出 1 页到「${stem} 导出」。`);
  expect(readdirSync(folder).filter((n) => n.endsWith('.png'))).toHaveLength(1);
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(SHOTS, '24-export-done-dark.png') });

  // The whole chapter is out and matches: 导出 lights, the capsule offers the folder.
  expect((await api<State>('GET', '/api/session/state')).session.workflow.exportUpToDate).toBe(true);
  await expect(page.locator('.cap-main')).toContainText('打开文件夹');

  // EPUB asks the reading direction; the destination moves and comes back.
  const cards = sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio');
  await cards.nth(5).click();
  const direction = sheet.getByLabel('翻页方向');
  await expect(direction.locator('option')).toHaveText(['翻页方向 · 根据原文自动判断', '从右向左翻页', '从左向右翻页']);
  page.once('dialog', (dialog) => void dialog.accept(ELSEWHERE));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  await expect(sheet.locator('.ex-path')).toHaveAttribute('title', path.join(ELSEWHERE, `${stem}.epub`));
  await direction.selectOption('ltr');
  await sheet.locator('.dl').click();
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  expect(existsSync(path.join(ELSEWHERE, `${stem}.epub`))).toBe(true);
  await sheet.getByRole('button', { name: /改回工程旁的/ }).click();
  await expect(sheet.locator('.ex-path')).toHaveAttribute('title', path.join(folder, `${stem}.epub`));

  // One page through its own save dialog (the browser preview asks for the path).
  page.once('dialog', (dialog) => {
    expect(dialog.defaultValue()).toMatch(/-译文\.png$/);
    void dialog.accept(path.join(ELSEWHERE, '一页.webp'));
  });
  await sheet.getByRole('button', { name: /当前页图片/ }).click();
  await expect(sheet).toHaveCount(0);
  await expect(page.locator('.sb-message')).toHaveText(`已导出到 ${path.join(ELSEWHERE, '一页.webp')}`);
  expect(existsSync(path.join(ELSEWHERE, '一页.webp'))).toBe(true);
  await page.locator('.sb-offer').click();
  expect(opened).toEqual([path.join(ELSEWHERE, '一页.webp')]);

  // 整章校对's 导出整章… leaves the room for this sheet.
  await page.locator('.v-index button', { hasText: '檢査' }).click();
  const room = page.getByRole('dialog', { name: '整章校对' });
  await expect(room).toBeVisible();
  await room.getByRole('button', { name: '导出整章…' }).click();
  await expect(room).toHaveCount(0);
  await expect(sheet).toBeVisible();
  await expect(page.locator('.v-index button', { hasText: '頁次' })).toHaveAttribute('aria-current', 'true');
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
});

test('an export waits for the typed change to be saved, and stops at one changed in another window', async ({ page }) => {
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoFind: false, autoContinue: false, tint: true, railOpen: true, inspectorOpen: true });
  await api('POST', '/api/session/close');
  await openWorkbench(page);
  await page.getByRole('button', { name: '试用示例' }).first().click();
  await page.locator('.cv-page').waitFor();
  const field = page.locator('#f-translation');
  await expect(field).toBeFocused();
  const s = await api<State>('GET', '/api/session/state');
  const pageId = s.session.pages[0].id;
  const [one] = (await api<Detail>('GET', `/api/session/pages/${pageId}`)).bubbles;
  const order: string[] = [];
  page.on('request', (request) => {
    if (/\/api\/export\/(suggest|exists|file)/.test(request.url())) order.push(new URL(request.url()).pathname);
  });
  // The save of what is typed is held back; 导出当前页 is chosen meanwhile.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op === 'update' && body.fields && 'translation' in body.fields) {
      order.push('save');
      await held;
    }
    await route.continue();
  });
  await field.press('End');
  await field.pressSequentially('！');
  const target = path.join(ELSEWHERE, '等保存.png');
  page.once('dialog', (dialog) => void dialog.accept(target));
  const flow = page.getByRole('group', { name: /章节流程/ });
  await flow.getByRole('button', { name: /^导出/ }).click();
  await page.getByRole('menu', { name: '导出' }).locator('[role^="menuitem"]').filter({ hasText: /^导出当前页/ }).click();
  await page.waitForTimeout(800);
  expect(order).toEqual(['save']);                 // nothing about the export left while the save was out
  release();
  await expect(page.locator('.sb-message')).toHaveText(`已导出到 ${target}`);
  expect(order).toEqual(['save', '/api/export/suggest', '/api/export/exists', '/api/export/file']);
  expect((await api<Detail>('GET', `/api/session/pages/${pageId}`)).bubbles[0].translation).toBe(`${one.translation}！`);
  await page.unroute('**/api/session/pages/*/edit');

  // Another window rewrites the line; what is typed here waits for the choice: no export.
  await updateLine(pageId, one.id, { translation: 'OTHER NEW' });
  await field.focus();
  await field.press('End');
  await field.pressSequentially('？');
  await expect(page.locator('.conflict-note')).toBeVisible();
  order.length = 0;
  await flow.getByRole('button', { name: /^导出/ }).click();
  await page.getByRole('menu', { name: '导出' }).locator('[role^="menuitem"]').filter({ hasText: /^导出当前页/ }).click();
  await expect(page.locator('.sb-message')).toContainText('还有对白的修改没有保存成功，没有导出');
  expect(order).toEqual([]);
  await expect(page.locator('.conflict-note')).toBeVisible();
  await page.locator('.conflict-note').getByRole('button', { name: '改用这一版' }).click();
  await expect(field).toHaveValue('OTHER NEW');
});

test('pages exported beside a page changed by hand go to a folder of their own: that is the one shown and opened', async ({ page }) => {
  const { folder } = await practice(page, 'light');
  const opened = await catchReveal(page);
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Shift+E');
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  // The exported page is touched up by hand: the next export leaves it alone.
  const [png] = readdirSync(folder).filter((n) => n.endsWith('.png'));
  writeFileSync(path.join(folder, png), Buffer.concat([readFileSync(path.join(folder, png)), Buffer.from('touched up')]));
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Shift+E');
  await expect(sheet.locator('.dl')).toHaveAttribute('data-state', 'done');
  const fresh = path.join(folder, '最新 PNG');
  expect(readdirSync(fresh).filter((n) => n.endsWith('.png'))).toHaveLength(1);
  await expect(sheet.locator('.ex-dest .ex-path')).toHaveAttribute('title', fresh);
  await sheet.getByRole('button', { name: '打开文件夹' }).click();
  expect(opened.at(-1)).toBe(fresh);
  await page.unroute('**/api/reveal');
  await page.keyboard.press('Escape');
});

test('another folder chosen while its plan is on its way shows that folder, not the last one; one not had is asked again', async ({ page }) => {
  const { stem } = await practice(page, 'light');
  const away = path.join(DATA, '导出 e2e D');
  rmSync(away, { force: true, recursive: true });
  mkdirSync(away, { recursive: true });
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Alt+e');
  const sheet = page.getByRole('dialog', { name: '导出整章' });
  await sheet.getByRole('radiogroup', { name: '导出格式' }).getByRole('radio').nth(3).click();
  const where = sheet.locator('.ex-dest .ex-path');
  const label = sheet.locator('.ex-dest .field-label');
  await expect(where).toHaveAttribute('title', /\.cbz$/);
  // The other folder's plan: the first ask gets no answer at all, the next is held up.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/export/plan**', async (route) => {
    if (!route.request().url().includes('folder=')) return route.continue();
    asked.n += 1;
    if (asked.n === 1) return route.abort('failed');
    if (asked.n === 2) await held;
    await route.continue().catch(() => undefined);
  });
  page.once('dialog', (dialog) => void dialog.accept(away));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await expect(label).toHaveText('未能核对');
  await expect(where).toHaveAttribute('title', away);
  // The same folder chosen again: asked again — shown as being checked, nothing to copy meanwhile.
  page.once('dialog', (dialog) => void dialog.accept(away));
  await sheet.getByRole('button', { name: '更改位置…' }).click();
  await expect.poll(() => asked.n).toBe(2);
  await expect(label).toHaveText('正在核对');
  await expect(where).toHaveAttribute('title', away);
  await expect(sheet.getByRole('button', { name: '复制路径' })).toBeDisabled();
  release();
  await expect(where).toHaveAttribute('title', path.join(away, `${stem}.cbz`));
  await expect(label).toHaveText('保存到');
  await page.unroute('**/api/export/plan**');
  await page.keyboard.press('Escape');
  rmSync(away, { force: true, recursive: true });
});
