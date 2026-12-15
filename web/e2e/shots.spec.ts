// Design review screenshots (headless Edge, nothing on screen). Output: web/e2e/shots/*.png
import { expect, test, type Page } from '@playwright/test';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, imagesSettled, openWorkbench } from './helpers';

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), 'shots');
const PROJECTS = path.join(DATA, 'projects');
const ORDER = ['排练场的两句对白', '排练场（校对稿）', '修锁铺的一天', '义演之夜', '第42话 雨夜的约定'];

async function shoot(page: Page, name: string) {
  await imagesSettled(page);
  await page.mouse.move(1, 899);
  await page.waitForTimeout(250); // let pointer-driven leaf/tab motion finish
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) });
}

async function theme(page: Page, value: 'light' | 'dark') {
  if ((await page.locator('html').getAttribute('data-theme')) !== value) await page.keyboard.press('Control+Shift+T');
  await expect(page.locator('html')).toHaveAttribute('data-theme', value);
}

test.describe.configure({ mode: 'serial' });

test.beforeAll(async () => {
  // A known recent order, whatever earlier tests opened.
  for (const name of ORDER) await api('POST', '/api/projects/open', { path: path.join(PROJECTS, `${name}.comicproj`) });
  await api('POST', '/api/session/close');
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoContinue: true, autoFind: true });
});

test('home', async ({ page }) => {
  await openWorkbench(page);
  await expect(page.locator('.spec-page img')).toHaveCount(2);
  await shoot(page, '01-home-light');
  await theme(page, 'dark');
  await shoot(page, '02-home-dark');
  await theme(page, 'light');
});

test('shelf', async ({ page }) => {
  await openWorkbench(page);
  await page.getByRole('tab', { name: /作品书架/ }).click();
  await page.locator('.row.book .row-main').first().click();
  await shoot(page, '03-shelf-light');
  await theme(page, 'dark');
  await shoot(page, '04-shelf-dark');
  await theme(page, 'light');
});

test('narrow window keeps the ledger whole', async ({ page }) => {
  await page.setViewportSize({ width: 1024, height: 720 });
  await openWorkbench(page);
  await expect(page.locator('.specimen')).toBeHidden();
  await shoot(page, '05-home-1024');
});

async function canvasSettled(page: Page) {
  await page.locator('.cv-page').waitFor();
  await page.waitForFunction(() => Array.from(document.querySelectorAll<HTMLImageElement>('.cv img')).every((i) => i.complete && i.naturalWidth > 0));
}

test('editor', async ({ page }) => {
  await api('PUT', '/api/prefs', { tint: true, foldRoles: true, foldLettering: true, railOpen: true, inspectorOpen: true });
  await openWorkbench(page);
  await page.locator('.row', { hasText: '第42话' }).first().locator('.row-main').click();
  await canvasSettled(page);
  await shoot(page, '06-editor-light');
  await theme(page, 'dark');
  await shoot(page, '07-editor-dark');
  await theme(page, 'light');

  // A line chosen: 03 対白 · 04 角色 · 05 嵌字, its outline and vertex handles on the page.
  await page.locator('.insp-list .ln').nth(2).click();
  await expect(page.locator('#f-translation')).toBeVisible();
  await shoot(page, '12-editor-line-light');
  await theme(page, 'dark');
  await shoot(page, '13-editor-line-dark');
  await theme(page, 'light');

  // The right-click menu of a dialogue.
  const outline = (await page.locator('.cv-outline.selected').boundingBox())!;
  await page.mouse.click(outline.x + outline.width / 2, outline.y + outline.height / 2, { button: 'right' });
  await expect(page.getByRole('menu')).toBeVisible();
  await page.screenshot({ path: path.join(SHOTS, '14-editor-menu.png') });
  await page.keyboard.press('Escape');

  // Cut mode, tint off, zoomed in with the night rulers.
  await page.locator('.cv').focus();
  await page.keyboard.press('T');
  await page.keyboard.press('C');
  await page.keyboard.press('Control+=');
  await page.keyboard.press('Control+=');
  await theme(page, 'dark');
  await page.waitForTimeout(150);
  await page.screenshot({ path: path.join(SHOTS, '15-editor-cut-dark.png') });
  await page.keyboard.press('Escape');
  await page.keyboard.press('T');
  await theme(page, 'light');
  await api('PUT', '/api/prefs', { foldRoles: false, foldLettering: false });
  await api('POST', '/api/session/close');
});

test('series import sheet', async ({ page }) => {
  await openWorkbench(page);
  page.once('dialog', (dialog) => dialog.accept(path.join(DATA, 'raw', '灯下的修锁铺')));
  await page.getByRole('button', { name: '导入文件夹…' }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await shoot(page, '08-import-sheet');
  await page.keyboard.press('Escape');
});

test('command palette', async ({ page }) => {
  await openWorkbench(page);
  await theme(page, 'dark');
  await page.keyboard.press('Control+K');
  await page.getByRole('combobox').fill('导入');
  await shoot(page, '09-palette-dark');
  await page.keyboard.press('Escape');
  await theme(page, 'light');
});

test('title bar details', async ({ page }) => {
  await openWorkbench(page);
  const bar = page.locator('.titlebar');
  await page.locator('.wc.close').hover();
  await page.waitForTimeout(150);
  await bar.screenshot({ path: path.join(SHOTS, '10-titlebar-close-hover.png') });
  await theme(page, 'dark');
  await page.locator('.wc.close').hover();
  await page.waitForTimeout(150);
  await bar.screenshot({ path: path.join(SHOTS, '11-titlebar-dark.png') });
  await theme(page, 'light');
});
