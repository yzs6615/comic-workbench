// Phase 4c — 排版细活 against the real service.
// * 长短译文试排: both versions lettered in the same bubble on its page, the hand-made short version
//   protected, a WorkBuddy reply tried out before anything is saved, Ctrl+Enter adopts.
// * 字太小 · 检查整章: every lettered line measured; ↑/↓ in 0ms, Enter compares the line's two
//   versions and the list comes back measured again.
// * 拟声词图层: the capsule's menu, the editor docked at the right with the page previewing the
//   draft in place, a new effect circled on the canvas, the layer hidden and an effect deleted.
// Each sample is copied for this file.
import { expect, test, type Page } from '@playwright/test';
import { copyFileSync, existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, imagesSettled, openWorkbench } from './helpers';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SHOTS = path.join(HERE, 'shots');
const SAMPLES = path.resolve(HERE, '../../样例');
const VARIANTS = path.join(DATA, 'projects', 'e2e 长短译文.comicproj');
const ROLES = path.join(DATA, 'projects', 'e2e 试排候选.comicproj');
const EFFECTS = path.join(DATA, 'projects', 'e2e 拟声词.comicproj');
// Opening three chapters here would push the home tests' sample off the eight-line recent list.
const WORKBENCH = path.join(DATA, 'settings', 'Workbench.ini');
let workbenchBefore: string | null = null;

interface Bubble { id: number; translation: string; points: [number, number][]; writing: 'horizontal' | 'vertical'; gen: { mode: string }; fit: { columns?: boolean } | null }
interface Detail { page: { id: number; width: number; height: number }; bubbles: Bubble[]; effects: { count: number; visible: boolean } }
interface Effect { id: number; text: string; visible: boolean; x: number; y: number; width: number; height: number; color: string }

test.describe.configure({ mode: 'serial' });

test.beforeAll(() => {
  workbenchBefore = existsSync(WORKBENCH) ? readFileSync(WORKBENCH, 'utf8') : null;
  copyFileSync(path.join(SAMPLES, '长短译文校对', '排练场-长短译文.comicproj'), VARIANTS);
  copyFileSync(path.join(SAMPLES, '看图校对', '排练场-看图校对.comicproj'), ROLES);
  copyFileSync(path.join(SAMPLES, '独立拟声词图层', '义演之夜-独立拟声词.comicproj'), EFFECTS);
});

test.afterAll(async () => {
  await api('POST', '/api/session/close').catch(() => undefined);
  for (const file of [VARIANTS, ROLES, EFFECTS]) rmSync(file, { force: true });
  await api('PUT', '/api/prefs', { theme: 'light' });
  if (workbenchBefore === null) rmSync(WORKBENCH, { force: true });
  else writeFileSync(WORKBENCH, workbenchBefore, 'utf8');
});

let pages: number[] = [];

async function open(page: Page, file: string, theme: 'light' | 'dark') {
  await api('PUT', '/api/prefs', {
    theme, largeText: false, autoFind: false, autoContinue: false, railOpen: true, inspectorOpen: true, foldLettering: true,
  });
  const session = await api<{ pages: { id: number }[] }>('POST', '/api/projects/open', { path: file });
  pages = session.pages.map((p) => p.id);
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
}

const detail = (id: number) => api<Detail>('GET', `/api/session/pages/${id}`);
const effects = async (id: number) => (await api<{ effects: Effect[]; visible: boolean }>('GET', `/api/session/pages/${id}/effects`));

async function screen(page: Page, x: number, y: number) {
  return page.evaluate(([px, py]) => {
    const stage = document.querySelector<HTMLElement>('.cv-stage')!;
    const m = new DOMMatrixReadOnly(getComputedStyle(stage).transform);
    const box = document.querySelector('.cv')!.getBoundingClientRect();
    return { x: box.left + m.e + px * m.a, y: box.top + m.f + py * m.a };
  }, [x, y]);
}

async function clickBubble(page: Page, bubble: Bubble) {
  const xs = bubble.points.map((p) => p[0]);
  const ys = bubble.points.map((p) => p[1]);
  const at = await screen(page, (Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2);
  await page.mouse.click(at.x, at.y);
}

async function palette(page: Page, words: string) {
  await page.keyboard.press('Control+k');
  await page.locator('.palette input').fill(words);
  await page.keyboard.press('Enter');
}

const settle = (page: Page) => page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));

