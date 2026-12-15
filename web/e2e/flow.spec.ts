// Phase 4e — the title bar's five steps open the desktop window's FlowBar menus, and the actions
// that had no way in yet: 本页已人工核对, 定稿并指定语言…, 本页机器草稿全部定稿, 下一处原文疑点,
// 所选生成字层改用本地嵌字, 导入后自动找对白. The sample is copied for this file.
import { expect, test, type Page } from '@playwright/test';
import { copyFileSync, existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SHOTS = path.join(HERE, 'shots');
const SAMPLES = path.resolve(HERE, '../../样例');
const CHAPTER = path.join(DATA, 'projects', 'e2e 流程菜单.comicproj');
const WORKBENCH = path.join(DATA, 'settings', 'Workbench.ini');
let workbenchBefore: string | null = null;

interface Bubble { id: number; state: string; language: string; translation: string }
interface Detail { page: { id: number }; bubbles: Bubble[] }

test.describe.configure({ mode: 'serial' });

test.beforeAll(() => {
  workbenchBefore = existsSync(WORKBENCH) ? readFileSync(WORKBENCH, 'utf8') : null;
  copyFileSync(path.join(SAMPLES, '独立拟声词图层', '义演之夜-独立拟声词.comicproj'), CHAPTER);
});

test.afterAll(async () => {
  await api('POST', '/api/session/close').catch(() => undefined);
  rmSync(CHAPTER, { force: true });
  await api('PUT', '/api/prefs', { theme: 'light', autoFind: false, reviewMode: 'anomalies' });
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
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
}

const detail = (id: number) => api<Detail>('GET', `/api/session/pages/${id}`);
const message = (page: Page) => page.locator('.sb-message');
const step = (page: Page, name: string) => page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: new RegExp(`^${name}`) });

async function choose(page: Page, stepName: string, item: string) {
  await step(page, stepName).click();
  const pattern = new RegExp(`^${item.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`);
  await page.getByRole('menu', { name: stepName }).locator('[role^="menuitem"]').filter({ hasText: pattern }).click();
}

test('each step opens its menu, as the desktop window’s FlowBar does', async ({ page }) => {
  await open(page, 'light');
  const expected: [string, string[]][] = [
    ['导入', ['导入图片…', '导入文件夹…', '粘贴截图或图片', '导入后自动找对白']],
    ['找对白', ['自动找对白 · 本页', '自动找对白 · 整章', '重新找对白 · 本页…', '重新找对白 · 整章…', '本页已人工核对，标记识别完成', 'Windows 文字识别 · 本页（逐条确认）…']],
    ['翻译', ['章节资料与人物关系…', '翻译对白…', '定稿并跳到下一句', '重译所选这句', '定稿并指定语言…', '所选生成字层改用本地嵌字', '查看翻译记录…']],
    ['校对', ['只看异常 · 原文疑点才停下', '全按建议 · 疑点自动改正', '逐句定稿 · 每句都确认', '下一处要看的对白', '整章校对与跨页回改…', '看图校对说话人与听话人…', '重译本页已改角色的对白…', '字太小 · 检查整章…', '整章按原文方向排（原文竖排的竖排）', '整章改为横排', '下一处原文疑点', '所选气泡的长短译文…', '本页机器草稿全部定稿']],
    ['导出', ['选择导出格式…', '导出整章图片 · 存到导出文件夹', '整章漫画包（CBZ）· 存到导出文件夹', '打开导出文件夹', '导出当前页…', '当前页拟声词透明图层（PNG）…', '整章漫画包（CBZ）· 另存到…']],
  ];
  for (const [name, items] of expected) {
    await step(page, name).click();
    const menu = page.getByRole('menu', { name });
    await expect(menu.locator('[role^="menuitem"]')).toHaveText(items.map((i) => new RegExp(`^✓?${i.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`)));
    await expect(step(page, name)).toHaveAttribute('aria-expanded', 'true');
    if (name === '翻译') {
      await page.waitForTimeout(100);
      await page.screenshot({ path: path.join(SHOTS, '40-flow-menu-light.png') });
    }
    await page.keyboard.press('Escape');
    await expect(menu).toBeHidden();
  }

  // 导入后自动找对白: the same setting as the home page's switch.
  await choose(page, '导入', '导入后自动找对白');
  await expect.poll(async () => (await api<{ prefs: { autoFind: boolean } }>('GET', '/api/bootstrap')).prefs.autoFind).toBe(true);
  await step(page, '导入').click();
  await expect(page.getByRole('menuitemcheckbox', { name: '导入后自动找对白' })).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Escape');

  await choose(page, '找对白', '本页已人工核对，标记识别完成');
  await expect(message(page)).toContainText('本页已标记为人工核对完成。');
  await choose(page, '翻译', '定稿并指定语言…');
  await expect(message(page)).toContainText('先在画布或右栏选中一句对白。');

  // 操作指南 names the step menus; every key stays on one line.
  await page.locator('.cv').focus();
  await page.keyboard.press('F1');
  const guide = page.getByRole('dialog', { name: '操作指南与快捷键' });
  await expect(guide).toContainText('点按展开该步的菜单');
  const tall = await guide.locator('.help-grid dt').evaluateAll((els) => els.filter((e) => e.getBoundingClientRect().height > 22).map((e) => e.textContent));
  expect(tall).toEqual([]);
  await page.screenshot({ path: path.join(SHOTS, '42-help-light.png') });
  await page.keyboard.press('Escape');
});

