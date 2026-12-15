// Phase 4d — 页面处理 against the real service.
// * Windows 文字识别 · 本页（逐条确认）: the whole page read by the real Windows OCR, every line in a
//   reading order; lines over existing regions skipped; checked, reordered and corrected with the
//   keyboard in 0ms before they become dialogue.
// * 裁边与超分: the screenshot's frame suggested, the crop and the 2× upscale saved as a processed
//   version with the dialogue carried over; the upscale can be cancelled.
// * 切换图片版本: the capsule's 页面处理 menu back to the original.
// The sample is copied for this file.
import { expect, test, type Page } from '@playwright/test';
import { copyFileSync, existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SHOTS = path.join(HERE, 'shots');
const SAMPLES = path.resolve(HERE, '../../样例');
const CHAPTER = path.join(DATA, 'projects', 'e2e 页面处理.comicproj');
const WORKBENCH = path.join(DATA, 'settings', 'Workbench.ini');
let workbenchBefore: string | null = null;

interface Bubble { id: number; source: string; points: [number, number][] }
interface Detail { page: { id: number; width: number; height: number; version: number; versions: number[] }; bubbles: Bubble[] }

test.describe.configure({ mode: 'serial' });

test.beforeAll(() => {
  workbenchBefore = existsSync(WORKBENCH) ? readFileSync(WORKBENCH, 'utf8') : null;
  copyFileSync(path.join(SAMPLES, '独立拟声词图层', '义演之夜-独立拟声词.comicproj'), CHAPTER);
});

test.afterAll(async () => {
  await api('POST', '/api/session/close').catch(() => undefined);
  rmSync(CHAPTER, { force: true });
  await api('PUT', '/api/prefs', { theme: 'light' });
  if (workbenchBefore === null) rmSync(WORKBENCH, { force: true });
  else writeFileSync(WORKBENCH, workbenchBefore, 'utf8');
});

let pages: number[] = [];

async function open(page: Page, theme: 'light' | 'dark') {
  await api('PUT', '/api/prefs', {
    theme, largeText: false, autoFind: false, autoContinue: false, railOpen: true, inspectorOpen: true, foldLettering: true,
  });
  const session = await api<{ pages: { id: number }[] }>('POST', '/api/projects/open', { path: CHAPTER });
  pages = session.pages.map((p) => p.id);
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  await settle(page);
}

const detail = (id: number) => api<Detail>('GET', `/api/session/pages/${id}`);
const settle = (page: Page) => page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
const status = (page: Page, words: string) => page.getByRole('status').filter({ hasText: words });
const pageMenu = (page: Page) => page.locator('.cap-page');

test('Windows 文字识别 · 本页: every line confirmed, existing regions skipped', async ({ page }) => {
  await open(page, 'light');
  const before = await detail(pages[0]);
  expect(before.bubbles).toHaveLength(6);

  await pageMenu(page).click();
  const menu = page.getByRole('menu', { name: '页面处理' });
  await expect(menu).toContainText('第 1 页 · 原图');
  await expect(menu.getByRole('menuitem', { name: '裁边与超分…' })).toBeVisible();
  await menu.getByRole('menuitem', { name: 'Windows 文字识别 · 本页（逐条确认）…' }).click();

  const ask = page.getByRole('dialog', { name: 'Windows 文字识别 · 本页' });
  await ask.getByRole('radio', { name: /英语/ }).click();
  await ask.getByRole('button', { name: '识别本页' }).click();

  const room = page.getByRole('dialog', { name: '校对本页识别结果' });
  await expect(room).toBeVisible();
  await expect(room.locator('.rv-summary')).toHaveText(/识别\s*20\s*条.*已有区域\s*6\s*条/);
  const foot = room.locator('.rv-foot .ro-status');
  await expect(foot).toHaveText('将添加 14 条对白　跳过 6 条已有区域');
  const rows = room.getByRole('option');
  await expect(rows).toHaveCount(20);
  await expect(rows.nth(0)).toContainText('Benefit Night');
  await expect(rows.nth(1)).toContainText('Dialogue storyboard / 1 of 4');
  const blocked = rows.filter({ hasText: '已有区域 · The council inspector' });
  await expect(blocked).toHaveAttribute('aria-disabled', 'true');
  await expect(blocked.getByRole('checkbox')).toBeDisabled();

  // Right to left: the speaker labels of a row swap places.
  await room.getByRole('radio', { name: '同排从右到左' }).click();
  await expect(rows.nth(2)).toContainText('Mia');
  await expect(rows.nth(3)).toContainText('Vale');
  await room.getByRole('radio', { name: '同排从左到右' }).click();
  await expect(rows.nth(2)).toContainText('Vale');

  // Keyboard, 0ms: ↓ to the second line, Space leaves it out, Alt+↓ moves it below the next.
  const list = room.getByRole('listbox');
  await list.focus();
  await page.keyboard.press('ArrowDown');
  await expect(rows.nth(1)).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press(' ');
  await expect(rows.nth(1)).toHaveAttribute('data-state', 'off');
  await expect(foot).toHaveText('将添加 13 条对白　跳过 6 条已有区域');
  await page.keyboard.press('Alt+ArrowDown');
  await expect(rows.nth(2)).toContainText('Dialogue storyboard');
  await expect(rows.nth(2)).toHaveAttribute('aria-selected', 'true');
  await expect(rows.nth(1)).toContainText('Vale');

  // The first line corrected by hand.
  await rows.nth(0).click();
  await room.getByRole('textbox', { name: '这一行的原文' }).fill('BENEFIT NIGHT');
  await expect(rows.nth(0)).toContainText('BENEFIT NIGHT');
  await expect(room.locator('.oc-line[data-current]')).toHaveCount(1);
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '37-page-ocr-light.png') });

  await page.keyboard.press('Control+Enter');
  await expect(room).toBeHidden();
  await expect(status(page, '已添加 13 处原文。')).toBeVisible();
  const after = await detail(pages[0]);
  expect(after.bubbles).toHaveLength(19);
  const added = after.bubbles.slice(6).map((b) => b.source);
  expect(added.slice(0, 3)).toEqual(['BENEFIT NIGHT', 'Vale', 'Mia']);
  expect(added).not.toContain('Dialogue storyboard / 1 of 4');
  await expect(page.locator('.cv-outline.selected')).toHaveCount(1);
});