test('长短译文试排 letters both versions in the bubble and adopts the short one by choice', async ({ page }) => {
  await open(page, VARIANTS, 'light');
  const before = await detail(pages[0]);
  const first = before.bubbles[0];
  await clickBubble(page, first);
  await page.getByRole('button', { name: '长短译文试排…' }).click();

  const sheet = page.getByRole('dialog', { name: '长短译文试排' });
  await expect(sheet).toBeVisible();
  await expect(sheet.locator('.va-plate svg image')).toHaveCount(3);       // the page, the other line, this draft
  await expect(sheet.getByLabel('完整译文', { exact: true })).toHaveValue(first.translation);
  await expect(sheet.locator('.va-info')).toContainText('人工精简稿受保护');
  await expect(sheet.locator('.va-info')).toContainText('当前采用：完整稿');
  await expect(sheet.getByRole('button', { name: '用模型生成…' })).toBeDisabled();
  await expect(sheet.getByRole('button', { name: '用 WorkBuddy 生成…' })).toBeDisabled();
  const fits = sheet.locator('.va-fit');
  await expect(fits.nth(0)).toHaveText(/^\d+ px · \d+ 行$/);
  await expect(fits.nth(1)).toHaveText(/^\d+ px · \d+ 行$|^未能完整排入$/);
  await expect(sheet.getByRole('button', { name: /采用预览版本/ })).toBeDisabled();  // the full one is already in use

  // Picking the short version letters it in the plate; nothing is saved yet.
  await sheet.getByRole('radio', { name: /精简译文/ }).click();
  await expect(sheet.locator('.va-tag')).toHaveText('试排 · 精简译文');
  await expect(sheet.getByRole('button', { name: /采用预览版本/ })).toBeEnabled();
  await settle(page);
  await page.waitForFunction(() => Array.from(document.querySelectorAll('.va-plate image')).length === 3);
  await imagesSettled(page);
  await page.screenshot({ path: path.join(SHOTS, '34-variants-light.png') });
  expect((await detail(pages[0])).bubbles[0].translation).toBe(first.translation);

  // A typed short version is a hand edit; Ctrl+Enter adopts it and the page answers.
  const short = sheet.getByLabel('精简译文', { exact: true });
  await short.fill('海报写着八点开场，灯光台的钟却快了十分钟。');
  await expect(fits.nth(1)).toHaveText(/^\d+ px · \d+ 行$/);
  await short.press('Control+Enter');
  await expect(sheet).toBeHidden();
  await expect.poll(async () => (await detail(pages[0])).bubbles[0].translation).toBe('海报写着八点开场，灯光台的钟却快了十分钟。');
  await expect(page.locator('#f-translation')).toHaveValue('海报写着八点开场，灯光台的钟却快了十分钟。');

  // Back to the full version, from the palette this time.
  await palette(page, '长短译文');
  await expect(sheet.locator('.va-info')).toContainText('当前采用：精简稿');
  await sheet.getByRole('radio', { name: /完整译文/ }).click();
  await page.keyboard.press('Control+Enter');
  await expect(sheet).toBeHidden();
  await expect.poll(async () => (await detail(pages[0])).bubbles[0].translation).toBe(first.translation);
});

