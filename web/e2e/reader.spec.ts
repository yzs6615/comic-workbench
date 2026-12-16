// Phase 4a — 作品书架与双语阅读器 against the real service: a book is made and managed on the shelf
// (natural order, move, read marks, taking things off, relinking a moved file), and read: pages
// turn from the keyboard in 0ms, Space and a held press show the original, Ctrl+←/→ change
// chapter, continuous reading keeps its place and bookmarks, and a bubble is corrected in place.
// Chapters are copies made for this file, so other specs see their own samples untouched.
import { expect, test, type Page } from '@playwright/test';
import { copyFileSync, existsSync, mkdirSync, renameSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, apiResponse, imagesSettled, openWorkbench } from './helpers';

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), 'shots');
const PROJECTS = path.join(DATA, 'projects');
const READ = path.join(PROJECTS, 'e2e 试读');
const TITLE = '灯下的试读';
const CHAPTERS = [
  ['排练场（校对稿）.comicproj', '第1话 排练场.comicproj'],
  ['第42话 雨夜的约定.comicproj', '第2话 雨夜的约定.comicproj'],
  ['排练场的两句对白.comicproj', '第10话 两句对白.comicproj'],
];
const chapterPath = (n: number) => path.join(READ, CHAPTERS[n][1]);

interface Shelf { books: { id: number; title: string; chapters: { id: number; title: string; path: string }[] }[] }

let bookId = 0;

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  rmSync(READ, { force: true, recursive: true });
  mkdirSync(READ, { recursive: true });
  for (const [from, to] of CHAPTERS) copyFileSync(path.join(PROJECTS, from), path.join(READ, to));
  bookId = (await api<{ id: number }>('POST', '/api/shelf/books', { title: TITLE })).id;
  // Given out of order: the shelf files them as 1, 2, 10.
  await api('POST', `/api/shelf/books/${bookId}/chapters`, { paths: [chapterPath(2), chapterPath(0), chapterPath(1)] });
});

test.afterAll(async () => {
  await api('POST', '/api/reader/close?all=1');
  const shelf = await api<Shelf>('GET', '/api/shelf');
  for (const book of shelf.books) {
    if (book.title === TITLE || book.title === 'e2e 新书') await api('DELETE', `/api/shelf/books/${book.id}`);
  }
  rmSync(READ, { force: true, recursive: true });
  await api('PUT', '/api/prefs', { theme: 'light' });
});

async function shoot(page: Page, name: string) {
  await imagesSettled(page);
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) });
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

async function shelfTab(page: Page, theme: 'light' | 'dark') {
  await api('PUT', '/api/prefs', { theme, largeText: false });
  await openWorkbench(page);
  await page.getByRole('tab', { name: /作品书架/ }).click();
  return page.locator('.row.book', { hasText: TITLE });
}

const odometer = (page: Page) => page.locator('.cap-jump');
/** The reader opening the page shows (its images name it in ?r=), for asking the service as it does. */
const reading = async (page: Page) =>
  ({ 'X-Reading-Id': new URL((await page.locator('.rd-lettered').first().getAttribute('src'))!, 'http://x').searchParams.get('r') ?? '' });
const status = (page: Page) => page.locator('.statusbar');

test('书架: a new book takes chapters in natural order; they move, get read marks and come off the shelf', async ({ page }) => {
  await shelfTab(page, 'light');
  await page.getByRole('button', { name: '新建作品…' }).click();
  const sheet = page.getByRole('dialog', { name: '新建作品' });
  await sheet.getByRole('textbox').fill('e2e 新书');
  await sheet.getByRole('textbox').press('Enter');
  const book = page.locator('.row.book', { hasText: 'e2e 新书' });
  await expect(book).toContainText('还没有章节');
  await expect(book.locator('.ch-empty')).toContainText('加入已有的章节工程，即可开始阅读。');

  // 加入章节…: the desktop shell shows the file dialog; the browser asks for the paths.
  page.once('dialog', (dialog) => void dialog.accept([chapterPath(2), chapterPath(1), chapterPath(0)].join(';')));
  await book.locator('.row-actions').getByRole('button', { name: '加入章节…' }).click();
  await expect(status(page)).toContainText('已把 3 章加入《e2e 新书》。');
  await expect(book.locator('.ch-title')).toHaveText(['第1话 排练场', '第2话 雨夜的约定', '第10话 两句对白']);

  await book.locator('.chapters li').first().hover();
  await book.getByRole('button', { name: '管理章节《第1话 排练场》' }).click();
  await page.getByRole('menuitem', { name: '下移一章' }).click();
  await expect(book.locator('.ch-title')).toHaveText(['第2话 雨夜的约定', '第1话 排练场', '第10话 两句对白']);

  await book.locator('.chapters li').first().click({ button: 'right' });
  await page.getByRole('menuitem', { name: '标记为已读' }).click();
  await expect(book).toContainText('已读 1 章');
  await expect(book.locator('.chapters li').first()).toContainText('已读');

  await book.getByRole('button', { name: '管理《e2e 新书》' }).click();
  await expect(page.getByRole('menu')).toBeVisible();
  await shoot(page, '25-shelf-manage-light');
  await page.keyboard.press('Escape');

  await book.locator('.chapters li').nth(2).click({ button: 'right' });
  await page.getByRole('menuitem', { name: '移出本章…' }).click();
  const ask = page.getByRole('dialog', { name: '移出本章' });
  await expect(ask).toContainText('从书架移出《第10话 两句对白》及本章进度和书签？磁盘中的工程将保留。');
  await ask.getByRole('button', { name: '移出书架' }).click();
  await expect(book.locator('.chapters li')).toHaveCount(2);

  await book.getByRole('button', { name: '管理《e2e 新书》' }).click();
  await page.getByRole('menuitem', { name: '移出作品…' }).click();
  const remove = page.getByRole('dialog', { name: '移出作品' });
  await expect(remove).toContainText('从书架移出《e2e 新书》及其进度和书签？磁盘中的章节工程将保留。');
  await remove.getByRole('button', { name: '移出书架' }).click();
  await expect(book).toHaveCount(0);
  for (const n of [0, 1, 2]) expect(existsSync(chapterPath(n))).toBe(true);
});

