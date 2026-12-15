// End-to-end: the built UI against the real local service and real .comicproj files.
import { expect, test } from '@playwright/test';
import path from 'node:path';
import { DATA } from './global-setup';
import { api, openWorkbench, server } from './helpers';

const RAW = path.join(DATA, 'raw', '灯下的修锁铺');

test.beforeEach(async () => {
  await api('POST', '/api/session/close');
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false });
});

test('first paint already carries the saved theme (no flash)', async () => {
  const { origin } = server();
  await api('PUT', '/api/prefs', { theme: 'dark' });
  const html = await (await fetch(`${origin}/`)).text();
  expect(html).toContain('data-theme="dark"');
  expect(html).toMatch(/data-theme="?dark"?\]\s*\{\s*background:\s*#111113/i);
  await api('PUT', '/api/prefs', { theme: 'light' });
  expect(await (await fetch(`${origin}/`)).text()).toContain('data-theme="light"');
});

test('Ctrl+Shift+T switches day/night in one frame and remembers it', async ({ page }) => {
  await openWorkbench(page);
  const root = page.locator('html');
  await expect(root).toHaveAttribute('data-theme', 'light');
  await page.keyboard.press('Control+Shift+T');
  await expect(root).toHaveAttribute('data-theme', 'dark');
  // Keyboard switch: the leaf jumps (0ms) — no animation is left running anywhere in the title bar.
  const running = await page.evaluate(() =>
    document.getAnimations().filter((a) => (a.effect as KeyframeEffect | null)?.target?.closest?.('.titlebar')).length,
  );
  expect(running).toBe(0);
  await expect(root).not.toHaveClass(/theme-switching/);
  expect((await api<{ prefs: { theme: string } }>('GET', '/api/bootstrap')).prefs.theme).toBe('dark');
  await page.getByRole('tab', { name: '原稿' }).click();
  await expect(root).toHaveAttribute('data-theme', 'light');
});

test('window buttons only appear inside the desktop shell (or ?chrome=1 previews)', async ({ page }) => {
  await openWorkbench(page, { chrome: false });
  await expect(page.locator('.window-controls')).toHaveCount(0);
  await openWorkbench(page, { chrome: true });
  await expect(page.locator('.window-controls .wc')).toHaveCount(3);
});

test('recent list opens a real project and the title bar follows', async ({ page }) => {
  await openWorkbench(page);
  const row = page.locator('.row', { hasText: '修锁铺的一天' }).first();
  await expect(row).toBeVisible();
  await row.locator('.row-main').click();
  await expect(page.locator('.tb-crumb .here')).toHaveText('修锁铺的一天');
  await expect(page.locator('.rail-page')).toHaveCount(3);
  await expect(page.locator('.steps .step')).toHaveCount(5);
  await page.locator('.tb-crumb button', { hasText: '首页' }).click();
  await expect(page.locator('.home')).toBeVisible();
  await expect(page.locator('.tb-crumb')).toContainText('返回「修锁铺的一天」');
});

test('shelf lists the imported series and resumes a chapter', async ({ page }) => {
  await openWorkbench(page);
  await page.getByRole('tab', { name: /作品书架/ }).click();
  const book = page.locator('.row.book', { hasText: '灯下的修锁铺' });
  await expect(book).toContainText('共 3 章');
  await book.locator('.row-main').click();
  await expect(book.locator('.chapters li')).toHaveCount(3);
  // 阅读 opens the bilingual reader where the book was left; the pen opens a chapter in the editor.
  await book.locator('.row-resume').click();
  await expect(page.locator('.reader')).toBeVisible();
  await expect(page.locator('.rd-chapter')).toContainText('第01话');
  await page.keyboard.press('Escape');
  await expect(book.locator('.chapters li')).toHaveCount(3);
  await book.locator('.chapters li').first().hover();
  await book.getByRole('button', { name: /在编辑器中打开《第01话/ }).click();
  await expect(page.locator('.editor')).toBeVisible();
  await expect(page.locator('.tb-crumb .here')).toContainText('第01话');
});

test('试用示例 opens the practice chapter with its notice', async ({ page }) => {
  await openWorkbench(page);
  await page.getByRole('button', { name: '试用示例' }).click();
  await expect(page.locator('.editor')).toBeVisible();
  await expect(page.locator('.toast')).toContainText('练习已单独保存');
  expect((await page.locator('.rail-page').count())).toBeGreaterThan(0);
});

test('导入文件夹 on a series folder asks first, Esc cancels', async ({ page }) => {
  await openWorkbench(page);
  page.once('dialog', (dialog) => dialog.accept(RAW));
  await page.getByRole('button', { name: '导入文件夹…' }).click();
  const sheet = page.getByRole('dialog');
  await expect(sheet).toContainText('共 3 章');
  await expect(sheet.locator('.chapter-plan > li')).toHaveCount(3);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
});

test('导入图片 creates a chapter from the chosen pages in name order', async ({ page }) => {
  await openWorkbench(page);
  const folder = path.join(RAW, '第02话 义演之夜');
  page.once('dialog', (dialog) => dialog.accept([path.join(folder, '002.png'), path.join(folder, '001.png')].join(';')));
  await page.keyboard.press('Control+I');
  await expect(page.locator('.editor')).toBeVisible();
  await expect(page.locator('.rail-page')).toHaveCount(2);
  await expect(page.locator('.toast')).toContainText('导入 2 页');
});

test('Ctrl+V with an image on the clipboard imports it as a new chapter', async ({ page }) => {
  await openWorkbench(page);
  const { origin, token } = server();
  await page.evaluate(async (url) => {
    const blob = await (await fetch(url)).blob();
    const data = new DataTransfer();
    data.items.add(new File([blob], 'image.png', { type: 'image/png' }));
    document.body.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true }));
  }, `${origin}/api/showcase/original.png?t=${token}`);
  await expect(page.locator('.editor')).toBeVisible();
  await expect(page.locator('.rail-page')).toHaveCount(1);
  await expect(page.locator('.tb-crumb .here')).toContainText('截图');
});