test('a WorkBuddy short candidate is tried out first, kept only when saved', async ({ page }) => {
  await open(page, ROLES, 'light');
  const d = await detail(pages[0]);
  const line = d.bubbles[3];                                   // B4: a machine draft with no short version
  await clickBubble(page, line);
  await palette(page, '长短译文');
  const sheet = page.getByRole('dialog', { name: '长短译文试排' });
  await expect(sheet.locator('.va-fit').nth(1)).toHaveText('—');
  await sheet.getByRole('button', { name: '用 WorkBuddy 生成…' }).click();

  const wb = page.getByRole('dialog', { name: '从 WorkBuddy 获取精简候选' });
  await expect(wb.getByLabel('文字提示')).toHaveValue(/short/);
  await wb.getByLabel('WorkBuddy 的回复').fill('{"answer":"太长了"}');
  await wb.getByRole('button', { name: '试排回复' }).click();
  await expect(wb.locator('.ro-sheet-note')).toHaveText('精简稿回复只应包含一个 short 字段。');
  // A pasted reply is not lost to Esc: closing asks first, and 继续试排 brings it back as it was.
  await page.keyboard.press('Escape');
  const askShort = page.getByRole('dialog', { name: '放弃粘贴的回复？' });
  await expect(askShort).toBeVisible();
  await askShort.getByRole('button', { name: '继续试排' }).click();
  await expect(wb.getByLabel('WorkBuddy 的回复')).toHaveValue('{"answer":"太长了"}');
  await wb.getByLabel('WorkBuddy 的回复').fill('```json\n{"short":"她不肯呢？"}\n```');
  await wb.getByRole('button', { name: '试排回复' }).click();

  await expect(sheet.getByLabel('精简译文', { exact: true })).toHaveValue('她不肯呢？');
  await expect(sheet.locator('.va-status')).toHaveText('候选已就绪。请核对称呼、语气和前后文线索，再决定是否采用。');
  await expect(sheet.locator('.va-tag')).toHaveText('试排 · 精简译文');
  await expect(sheet.locator('.va-fit').nth(1)).toHaveText(/^\d+ px · \d+ 行$/);
  expect((await detail(pages[0])).bubbles[3].translation).toBe(line.translation);

  // Leaving with an unsaved candidate asks first; 仅保存精简候选 keeps it without adopting it.
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: '放弃精简稿修改？' })).toBeVisible();
  await page.getByRole('button', { name: '继续试排' }).click();
  await sheet.getByRole('button', { name: '仅保存精简候选' }).click();
  await expect(sheet.locator('.va-status')).toHaveText('精简候选已保存。');
  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();
  const view = await api<{ short: string; active: string }>('GET', `/api/session/pages/${pages[0]}/bubbles/${line.id}/variants`);
  expect([view.short, view.active]).toEqual(['她不肯呢？', 'full']);
  expect((await detail(pages[0])).bubbles[3].translation).toBe(line.translation);
});