test('阅读: keys turn pages in 0ms, Space and a held press show the original, Ctrl+←/→ change chapter', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  await expect(book.locator('.row-resume')).toContainText('阅读：第1话 排练场');
  await book.locator('.row-resume').click();
  const reader = page.locator('.reader');
  await expect(reader).toBeVisible();
  await expect(page.locator('.rd-chapter')).toContainText('第1话 排练场');
  await expect(page.locator('.rd-chapter')).toContainText('01/03');
  await expect(odometer(page)).toHaveText('01/01');
  await expect(page.locator('.rd-scroll')).toBeFocused();
  await expect(status(page)).toContainText('左右键翻页 · 滚轮滚动或翻页 · 点气泡改对白 · 按住空格看原图');
  await expect(page.locator('.rd-page')).toHaveCount(1);

  // The last page of the first chapter: 下一章 in the capsule.
  await expect(page.getByRole('button', { name: '下一章' })).toBeVisible();
  await expect(page.getByRole('button', { name: '上一页' })).toBeDisabled();

  // Hover a bubble: its outline; hold the press: the original.
  const pageBox = (await page.locator('.rd-page').boundingBox())!;
  const pageId = Number(await page.locator('.rd-page').getAttribute('data-page-id'));
  const detail = await api<{ regions: { id: number; points: [number, number][] }[] }>('GET', `/api/reader/pages/${pageId}`, undefined, undefined, await reading(page));
  const natural = await page.locator('.rd-lettered').evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight]);
  const centre = (points: [number, number][]) => {
    const cx = points.reduce((s, p) => s + p[0], 0) / points.length;
    const cy = points.reduce((s, p) => s + p[1], 0) / points.length;
    return { x: pageBox.x + (cx * pageBox.width) / natural[0], y: pageBox.y + (cy * pageBox.height) / natural[1] };
  };
  const first = centre(detail.regions[0].points);
  await page.mouse.move(first.x, first.y);
  await expect(page.locator('.rd-lines polygon')).toHaveCount(1);
  await shoot(page, '26-reader-light');
  await page.mouse.down();
  await expect(page.locator('.rd-badge')).toHaveText('原图');
  await expect(page.locator('.rd-lettered')).toHaveAttribute('data-hidden', 'true');
  await page.mouse.up();
  await expect(page.locator('.rd-badge')).toHaveCount(0);
  await expect(page.getByRole('dialog')).toHaveCount(0); // a held press is not a click

  await page.locator('.rd-scroll').focus();
  await page.keyboard.down('Space');
  await expect(page.locator('.rd-badge')).toBeVisible();
  await page.keyboard.up('Space');
  await expect(page.locator('.rd-badge')).toHaveCount(0);

  // → past the last page goes on to the next chapter; then pages turn in 0ms.
  await page.keyboard.press('ArrowRight');
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(odometer(page)).toHaveText('01/21');
  await recordMoves(page);
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02/21');
  await page.keyboard.press('PageDown');
  await expect(odometer(page)).toHaveText('03/21');
  await page.keyboard.press('ArrowLeft');
  await expect(odometer(page)).toHaveText('02/21');
  await page.keyboard.press('Control+=');
  await expect(page.locator('.cap-percent')).toHaveText('125%');
  await page.keyboard.press('Control+0');
  await expect(page.locator('.cap-percent')).toHaveText('适合');
  expect((await recordedMoves(page)).filter((m) => /rd-|cap-/.test(m))).toEqual([]);

  // Ctrl+← goes back a chapter, to its last page; there is none before the first.
  await page.keyboard.press('Control+ArrowLeft');
  await expect(page.locator('.rd-chapter')).toContainText('第1话 排练场');
  await page.keyboard.press('Control+ArrowLeft');
  await expect(status(page)).toContainText('已经是第一章。');
  await page.keyboard.press('Control+ArrowRight');
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await page.keyboard.press('Control+ArrowRight');
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.keyboard.press('Control+ArrowRight');
  await expect(status(page)).toContainText('已经是最后一章。');

  // 跳到页 from the odometer.
  await page.keyboard.press('Control+ArrowLeft');
  await expect(odometer(page)).toHaveText('21/21');
  await odometer(page).click();
  await page.getByRole('menuitemcheckbox', { name: /^第 7 页/ }).click();
  await expect(odometer(page)).toHaveText('07/21');

  // Esc: back to the shelf, which remembers the place.
  await page.keyboard.press('Escape');
  await expect(book).toContainText('上次读到《第2话 雨夜的约定》');
  await expect(book.locator('.row-resume')).toContainText('续读：第2话 雨夜的约定');
  await book.locator('.row-resume').click();
  await expect(odometer(page)).toHaveText('07/21');
});

test('连续滚动 keeps the place and its bookmarks; a bookmark part-way down reads as a strip', async ({ page }) => {
  const book = await shelfTab(page, 'dark');
  await book.locator('.row-resume').click();
  await expect(odometer(page)).toHaveText('07/21');
  await page.getByRole('tab', { name: '连续滚动' }).click();
  await expect(odometer(page)).toHaveText('07/21');
  expect(await page.locator('.rd-page').count()).toBeGreaterThan(1);

  // Two pages on, down half a page, then 加书签.
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('09/21');
  await page.locator('.rd-scroll').evaluate((el) => {
    const pageEl = el.querySelector<HTMLElement>('.rd-page[data-page="9"]')!;
    el.scrollTop = pageEl.offsetTop + pageEl.offsetHeight / 2;
  });
  await expect(odometer(page)).toHaveText('09/21');
  await page.getByRole('button', { name: '加书签' }).click();
  await expect(status(page)).toContainText('已收藏第 9 页的当前位置');
  await page.getByRole('button', { name: '本章书签' }).click();
  await expect(page.getByRole('menuitem', { name: '第 9 页 · 50%' }).first()).toBeVisible();
  await expect(page.getByRole('menu', { name: '本章书签' })).toBeFocused();
  await shoot(page, '27-reader-scroll-dark');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toHaveCount(0);
  await expect(page.locator('.reader')).toBeVisible(); // Esc closed the menu, not the reader

  // Back to the top, single pages; the bookmark brings back the strip, half way down page 9.
  await page.getByRole('tab', { name: '单页翻阅' }).click();
  await odometer(page).click();
  await page.getByRole('menuitemcheckbox', { name: /^第 1 页/ }).click();
  await expect(odometer(page)).toHaveText('01/21');
  await page.getByRole('button', { name: '本章书签' }).click();
  await page.getByRole('menuitem', { name: '第 9 页 · 50%' }).first().click();
  await expect(page.getByRole('tab', { name: '连续滚动' })).toHaveAttribute('aria-selected', 'true');
  await expect(odometer(page)).toHaveText('09/21');

  // Leaving and coming back keeps the strip and the place.
  await page.locator('.rd-back').click();
  await book.locator('.row-resume').click();
  await expect(page.getByRole('tab', { name: '连续滚动' })).toHaveAttribute('aria-selected', 'true');
  await expect(odometer(page)).toHaveText('09/21');

  await page.getByRole('button', { name: '本章书签' }).click();
  await page.getByRole('menuitem', { name: '第 9 页 · 50%' }).last().click();
  await expect(status(page)).toContainText('已移出书签');
  await page.getByRole('button', { name: '本章书签' }).click();
  await expect(page.getByRole('menuitem', { name: '本章还没有书签' })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: '单页翻阅' }).click();
});