test('Ctrl+K palette filters commands and runs one from the keyboard', async ({ page }) => {
  await openWorkbench(page);
  await page.keyboard.press('Control+K');
  const input = page.getByRole('combobox');
  await expect(input).toBeFocused();
  await input.fill('书架');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('tab', { name: /作品书架/ })).toHaveAttribute('aria-selected', 'true');
});

test('Ctrl+Shift+L enlarges reading text and is remembered', async ({ page }) => {
  await openWorkbench(page);
  const save = page.waitForResponse((r) => r.url().includes('/api/prefs') && r.request().method() === 'PUT' && r.ok());
  await page.keyboard.press('Control+Shift+L');
  await expect(page.locator('html')).toHaveAttribute('data-large', 'true');
  await save;
  expect((await api<{ prefs: { largeText: boolean } }>('GET', '/api/bootstrap')).prefs.largeText).toBe(true);
  await page.keyboard.press('Control+Shift+L');
  await expect(page.locator('html')).toHaveAttribute('data-large', 'false');
});

test('the auto-continue seal and auto-find switch save shared preferences', async ({ page }) => {
  await openWorkbench(page);
  const seal = page.locator('.seal');
  const before = await seal.getAttribute('aria-pressed');
  // The switch turns at once; the preference is saved by the request that follows. Wait for that
  // save (not just the look of the switch) before reading it back.
  const saved = () => page.waitForResponse((r) => r.url().includes('/api/prefs') && r.request().method() === 'PUT' && r.ok());
  let save = saved();
  await seal.click();
  await expect(seal).toHaveAttribute('aria-pressed', before === 'true' ? 'false' : 'true');
  await save;
  const sw = page.getByRole('switch', { name: '导入后自动找对白' });
  const was = await sw.getAttribute('aria-checked');
  save = saved();
  await sw.click();
  await expect(sw).toHaveAttribute('aria-checked', was === 'true' ? 'false' : 'true');
  await save;
  const prefs = (await api<{ prefs: { autoContinue: boolean; autoFind: boolean } }>('GET', '/api/bootstrap')).prefs;
  expect(prefs.autoContinue).toBe(before !== 'true');
  expect(prefs.autoFind).toBe(was !== 'true');
  save = saved();
  await seal.click();
  await save;
  save = saved();
  await sw.click();
  await save;
});