test('字太小 lists the lines that read small; Enter compares them and the list is measured again', async ({ page }) => {
  await open(page, EFFECTS, 'dark');
  await page.locator('.rail-page').nth(1).click();
  await palette(page, '字太小');
  const sheet = page.getByRole('dialog', { name: '字太小 · 章节校对' });
  // This chapter is lettered at a comfortable size: nothing under 16 px or 80 % of the set size.
  await expect(sheet.locator('.sz-empty')).toHaveText('没有低于这两条标准的对白。', { timeout: 30_000 });
  await expect(sheet.locator('.ro-sheet-note')).toHaveText('共 14 句有译文，0 句需要校对。字号使用原图像素。');
  await expect(sheet.getByRole('button', { name: '在气泡里比较两版…' })).toBeDisabled();

  // A stricter floor lists the lines under it, smallest share of the set size first.
  await sheet.getByRole('textbox', { name: '实际字号下限' }).fill('40');
  await expect(sheet.locator('.sz-body .sz-row').first()).toBeVisible();
  const all = await sheet.locator('.sz-body .sz-row').count();
  expect(all).toBeGreaterThan(1);
  await expect(sheet.locator('.ro-sheet-note')).toHaveText(`共 14 句有译文，${all} 句需要校对。字号使用原图像素。`);
  await sheet.getByRole('button', { name: '实际字号下限减小' }).click();
  await expect(sheet.getByRole('textbox', { name: '实际字号下限' })).toHaveValue('39');

  await sheet.locator('.sz-body').focus();
  await page.keyboard.press('ArrowDown');
  const second = sheet.locator('.sz-body .sz-row').nth(Math.min(1, all - 1));
  await expect(second).toHaveAttribute('aria-selected', 'true');
  expect(await page.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running').length)).toBe(0);
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '35-sizes-dark.png') });

  const where = await second.locator('[role="gridcell"]').first().textContent();
  await page.keyboard.press('Enter');
  const variants = page.getByRole('dialog', { name: '长短译文试排' });
  await expect(variants).toBeVisible();
  await expect(sheet).toBeHidden();
  await page.keyboard.press('Escape');
  await expect(variants).toBeHidden();
  await expect(sheet).toBeVisible();
  await expect(sheet.locator('.sz-body')).toBeFocused();
  await expect(sheet.locator('.sz-body .sz-row').filter({ hasText: where ?? '' })).toHaveCount(1);

  // 按原文定字号: the original lettering measured page by page with the real detector; one click puts it back.
  const fit = sheet.locator('.sz-fit');
  await expect(fit.locator('p')).toContainText('手动改过字号的句子不动');
  await fit.getByRole('button', { name: '按原文定字号' }).click();
  // This sample's art carries no original lettering, so every line is reported as not measured.
  await expect(fit.locator('p')).toHaveText(/^(已按原文调整 \d+ 句的字号|量完了，没有需要调整的句子)/, { timeout: 60_000 });
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '35b-sizes-original-dark.png') });
  const restore = fit.getByRole('button', { name: '恢复原字号' });
  if (await restore.count()) {
    await restore.click();
    await expect(fit.locator('p')).toContainText(/已恢复 \d+ 句的原字号/);
  }
  await expect(fit.getByRole('button', { name: '按原文定字号' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(sheet).toBeHidden();
});

test('竖排: a line turned by hand reads right to left; the whole chapter follows the original', async ({ page }) => {
  await open(page, ROLES, 'light');
  const before = await detail(pages[0]);
  expect(new Set(before.bubbles.map((b) => b.writing))).toEqual(new Set(['horizontal']));
  const line = before.bubbles.find((b) => b.translation.startsWith('把账本'))!;   // the one tall enough for columns
  await clickBubble(page, line);
  const group = page.getByRole('radiogroup', { name: '排版方向' });
  await expect(group.getByRole('radio', { name: '横排' })).toHaveAttribute('aria-checked', 'true');

  await group.getByRole('radio', { name: '竖排' }).click();
  await expect(group.getByRole('radio', { name: '竖排' })).toHaveAttribute('aria-checked', 'true');
  await expect(page.locator('.insp .fit').first()).toContainText(/\d+ 列/);
  await expect.poll(async () => (await detail(pages[0])).bubbles.find((b) => b.id === line.id)!.writing).toBe('vertical');
  // Switching is instant: no transition runs on the toggle.
  expect(await page.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running').length)).toBe(0);
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '36-vertical-light.png') });

  await expect(page.getByRole('radiogroup', { name: '排版方向' }).locator('.field-label')).toHaveText('排版方向 · 手动');

  // The whole chapter as the original runs: this sample's art is lettered in lines, so nothing stands up,
  // and the line turned by hand is left as it is.
  await palette(page, '整章按原文方向排');
  await expect(page.locator('.sb-message')).toHaveText(/^(整章的排版方向已经和原文一致|已按原文方向排好)/, { timeout: 60_000 });
  const followed = (await detail(pages[0])).bubbles;
  expect(followed.find((b) => b.id === line.id)!.writing).toBe('vertical');
  expect(followed.filter((b) => b.id !== line.id).every((b) => b.writing === 'horizontal')).toBe(true);

  // A wide, low balloon turned by hand stays in lines while its columns would be stubby, and says so.
  const wide = followed.find((b) => b.translation.startsWith('你真要'))!;
  await clickBubble(page, wide);
  await group.getByRole('radio', { name: '竖排' }).click();
  await expect(page.locator('.insp .fit').first()).toContainText('气泡太扁，竖排每列不到三个字，暂按横排。');
  await settle(page);
  await page.screenshot({ path: path.join(SHOTS, '36b-vertical-wide-light.png') });
  await group.getByRole('radio', { name: '横排' }).click();
  await clickBubble(page, line);
  await group.getByRole('radio', { name: '横排' }).click();
  await expect.poll(async () => (await detail(pages[0])).bubbles.find((b) => b.id === line.id)!.writing).toBe('horizontal');
});