test('校对方式: only anomalies wait by default; 逐句定稿 brings back the line-by-line task', async ({ page }) => {
  await open(page, 'light');
  // The sample's drafts hold no doubt: under 只看异常 nothing waits once it is all translated, so the
  // capsule offers what the chapter needs next, never 定位待校对句.
  await expect(page.locator('.cap-main')).not.toContainText('定位待校对句');
  await step(page, '校对').click();
  await expect(page.getByRole('menuitemcheckbox', { name: '只看异常 · 原文疑点才停下' })).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Escape');
  await choose(page, '校对', '逐句定稿 · 每句都确认');
  await expect(message(page)).toContainText('校对方式：逐句定稿');
  await expect.poll(async () => (await api<{ prefs: { reviewMode: string } }>('GET', '/api/bootstrap')).prefs.reviewMode).toBe('every');
  await choose(page, '校对', '全按建议 · 疑点自动改正');
  await expect(message(page)).toContainText('校对方式：全按建议');
  await choose(page, '校对', '只看异常 · 原文疑点才停下');
  await expect(message(page)).toContainText('校对方式：只看异常');
  await expect.poll(async () => (await api<{ prefs: { reviewMode: string } }>('GET', '/api/bootstrap')).prefs.reviewMode).toBe('anomalies');
});

test('定稿并指定语言, 本页机器草稿全部定稿 and the local lettering fallback from the menus', async ({ page }) => {
  await open(page, 'dark');
  await page.getByRole('button', { name: '下一页（→）' }).click();
  await expect(page.locator('.cap-odometer b')).toHaveText('02');
  const before = await detail(pages[1]);
  const first = before.bubbles[0];
  expect(first.state).toBe('machine');
  await page.locator('.insp-list .ln').first().click();

  await choose(page, '翻译', '定稿并指定语言…');
  const sheet = page.getByRole('dialog', { name: '定稿并指定语言' });
  await expect(sheet.locator('.ca-line')).toContainText(first.translation);
  await expect(sheet.getByRole('radio', { name: '简体中文' })).toHaveAttribute('aria-checked', 'true');
  await sheet.getByRole('radio', { name: '繁體中文' }).click();
  await page.waitForTimeout(100);
  await page.screenshot({ path: path.join(SHOTS, '41-confirm-language-dark.png') });
  await sheet.getByRole('button', { name: '定稿' }).click();
  await expect(sheet).toBeHidden();
  await expect(message(page)).toContainText('已定稿，译文语言为繁體中文。Ctrl+Z 可撤回。');
  const confirmed = (await detail(pages[1])).bubbles[0];
  expect([confirmed.state, confirmed.language]).toEqual(['confirmed', 'zh-Hant']);

  await choose(page, '翻译', '所选生成字层改用本地嵌字');
  await expect(message(page)).toContainText('这句没有生成字层，已在使用本地嵌字。');

  await choose(page, '校对', '本页机器草稿全部定稿');
  await expect(message(page)).toContainText(`本页 ${before.bubbles.length - 1} 句机器草稿已定稿。Ctrl+Z 可撤回。`);
  expect((await detail(pages[1])).bubbles.every((b) => b.state === 'confirmed')).toBe(true);

  await choose(page, '校对', '下一处原文疑点');
  await expect(message(page)).toContainText('原文疑点');

  // Ctrl+K reaches the same actions.
  await page.keyboard.press('Control+k');
  await page.locator('.palette input').fill('标记识别完成');
  await expect(page.locator('.palette [role="option"]').first()).toContainText('本页已人工核对，标记识别完成');
  await page.keyboard.press('Escape');
});