test('原位校改: Enter lists the page’s lines; a line is corrected with its fit shown, and the page redrawn', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  await book.locator('.row-main').click();
  await book.locator('.chapters li', { hasText: '第1话 排练场' }).locator('.ch-main').click();
  await expect(page.locator('.rd-chapter')).toContainText('第1话 排练场');
  await page.locator('.rd-lettered').waitFor();
  const before = await page.locator('.rd-lettered').getAttribute('src');

  await page.keyboard.press('Enter');
  const lines = page.getByRole('menu', { name: '按阅读顺序选择对白' });
  await expect(lines.getByRole('menuitem')).toHaveCount(7);
  await lines.getByRole('menuitem').first().click();
  const sheet = page.getByRole('dialog', { name: '校改这句对白' });
  await expect(sheet).toContainText('第 1 页 · 第 1 句');
  await expect(sheet.locator('.re-fit')).toHaveText(/实际 \d+ px · \d+ 行/);
  const field = sheet.getByRole('textbox', { name: '当前译文' });
  await expect(field).toBeFocused();
  const original = await field.inputValue();
  await field.fill('灯还亮着，我们再排一遍吧。');
  await expect(sheet.locator('.re-fit-tag')).toHaveText('预览');
  await sheet.getByRole('textbox', { name: '说话人' }).fill('阿明');
  await shoot(page, '28-reader-edit-light');

  // Esc with a change asks first.
  await page.keyboard.press('Escape');
  await expect(sheet.getByRole('alertdialog', { name: '未保存的修改' })).toContainText('这句对白改过了，要放弃修改吗？');
  await sheet.getByRole('button', { name: '继续修改' }).click();
  await field.press('Control+Enter');
  await expect(sheet).toHaveCount(0);
  await expect(status(page)).toContainText('已保存这句对白。');
  await expect(page.locator('.rd-lettered')).not.toHaveAttribute('src', before!);
  await expect(page.locator('.rd-scroll')).toBeFocused();

  // A click on the same bubble opens it again, as saved.
  const pageBox = (await page.locator('.rd-page').boundingBox())!;
  const pageId = Number(await page.locator('.rd-page').getAttribute('data-page-id'));
  const detail = await api<{ regions: { points: [number, number][] }[] }>('GET', `/api/reader/pages/${pageId}`, undefined, undefined, await reading(page));
  const natural = await page.locator('.rd-lettered').evaluate((img: HTMLImageElement) => [img.naturalWidth, img.naturalHeight]);
  const pts = detail.regions[0].points;
  const x = pageBox.x + ((pts.reduce((s, p) => s + p[0], 0) / pts.length) * pageBox.width) / natural[0];
  const y = pageBox.y + ((pts.reduce((s, p) => s + p[1], 0) / pts.length) * pageBox.height) / natural[1];
  await page.mouse.move(x, y);
  await expect(page.locator('.rd-lines polygon')).toHaveCount(1);
  await page.mouse.click(x, y);
  await expect(sheet.getByRole('textbox', { name: '当前译文' })).toHaveValue('灯还亮着，我们再排一遍吧。');
  await expect(sheet.getByRole('textbox', { name: '说话人' })).toHaveValue('阿明');
  await sheet.getByRole('textbox', { name: '当前译文' }).fill(original);
  await sheet.getByRole('button', { name: /保存并继续阅读/ }).click();
  await expect(sheet).toHaveCount(0);
});

test('首页 in the reader lands on 最近打开, 作品书架 on the shelf, each once the reader is settled', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.reader')).toBeVisible();
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  await expect(page.getByRole('region', { name: '最近打开' })).toBeVisible();
  await page.waitForTimeout(300);                              // nothing turns it back to the shelf later
  await expect(page.getByRole('region', { name: '最近打开' })).toBeVisible();

  await page.getByRole('tab', { name: /作品书架/ }).click();
  await book.locator('.row-resume').click();
  await expect(page.locator('.reader')).toBeVisible();
  await page.locator('.tb-crumb').getByRole('button', { name: '作品书架' }).click();
  await expect(page.getByRole('region', { name: '作品书架' })).toBeVisible();
});

test('a reader left before its chapter arrived lets go of only that opening, never one opened since', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  const closes: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/reader/close')) closes.push(request.headers()['x-reading-id'] ?? '');
  });
  // The service opens the chapter at once; its answer reaches the page only later.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/reader/open', async (route) => {
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await book.locator('.row-resume').click();
  await expect(page.locator('.reader')).toBeVisible();
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(closes).toEqual([]);                                  // no opening known yet: nothing closed
  // Another window opens the same chapter and reads it.
  const other = await api<{ reading: string; pages: { id: number }[] }>('POST', '/api/reader/open', { bookId });
  release();
  await expect.poll(() => closes.length).toBe(1);              // the late chapter is let go of, by name
  expect(closes[0]).not.toBe('');
  expect(closes[0]).not.toBe(other.reading);
  await page.waitForTimeout(300);
  const read = await apiResponse('GET', `/api/reader/pages/${other.pages[0].id}`, undefined, undefined, { 'X-Reading-Id': other.reading });
  expect(read.status).toBe(200);
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.unroute('**/api/reader/open');
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': other.reading });
});

test('an open held up on its way, from a reader left since, never replaces one opened later elsewhere', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  const closes: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/reader/close')) closes.push(request.headers()['x-reading-id'] ?? '');
  });
  // This window's open does not reach the service until released.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/reader/open', async (route) => {
    await held;
    await route.continue();
  });
  await book.locator('.row-resume').click();
  await expect(page.locator('.reader')).toBeVisible();
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  // Another window opens the chapter meanwhile; then the old request arrives.
  const other = await api<{ reading: string; pages: { id: number }[] }>('POST', '/api/reader/open', { bookId, sent: Date.now() });
  const late = page.waitForResponse('**/api/reader/open');
  release();
  expect((await late).status()).toBe(409);
  await page.waitForTimeout(300);
  const read = await apiResponse('GET', `/api/reader/pages/${other.pages[0].id}`, undefined, undefined, { 'X-Reading-Id': other.reading });
  expect(read.status).toBe(200);                               // the other window's chapter stays open
  expect(closes).toEqual([]);
  await expect(page.locator('.sb-message')).not.toContainText('这次打开没有生效');   // nothing to say here
  await page.unroute('**/api/reader/open');
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': other.reading });
});