test('拟声词图层: edited in place, circled on the canvas, hidden and deleted', async ({ page }) => {
  await open(page, EFFECTS, 'dark');
  await page.locator('.rail-page').nth(1).click();
  const pageId = pages[1];
  await expect(page.locator('.cv-layer[src*="effects.png"]')).toHaveCount(1);
  const button = page.getByRole('button', { name: '拟声词图层 · 2' });
  await expect(button.locator('.cap-badge')).toHaveText('2');

  await button.click();
  const menu = page.getByRole('menu', { name: '拟声词图层' });
  await expect(menu.locator('.menu-heading')).toHaveText(['沙沙……', '滴答']);
  await menu.getByRole('menuitem', { name: '编辑文字和样式…' }).first().click();

  // Docked at the right: the page stays in view and shows the draft as it is typed.
  const sheet = page.getByRole('dialog', { name: '编辑拟声词' });
  await expect(sheet).toBeVisible();
  await expect(sheet.getByLabel('拟声词文字')).toHaveValue('沙沙……');
  await expect(page.locator('.cv-effect-box')).toHaveCount(1);
  const shown = await page.locator('.cv-layer[src*="effects.png"]').getAttribute('src');
  await sheet.getByLabel('拟声词文字').fill('哗啦啦');
  await sheet.getByRole('radio', { name: '纸白' }).click();
  await expect.poll(() => page.locator('.cv-layer[src*="effects.png"]').getAttribute('src')).not.toBe(shown);
  expect((await effects(pageId)).effects[0].text).toBe('沙沙……');                    // nothing saved yet
  await settle(page);
  await imagesSettled(page);
  await page.screenshot({ path: path.join(SHOTS, '36-effect-dark.png') });
  await page.keyboard.press('Control+Enter');
  await expect(sheet).toBeHidden();
  await expect(page.getByRole('status').filter({ hasText: '本地服务' })).toContainText('拟声词图层已保存');
  const saved = (await effects(pageId)).effects[0];
  expect([saved.text, saved.color]).toEqual(['哗啦啦', '#ffffff']);
  await expect(page.locator('.cv-effect-box')).toHaveCount(0);

  // Circle a new one: its bounding box is where it goes.
  const d = await detail(pageId);
  await button.click();
  await page.getByRole('menuitem', { name: '圈选并添加拟声词…' }).click();
  const [x0, y0, x1, y1] = [d.page.width * 0.55, d.page.height * 0.08, d.page.width * 0.75, d.page.height * 0.14];
  const loop: [number, number][] = [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0 + 4]];
  const first = await screen(page, ...loop[0]);
  await page.mouse.move(first.x, first.y);
  await page.mouse.down();
  for (const p of loop.slice(1)) {
    const s = await screen(page, ...p);
    await page.mouse.move(s.x, s.y, { steps: 4 });
  }
  await page.mouse.up();
  await expect(sheet).toBeVisible();
  expect(Number(await sheet.getByLabel('左（原图像素）').inputValue())).toBeCloseTo(x0, -1);
  expect(Number(await sheet.getByLabel('宽（原图像素）').inputValue())).toBeCloseTo(x1 - x0, -1);
  await expect(sheet.getByRole('button', { name: /保存/ })).toBeDisabled();
  await sheet.getByLabel('拟声词文字').fill('砰');
  await sheet.getByRole('button', { name: /保存/ }).click();
  await expect(sheet).toBeHidden();
  await expect.poll(async () => (await effects(pageId)).effects.map((e) => e.text)).toEqual(['哗啦啦', '滴答', '砰']);
  await expect(page.getByRole('button', { name: '拟声词图层 · 3' })).toBeVisible();

  // The whole layer hidden: the canvas and the export leave it out.
  await page.getByRole('button', { name: '拟声词图层 · 3' }).click();
  await page.getByRole('menuitemcheckbox', { name: '显示整个拟声词图层' }).click();
  await expect(page.getByRole('button', { name: '拟声词图层 · 已隐藏' })).toHaveAttribute('data-hidden', '');
  await expect(page.locator('.cv-layer[src*="effects.png"]')).toHaveCount(0);
  await palette(page, '显示或隐藏拟声词图层');
  await expect(page.locator('.cv-layer[src*="effects.png"]')).toHaveCount(1);

  // Deleting asks first, naming the effect.
  await page.getByRole('button', { name: '拟声词图层 · 3' }).click();
  await page.getByRole('menuitem', { name: '删除拟声词…' }).last().click();
  const ask = page.getByRole('dialog', { name: '删除拟声词' });
  await expect(ask).toContainText('删除「砰」？');
  await ask.getByRole('button', { name: '删除', exact: true }).click();
  await expect.poll(async () => (await effects(pageId)).effects.map((e) => e.text)).toEqual(['哗啦啦', '滴答']);
});