test('裁边与超分: the frame suggested, cropped and doubled as a processed version, then back to the original', async ({ page }) => {
  await open(page, 'dark');
  await page.getByRole('button', { name: '下一页（→）' }).click();
  await expect(page.locator('.cap-odometer b')).toHaveText('02');
  const before = await detail(pages[1]);
  expect([before.page.width, before.page.height, before.page.versions.length]).toEqual([1500, 2589, 1]);

  await pageMenu(page).click();
  await page.getByRole('menu', { name: '页面处理' }).getByRole('menuitem', { name: '裁边与超分…' }).click();
  const sheet = page.getByRole('dialog', { name: '裁边与超分' });
  await expect(sheet.getByRole('button', { name: '应用到当前页' })).toBeDisabled();
  await sheet.getByRole('switch', { name: '裁剪边框' }).click();
  await expect(sheet.getByText('已按截图边框建议裁边')).toBeVisible();
  for (const [edge, value] of [['左', '31'], ['上', '79'], ['右', '31'], ['下', '31']]) {
    await expect(sheet.getByRole('textbox', { name: `裁掉${edge}边` })).toHaveValue(value);
  }
  const facts = sheet.locator('.pp-facts');
  await expect(facts).toContainText('1500 × 2589');
  await expect(facts).toContainText('1438 × 2479');
  await sheet.getByRole('switch', { name: '本地 AI 超分 ×2（FSRCNN）' }).click();
  await expect(facts).toContainText('2876 × 4958');
  await expect(sheet.locator('.pp-tag')).toHaveText('1438 × 2479 → 2876 × 4958');
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '38-prepare-dark.png') });

  // Cancelled while the model runs: nothing saved.
  await sheet.getByRole('button', { name: '应用到当前页' }).click();
  await expect(sheet.locator('.pp-apply')).toHaveText(/超分中 \d+\/60/);
  await sheet.getByRole('button', { name: '取消处理' }).click();
  await expect(sheet).toBeHidden();
  expect((await detail(pages[1])).page.versions).toHaveLength(1);
  await expect.poll(async () => (await api<{ running: boolean }>('GET', '/api/prepare')).running).toBe(false);

  // Applied: the processed version replaces the page, its dialogue carried over.
  await pageMenu(page).click();
  await page.getByRole('menu', { name: '页面处理' }).getByRole('menuitem', { name: '裁边与超分…' }).click();
  await sheet.getByRole('switch', { name: '裁剪边框' }).click();
  await expect(sheet.getByRole('textbox', { name: '裁掉上边' })).toHaveValue('79');
  await sheet.getByRole('switch', { name: '本地 AI 超分 ×2（FSRCNN）' }).click();
  await sheet.getByRole('button', { name: '应用到当前页' }).click();
  await expect(sheet).toBeHidden({ timeout: 60_000 });
  await expect(status(page, '处理版已保存')).toBeVisible();
  const after = await detail(pages[1]);
  expect([after.page.width, after.page.height, after.page.versions.length]).toEqual([2876, 4958, 2]);
  expect(after.bubbles.length).toBe(before.bubbles.length);
  await expect(pageMenu(page)).toHaveAttribute('aria-label', '页面处理 · 处理版 1');
  await expect(pageMenu(page)).toHaveAttribute('data-processed', '');
  await expect(page.locator('.cv-page')).toHaveAttribute('width', '2876');

  // 切换图片版本: back to the original, its dialogue as it was.
  await pageMenu(page).click();
  const menu = page.getByRole('menu', { name: '页面处理' });
  await expect(menu.getByRole('menuitemcheckbox', { name: '处理版 1' })).toHaveAttribute('aria-checked', 'true');
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '39-page-versions-dark.png') });
  await menu.getByRole('menuitemcheckbox', { name: '原图' }).click();
  await expect(status(page, '已切换到原图。')).toBeVisible();
  const back = await detail(pages[1]);
  expect([back.page.width, back.page.version]).toEqual([1500, before.page.version]);
  expect(back.bubbles.map((b) => b.points)).toEqual(before.bubbles.map((b) => b.points));
  await expect(pageMenu(page)).toHaveAttribute('aria-label', '页面处理 · 原图');
});