test('leaving the reader within 220ms of turning a page still writes the page turned to', async ({ page }) => {
  // Resume at the chapter of many pages, on its first page, read page by page.
  const shelf = await api<Shelf>('GET', '/api/shelf');
  const long = shelf.books.find((b) => b.id === bookId)!.chapters.find((c) => c.title.includes('雨夜'))!;
  const set = await api<{ reading: string; pages: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  await api('POST', '/api/reader/progress', { chapterId: long.id, pageId: set.pages[0].id, offset: 0, mode: 'paged' },
    undefined, { 'X-Reading-Id': set.reading });
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': set.reading });
  const book = await shelfTab(page, 'light');
  const opened = page.waitForResponse('**/api/reader/open');
  await book.locator('.row-resume').click();
  const d = await (await opened).json() as { pages: { id: number }[]; position: { pageId: number } | null };
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(500);                              // the place it opened at is written
  const start = Math.max(0, d.pages.findIndex((p) => p.id === d.position?.pageId));
  const forward = start + 1 < d.pages.length;
  await page.keyboard.press(forward ? 'ArrowRight' : 'ArrowLeft');
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.waitForTimeout(500);
  const again = await api<{ reading: string; position: { pageId: number } | null }>('POST', '/api/reader/open', { bookId, sent: Date.now() });
  expect(again.position?.pageId).toBe(d.pages[forward ? start + 1 : start - 1].id);
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
});

test('leaving while the page turned to is still on its way to be written waits for it, then lets go', async ({ page }) => {
  const shelf = await api<Shelf>('GET', '/api/shelf');
  const long = shelf.books.find((b) => b.id === bookId)!.chapters.find((c) => c.title.includes('雨夜'))!;
  const set = await api<{ reading: string; pages: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  await api('POST', '/api/reader/progress', { chapterId: long.id, pageId: set.pages[0].id, offset: 0, mode: 'paged' },
    undefined, { 'X-Reading-Id': set.reading });
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': set.reading });
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(500);
  const closes: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/reader/close')) closes.push(request.headers()['x-reading-id'] ?? '');
  });
  // The place of the page turned to leaves after 220ms and is held up on its way.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/reader/progress', async (route) => {
    await held;
    await route.continue();
  });
  await page.keyboard.press('ArrowRight');
  await page.waitForTimeout(500);
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(closes).toEqual([]);                                  // not before the place is written
  release();
  await expect.poll(() => closes.length).toBe(1);
  await page.unroute('**/api/reader/progress');
  const again = await api<{ reading: string; position: { pageId: number } | null }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(again.position?.pageId).toBe(set.pages[1].id);
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
});

/** The chapter of many pages, its place written on its first page; returns the chapter and its pages. */
async function onFirstPage() {
  const shelf = await api<Shelf>('GET', '/api/shelf');
  const long = shelf.books.find((b) => b.id === bookId)!.chapters.find((c) => c.title.includes('雨夜'))!;
  const set = await api<{ reading: string; pages: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  await api('POST', '/api/reader/progress', { chapterId: long.id, pageId: set.pages[0].id, offset: 0, mode: 'paged' },
    undefined, { 'X-Reading-Id': set.reading });
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': set.reading });
  return { long, pages: set.pages };
}

test('作品书架 in the title bar, then 继续阅读 at once: the new opening waits for the place on its way', async ({ page }) => {
  const { pages } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(500);
  // The place of the page turned to leaves after 220ms and is held up on its way.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let hold = true;
  await page.route('**/api/reader/progress', async (route) => {
    if (hold) {
      hold = false;
      await held;
    }
    await route.continue();
  });
  await page.keyboard.press('ArrowRight');
  await page.waitForTimeout(500);
  await page.locator('.tb-crumb').getByRole('button', { name: '作品书架' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  const opened = page.waitForResponse('**/api/reader/open');
  await book.locator('.row-resume').click();
  await page.waitForTimeout(300);
  release();
  const d = await (await opened).json() as { position: { pageId: number } | null };
  expect(d.position?.pageId).toBe(pages[1].id);
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.unroute('**/api/reader/progress');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
});

test('the window reloaded right after a page is turned still writes the page turned to', async ({ page }) => {
  const { long, pages } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(500);                              // the place it opened at is written
  // Every place sent from here on is held until the window has reloaded: an ordinary request is
  // let go of with its page, one made to outlive it is not.
  let reloaded = false;
  await page.route('**/api/reader/progress', async (route) => {
    while (!reloaded) await new Promise((resolve) => setTimeout(resolve, 50));
    await route.continue().catch(() => undefined);
  });
  await page.keyboard.press('ArrowRight');
  await page.waitForTimeout(400);                              // its usual write is out, and held
  await page.reload();
  reloaded = true;
  await page.locator('.app').waitFor();
  await page.waitForTimeout(800);
  await page.unroute('**/api/reader/progress');
  const again = await api<{ reading: string; position: { pageId: number } | null }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(again.position?.pageId).toBe(pages[1].id);
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
});

test('turned on, then back to the page already written, and reloaded at once: reading resumes where it was left', async ({ page }) => {
  const { long, pages } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(500);                              // the place it opened at is written
  // The next place is written by the service, its answer held up on its way.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  let hold = true;
  await page.route('**/api/reader/progress', async (route) => {
    if (!hold) return route.continue();
    hold = false;
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.keyboard.press('ArrowRight');
  await page.waitForTimeout(500);
  await page.keyboard.press('ArrowLeft');                      // back to the page already written
  await page.reload();
  release();
  await page.locator('.app').waitFor();
  await page.waitForTimeout(800);
  await page.unroute('**/api/reader/progress');
  const again = await api<{ reading: string; position: { pageId: number } | null }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(again.position?.pageId).toBe(pages[0].id);
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
});

/** Holds the first answer to a request matching ``url`` and ``method`` until released. */
async function holdAnswer(page: Page, url: string, method: string) {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const state = { asked: 0 };
  await page.route(url, async (route) => {
    if (route.request().method() !== method) return route.continue();
    state.asked += 1;
    if (state.asked > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  return { release: () => release(), state };
}

/** Holds the first ``method`` request to ``url`` before it reaches the service, until released. */
async function holdRequest(page: Page, url: string, method: string) {
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const state = { asked: 0 };
  await page.route(url, async (route) => {
    if (route.request().method() !== method) return route.continue();
    state.asked += 1;
    if (state.asked === 1) await held;
    await route.continue().catch(() => undefined);
  });
  return { release: () => release(), state };
}

/** 第10话 chosen from the chapter menu, without waiting for it to open. */
async function askChapterTen(page: Page) {
  await page.locator('.rd-chapter').click();
  await page.getByRole('menuitemcheckbox', { name: /第10话 两句对白/ }).click();
}

test('a bookmark answered after the next chapter opened stays with its own chapter, and is not removed from the next', async ({ page }) => {
  const { long } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  const hold = await holdAnswer(page, '**/api/reader/bookmarks', 'POST');
  await page.getByRole('button', { name: '加书签' }).click();
  await expect.poll(() => hold.state.asked).toBe(1);
  // The next chapter waits for the bookmark made here to be answered first.
  await askChapterTen(page);
  await page.waitForTimeout(400);
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  hold.release();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.waitForTimeout(500);
  await expect(page.locator('.rd-marks .num')).toHaveText('00');
  await page.getByRole('button', { name: '本章书签' }).click();
  await expect(page.getByRole('menuitem', { name: '本章还没有书签' })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.unroute('**/api/reader/bookmarks');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  // The bookmark is still in the chapter it was added in.
  const again = await api<{ reading: string; bookmarks: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(again.bookmarks).toHaveLength(1);
  await api('DELETE', `/api/reader/bookmarks/${again.bookmarks[0].id}`, undefined, undefined, { 'X-Reading-Id': again.reading });
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
  await onFirstPage();
});

test('本章已读 answered after the next chapter opened marks only its own chapter', async ({ page }) => {
  const { long } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  const read = page.getByRole('switch', { name: '本章已读' });
  await expect(read).toHaveAttribute('aria-checked', 'false');
  const hold = await holdAnswer(page, '**/api/shelf/chapters/*/read', 'PUT');
  await read.click();
  await expect.poll(() => hold.state.asked).toBe(1);
  // The next chapter waits for the mark made here to be answered first.
  await askChapterTen(page);
  await page.waitForTimeout(400);
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  hold.release();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await expect(read).toHaveAttribute('aria-checked', 'false');
  await page.waitForTimeout(500);
  await expect(read).toHaveAttribute('aria-checked', 'false');
  await page.unroute('**/api/shelf/chapters/*/read');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  await onFirstPage();
});

test('Ctrl+Enter while 放弃修改？ is asked sends nothing; 放弃 then leaves the next line\'s sheet and words alone', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  await book.locator('.row-main').click();
  await book.locator('.chapters li', { hasText: '第1话 排练场' }).locator('.ch-main').click();
  await expect(page.locator('.rd-chapter')).toContainText('第1话 排练场');
  await page.locator('.rd-lettered').waitFor();
  const pageId = Number(await page.locator('.rd-page').getAttribute('data-page-id'));
  const lineText = async (n: number) =>
    (await api<{ lines: { translation: string }[] }>('GET', `/api/reader/pages/${pageId}`, undefined, undefined, await reading(page))).lines[n].translation;
  const before = await lineText(0);
  // Every save is held until released.
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const saves = { n: 0 };
  await page.route('**/api/reader/save', async (route) => {
    saves.n += 1;
    await held;
    await route.continue().catch(() => undefined);
  });
  await page.keyboard.press('Enter');
  const lines = page.getByRole('menu', { name: '按阅读顺序选择对白' });
  await lines.getByRole('menuitem').first().click();
  const sheet = page.getByRole('dialog', { name: '校改这句对白' });
  const field = sheet.getByRole('textbox', { name: '当前译文' });
  await expect(field).toBeFocused();
  await field.fill('要放弃的稿');
  await page.keyboard.press('Escape');
  await expect(sheet.getByRole('alertdialog', { name: '未保存的修改' })).toBeVisible();
  await field.press('Control+Enter');
  await page.waitForTimeout(300);
  expect(saves.n).toBe(0);
  await sheet.getByRole('button', { name: '放弃' }).click();
  await expect(sheet).toHaveCount(0);
  // The next line, with words of its own not saved yet.
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('Enter');
  await lines.getByRole('menuitem').nth(1).click();
  await expect(sheet).toContainText('第 1 页 · 第 2 句');
  await field.fill('第二句的新草稿需要保留');
  await expect(sheet).toContainText('已修改，尚未保存');
  release();
  await page.waitForTimeout(800);
  await expect(sheet).toBeVisible();
  await expect(field).toHaveValue('第二句的新草稿需要保留');
  expect(await lineText(0)).toBe(before);
  await page.unroute('**/api/reader/save');
  await page.keyboard.press('Escape');
  await sheet.getByRole('button', { name: '放弃' }).click();
  await expect(sheet).toHaveCount(0);
});

test('Ctrl+→ pressed twice at once goes to the next chapter and stays in the reader', async ({ page }) => {
  await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await expect(page.locator('.rd-scroll')).toBeFocused();
  await page.keyboard.press('Control+ArrowRight');
  await page.keyboard.press('Control+ArrowRight');
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.waitForTimeout(800);
  await expect(page.locator('.reader')).toBeVisible();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await expect(status(page)).not.toContainText('阅读器已在别处换了章节或关闭');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await onFirstPage();
});

test('two bookmarks answered out of order: both stay listed', async ({ page }) => {
  const { long } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  const hold = await holdAnswer(page, '**/api/reader/bookmarks', 'POST');
  await page.getByRole('button', { name: '加书签' }).click();
  await expect.poll(() => hold.state.asked).toBe(1);
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02/21');
  await page.getByRole('button', { name: '加书签' }).click();
  await page.waitForTimeout(300);
  expect(hold.state.asked).toBe(1);                            // the second waits for the first
  hold.release();
  await expect(page.locator('.rd-marks .num')).toHaveText('02');
  await page.waitForTimeout(600);
  await expect(page.locator('.rd-marks .num')).toHaveText('02');
  await page.unroute('**/api/reader/bookmarks');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  const again = await api<{ reading: string; bookmarks: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(again.bookmarks).toHaveLength(2);
  for (const mark of again.bookmarks) {
    await api('DELETE', `/api/reader/bookmarks/${mark.id}`, undefined, undefined, { 'X-Reading-Id': again.reading });
  }
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
  await onFirstPage();
});

test('本章已读 then unread again: a late answer to the first mark does not turn the switch back', async ({ page }) => {
  const { long } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  const read = page.getByRole('switch', { name: '本章已读' });
  await expect(read).toHaveAttribute('aria-checked', 'false');
  const hold = await holdAnswer(page, '**/api/shelf/chapters/*/read', 'PUT');
  await read.click();
  await expect.poll(() => hold.state.asked).toBe(1);
  await read.click();
  await page.waitForTimeout(300);
  expect(hold.state.asked).toBe(1);                            // the second waits for the first
  hold.release();
  await expect(read).toHaveAttribute('aria-checked', 'true');
  await read.click();
  await expect(read).toHaveAttribute('aria-checked', 'false');
  await page.waitForTimeout(600);
  await expect(read).toHaveAttribute('aria-checked', 'false');
  await page.unroute('**/api/shelf/chapters/*/read');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  await onFirstPage();
});

test('bookmarks and read marks reach the service in the order made: the first held on its way never lands last', async ({ page }) => {
  const { long } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  // Bookmarks: the first held before it reaches the service; a second made meanwhile.
  const marks = await holdRequest(page, '**/api/reader/bookmarks', 'POST');
  await page.getByRole('button', { name: '加书签' }).click();
  await expect.poll(() => marks.state.asked).toBe(1);
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02/21');
  await page.getByRole('button', { name: '加书签' }).click();
  await page.waitForTimeout(300);
  marks.release();
  await expect(page.locator('.rd-marks .num')).toHaveText('02');
  await page.waitForTimeout(600);
  await expect(page.locator('.rd-marks .num')).toHaveText('02');
  await page.unroute('**/api/reader/bookmarks');
  // 本章已读: the first mark held before the service; two more clicks meanwhile.
  const read = page.getByRole('switch', { name: '本章已读' });
  await expect(read).toHaveAttribute('aria-checked', 'false');
  const reads = await holdRequest(page, '**/api/shelf/chapters/*/read', 'PUT');
  await read.click();
  await expect.poll(() => reads.state.asked).toBe(1);
  await read.click();
  await page.waitForTimeout(400);
  await read.click();
  await page.waitForTimeout(400);
  reads.release();
  await page.waitForTimeout(1200);
  const shown = await read.getAttribute('aria-checked');
  await page.unroute('**/api/shelf/chapters/*/read');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  // What the switch last showed is what the chapter keeps.
  const again = await api<{ reading: string; chapter: { isRead: boolean }; bookmarks: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(String(again.chapter.isRead)).toBe(shown);
  expect(again.bookmarks).toHaveLength(2);
  for (const mark of again.bookmarks) {
    await api('DELETE', `/api/reader/bookmarks/${mark.id}`, undefined, undefined, { 'X-Reading-Id': again.reading });
  }
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  await onFirstPage();
});

test('while the next chapter is on its way the one shown is not turned, and none of its lines opened', async ({ page }) => {
  await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await expect(page.locator('.rd-scroll')).toBeFocused();
  const hold = await holdRequest(page, '**/api/reader/go', 'POST');
  await page.keyboard.press('Control+ArrowRight');
  await expect.poll(() => hold.state.asked).toBe(1);
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(400);
  await expect(odometer(page)).toHaveText('01/21');
  await expect(page.getByRole('menu', { name: '按阅读顺序选择对白' })).toHaveCount(0);
  hold.release();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.waitForTimeout(400);
  await expect(page.getByRole('dialog', { name: '校改这句对白' })).toHaveCount(0);
  await page.unroute('**/api/reader/go');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await onFirstPage();
});

test('Esc held down asks once: its repeats never give the words up', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  await book.locator('.row-main').click();
  await book.locator('.chapters li', { hasText: '第1话 排练场' }).locator('.ch-main').click();
  await expect(page.locator('.rd-chapter')).toContainText('第1话 排练场');
  await page.locator('.rd-lettered').waitFor();
  await page.keyboard.press('Enter');
  await page.getByRole('menu', { name: '按阅读顺序选择对白' }).getByRole('menuitem').first().click();
  const sheet = page.getByRole('dialog', { name: '校改这句对白' });
  const field = sheet.getByRole('textbox', { name: '当前译文' });
  await expect(field).toBeFocused();
  await field.fill('按住 Esc 也不能丢');
  await page.keyboard.down('Escape');
  await page.keyboard.down('Escape');                            // the key repeating as it is held
  await page.keyboard.down('Escape');
  await page.keyboard.up('Escape');
  await expect(sheet).toBeVisible();
  await expect(sheet.getByRole('alertdialog', { name: '未保存的修改' })).toBeVisible();
  await expect(field).toHaveValue('按住 Esc 也不能丢');
  await sheet.getByRole('button', { name: '放弃' }).click();
  await expect(sheet).toHaveCount(0);
});

test('a bookmark answered while a line is being corrected leaves the cursor in that line', async ({ page }) => {
  const book = await shelfTab(page, 'light');
  await book.locator('.row-main').click();
  await book.locator('.chapters li', { hasText: '第1话 排练场' }).locator('.ch-main').click();
  await expect(page.locator('.rd-chapter')).toContainText('第1话 排练场');
  await page.locator('.rd-lettered').waitFor();
  const hold = await holdAnswer(page, '**/api/reader/bookmarks', 'POST');
  await page.getByRole('button', { name: '加书签' }).click();
  await expect.poll(() => hold.state.asked).toBe(1);
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('Enter');
  await page.getByRole('menu', { name: '按阅读顺序选择对白' }).getByRole('menuitem').first().click();
  const sheet = page.getByRole('dialog', { name: '校改这句对白' });
  const field = sheet.getByRole('textbox', { name: '当前译文' });
  await expect(field).toBeFocused();
  await field.fill('尚未保存之二稿123');
  hold.release();
  await expect(page.locator('.rd-marks .num')).toHaveText('01');
  await page.waitForTimeout(300);
  await page.keyboard.type('456');
  await expect(field).toHaveValue('尚未保存之二稿123456');
  await expect(field).toBeFocused();
  await page.unroute('**/api/reader/bookmarks');
  await page.keyboard.press('Escape');
  await sheet.getByRole('button', { name: '放弃' }).click();
  await expect(sheet).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  const shelf = await api<Shelf>('GET', '/api/shelf');
  const first = shelf.books.find((b) => b.id === bookId)!.chapters.find((c) => c.title.includes('排练场'))!;
  const again = await api<{ reading: string; bookmarks: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: first.id, sent: Date.now() });
  for (const mark of again.bookmarks) {
    await api('DELETE', `/api/reader/bookmarks/${mark.id}`, undefined, undefined, { 'X-Reading-Id': again.reading });
  }
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
});

test('while the next chapter is on its way the page picker turns nothing', async ({ page }) => {
  await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.locator('.rd-scroll').focus();
  const hold = await holdRequest(page, '**/api/reader/go', 'POST');
  await page.keyboard.press('Control+ArrowRight');
  await expect.poll(() => hold.state.asked).toBe(1);
  await odometer(page).click();
  await page.getByRole('menu').getByText('第 5 页', { exact: true }).click();
  await page.waitForTimeout(400);
  await expect(odometer(page)).toHaveText('01/21');
  hold.release();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.unroute('**/api/reader/go');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await onFirstPage();
});

test('bookmarks and a read mark still on their way when the reader is left all land: leaving waits for them', async ({ page }) => {
  const { long } = await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  const marks = await holdRequest(page, '**/api/reader/bookmarks', 'POST');
  await page.getByRole('button', { name: '加书签' }).click();
  await expect.poll(() => marks.state.asked).toBe(1);
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02/21');
  await page.getByRole('button', { name: '加书签' }).click();     // waits behind the first
  const read = page.getByRole('switch', { name: '本章已读' });
  await read.click();                                             // and this behind both
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('Escape');
  await page.waitForTimeout(500);
  await expect(page.locator('.reader')).toHaveCount(1);           // leaving waits for them
  marks.release();
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.unroute('**/api/reader/bookmarks');
  const again = await api<{ reading: string; chapter: { isRead: boolean }; bookmarks: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(again.bookmarks).toHaveLength(2);
  expect(again.chapter.isRead).toBe(true);
  for (const mark of again.bookmarks) {
    await api('DELETE', `/api/reader/bookmarks/${mark.id}`, undefined, undefined, { 'X-Reading-Id': again.reading });
  }
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': again.reading });
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  await onFirstPage();
});

test('two lines asked to be corrected while the place is being written: only the last one asked opens', async ({ page }) => {
  await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(600);
  const holds: (() => void)[] = [];
  const asked = { n: 0 };
  await page.route('**/api/reader/progress', async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    asked.n += 1;
    const response = await route.fetch();
    await new Promise<void>((resolve) => holds.push(resolve));
    await route.fulfill({ response }).catch(() => undefined);
  });
  const lines = page.getByRole('menu', { name: '按阅读顺序选择对白' });
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02/21');
  await expect.poll(() => asked.n).toBe(1);                        // page 2's place written, its answer held
  await page.keyboard.press('Enter');
  await lines.getByRole('menuitem').first().click();               // a line of page 2 asked for
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('03/21');
  await page.keyboard.press('Enter');
  await lines.getByRole('menuitem').first().click();               // then one of page 3
  holds[0]();
  await expect.poll(() => asked.n).toBe(2);                        // page 3's place on its way, held
  const sheet = page.getByRole('dialog', { name: '校改这句对白' });
  await page.waitForTimeout(500);
  await expect(sheet).toHaveCount(0);                              // page 2's line does not open
  holds[1]();
  await expect(sheet).toBeVisible();
  await expect(sheet).toContainText('第 3 页 · 第 1 句');
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  await page.unroute('**/api/reader/progress');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await onFirstPage();
});

test('while the next chapter is on its way 连续滚动 does not scroll the chapter shown, nor write a place in it', async ({ page }) => {
  await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.getByRole('tab', { name: '连续滚动' }).click();
  await page.waitForTimeout(700);
  const places: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().includes('/api/reader/progress')) places.push(request.url());
  });
  const scroller = page.locator('.rd-scroll');
  await scroller.focus();
  const hold = await holdRequest(page, '**/api/reader/go', 'POST');
  await page.keyboard.press('Control+ArrowRight');
  await expect.poll(() => hold.state.asked).toBe(1);
  const top = await scroller.evaluate((el) => el.scrollTop);
  const written = places.length;
  const box = (await scroller.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, 900);
  await page.waitForTimeout(600);
  expect(await scroller.evaluate((el) => el.scrollTop)).toBe(top);
  expect(places.length).toBe(written);
  hold.release();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.unroute('**/api/reader/go');
  await page.getByRole('tab', { name: '单页翻阅' }).click();
  await page.waitForTimeout(400);
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await onFirstPage();
});

test('while the next chapter is on its way no bookmark is added to the chapter shown', async ({ page }) => {
  await onFirstPage();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  const marks: string[] = [];
  page.on('request', (request) => {
    if (request.url().includes('/api/reader/bookmarks')) marks.push(request.method());
  });
  await page.locator('.rd-scroll').focus();
  const hold = await holdRequest(page, '**/api/reader/go', 'POST');
  await page.keyboard.press('Control+ArrowRight');
  await expect.poll(() => hold.state.asked).toBe(1);
  await page.getByRole('button', { name: '加书签' }).click();
  await page.waitForTimeout(400);
  expect(marks).toEqual([]);
  await expect(page.locator('.rd-marks .num')).toHaveText('00');
  hold.release();
  await expect(page.locator('.rd-chapter')).toContainText('第10话 两句对白');
  await page.waitForTimeout(400);
  expect(marks).toEqual([]);
  await page.unroute('**/api/reader/go');
  await page.keyboard.press('Escape');
  await expect(page.locator('.reader')).toHaveCount(0);
  await onFirstPage();
});

test('a read of the shelf answered after a later one never puts back the older read marks', async ({ page }) => {
  const { long } = await onFirstPage();
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  const book = await shelfTab(page, 'light');
  await expect(book).toBeVisible();
  await page.waitForTimeout(400);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/shelf', async (route) => {
    if (route.request().method() !== 'GET' || ++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await page.keyboard.press('Escape');                             // back: the shelf read again, held
  await expect(page.locator('.reader')).toHaveCount(0);
  await expect.poll(() => asked.n).toBe(1);
  const read = page.getByRole('switch', { name: '本章已读' });
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await read.click();
  await expect(read).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Escape');                             // back again: read once more, answered
  await expect(page.locator('.reader')).toHaveCount(0);
  await expect.poll(() => asked.n).toBe(2);
  await expect(book).toContainText('已读 1 章');
  release();
  await page.waitForTimeout(600);
  await expect(book).toContainText('已读 1 章');
  await page.unroute('**/api/shelf');
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  await onFirstPage();
});

/** 雨夜's bookmarks taken off again (a test that left one), as another window would. */
async function dropMarks() {
  const { long } = await onFirstPage();
  const set = await api<{ reading: string; bookmarks: { id: number }[] }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  for (const mark of set.bookmarks ?? []) {
    await api('DELETE', `/api/reader/bookmarks/${mark.id}`, undefined, undefined, { 'X-Reading-Id': set.reading });
  }
  await api('PUT', `/api/shelf/chapters/${long.id}/read`, { isRead: false });
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': set.reading });
}

/** 雨夜 in the reader, a bookmark added with its answer held: leaving waits for it. */
async function markHeld(page: Page) {
  await dropMarks();
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(600);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/reader/bookmarks', async (route) => {
    if (route.request().method() !== 'POST' || ++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.getByRole('button', { name: '加书签' }).click();
  await expect.poll(() => asked.n).toBe(1);
  return () => release();
}

test('marks still waiting their turn are given up with 放弃修改并离开: none is sent afterwards', async ({ page }) => {
  const release = await markHeld(page);
  const reads: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'PUT' && /\/api\/shelf\/chapters\/\d+\/read$/.test(request.url())) reads.push(request.url());
  });
  await page.getByRole('switch', { name: '本章已读' }).click();       // waits behind the bookmark
  await page.locator('.tb-crumb').getByRole('button', { name: '作品书架' }).click();
  const ask = page.getByRole('button', { name: '放弃修改并离开' });
  await expect(ask).toBeVisible({ timeout: 10_000 });             // the bookmark has not answered
  await ask.click();
  await expect(page.locator('.reader')).toHaveCount(0);
  release();
  await page.waitForTimeout(1200);
  expect(reads).toEqual([]);
  const { long } = await onFirstPage();
  const set = await api<{ reading: string; chapter: { isRead: boolean } }>('POST', '/api/reader/open', { bookId, chapterId: long.id, sent: Date.now() });
  expect(set.chapter.isRead).toBe(false);
  await api('POST', '/api/reader/close', undefined, undefined, { 'X-Reading-Id': set.reading });
  await page.unroute('**/api/reader/bookmarks');
  await dropMarks();
});

test('while the reader waits to be left, its keys turn no page and open no menu', async ({ page }) => {
  const release = await markHeld(page);
  await page.locator('.tb-crumb').getByRole('button', { name: '作品书架' }).click();
  await expect(page.locator('.inert-wrap[inert]')).toHaveCount(1);
  await expect(odometer(page)).toHaveText('01/21');
  await page.keyboard.press('ArrowRight');
  await page.keyboard.press('Enter');
  await page.waitForTimeout(300);
  await expect(odometer(page)).toHaveText('01/21');
  await expect(page.getByRole('menu', { name: '按阅读顺序选择对白' })).toHaveCount(0);
  release();
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.unroute('**/api/reader/bookmarks');
  await dropMarks();
});

/** In the reader, a way out asked while this page's place is still being written (its answer held),
 *  then the reader left by the title bar's 作品书架 and another chapter opened in the editor. */
async function leftAnotherWay(page: Page, asked: () => Promise<void>) {
  await onFirstPage();
  await api('POST', '/api/session/close');
  const book = await shelfTab(page, 'light');
  await book.locator('.row-resume').click();
  await expect(page.locator('.rd-chapter')).toContainText('第2话 雨夜的约定');
  await expect(page.locator('.rd-lettered').first()).toBeVisible();
  await page.waitForTimeout(600);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const writes = { n: 0 };
  await page.route('**/api/reader/progress', async (route) => {
    if (route.request().method() !== 'POST' || ++writes.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.locator('.rd-scroll').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02/21');
  await expect.poll(() => writes.n).toBe(1);                       // page 2's place written, its answer held
  await asked();                                                   // waits for that answer
  await page.locator('.tb-crumb').getByRole('button', { name: '作品书架' }).click();
  await expect(page.locator('.reader')).toHaveCount(0);
  await page.getByRole('tab', { name: /最近打开/ }).click();
  await page.getByRole('button', { name: '试用示例' }).first().click();
  await page.locator('.cv-page').waitFor();
  const other = (await api<{ session: { path: string } }>('GET', '/api/session/state')).session.path;
  await expect(page.locator('.tb-crumb .here')).toHaveAttribute('title', other);
  release();
  await page.waitForTimeout(1000);
  // The chapter opened since stays, here and at the service.
  await expect(page.locator('.tb-crumb .here')).toHaveAttribute('title', other);
  await expect(page.locator('.cv-page')).toBeVisible();
  expect((await api<{ session: { path: string } }>('GET', '/api/session/state')).session.path).toBe(other);
  await page.unroute('**/api/reader/progress');
  await api('POST', '/api/session/close');
  await onFirstPage();
}

test('在编辑器中打开本章 asked before the reader was left another way, and another chapter opened, goes nowhere', async ({ page }) => {
  await leftAnotherWay(page, () => page.getByRole('button', { name: '在编辑器中打开本章' }).click());
});

test('返回书架 (Esc) asked before the reader was left another way, and another chapter opened, never takes that one away', async ({ page }) => {
  await leftAnotherWay(page, async () => {
    await page.locator('.rd-scroll').focus();
    await page.keyboard.press('Escape');
  });
});

test('a chapter whose file moved says so, and is relinked from the reader', async ({ page }) => {
  const moved = path.join(READ, '搬走的第10话.comicproj');
  renameSync(chapterPath(2), moved);
  const book = await shelfTab(page, 'light');
  await book.locator('.row-main').click();
  await expect(book.locator('.chapters li', { hasText: '第10话 两句对白' })).toContainText('文件待定位');
  await book.locator('.row-resume').click();
  await page.locator('.rd-chapter').click();
  await page.getByRole('menuitemcheckbox', { name: /第10话 两句对白/ }).click();
  await expect(page.locator('.rd-empty')).toContainText('无法打开本章，请在书架核对工程路径。');
  page.once('dialog', (dialog) => void dialog.accept(moved));
  await page.getByRole('button', { name: '重新定位工程…' }).click();
  await expect(status(page)).toContainText('已重新定位本章工程。');
  await expect(odometer(page)).toHaveText('01/01');
  await expect(page.locator('.rd-empty')).toHaveCount(0);
});
