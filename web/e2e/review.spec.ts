// Phase 3b — 整章校对 against the real service: the 檢査 index opens the proof-reading room, the
// checklist strokes a line through only after a pointer save (a keyed save lands in 0ms), the
// draft letters live on the 译图 plate, unsaved drafts ask before they go, a foreshadowing pair
// keeps its secret out of the setup, and remembered wording is filed. Screens go to shots/.
import { expect, test, type Page } from '@playwright/test';
import { readdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), 'shots');

interface Bubble { id: number; translation: string; state: string; source: string }
interface Detail { page: { id: number }; bubbles: Bubble[] }

async function detail(): Promise<Detail> {
  const s = await api<{ session: { pages: { id: number }[] } }>('GET', '/api/session/state');
  return api<Detail>('GET', `/api/session/pages/${s.session.pages[0].id}`);
}

/** The practice chapter with both speakers named, so a final line has nothing left to check. */
async function practice(page: Page, theme: 'light' | 'dark') {
  // 逐句定稿: every machine draft is on the checklist, as the desktop ReviewDialog lists it.
  await api('PUT', '/api/prefs', { theme, largeText: false, autoFind: false, autoContinue: false, tint: true, railOpen: true, inspectorOpen: true, reviewMode: 'every' });
  await api('POST', '/api/projects/practice');
  const d = await detail();
  for (const b of d.bubbles) {
    await api('POST', `/api/session/pages/${d.page.id}/edit`, { op: 'update', id: b.id, fields: { speaker: '阿明', listener: '小林' } });
  }
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  return d;
}

const platesDecoded = (page: Page) =>
  page.waitForFunction(() => {
    const plates = [...document.querySelectorAll<HTMLImageElement>('.rv .cv-page')];
    return plates.length === 2 && plates.every((img) => img.complete && img.naturalWidth > 0);
  });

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

test.describe.configure({ mode: 'serial' });

const before = new Set(readdirSync(path.join(DATA, 'projects')));

test.afterAll(async () => {
  await api('POST', '/api/session/close');
  for (const name of readdirSync(path.join(DATA, 'projects'))) {
    if (!before.has(name) && name.startsWith('初次练习')) rmSync(path.join(DATA, 'projects', name), { force: true, recursive: true });
  }
  await api('PUT', '/api/prefs', { theme: 'light', autoFind: true, reviewMode: 'anomalies' });
});

test('檢査 opens the room: checklist, 原图 / 译图 with the live draft, strokes only after a pointer save', async ({ page }) => {
  const d = await practice(page, 'light');
  const check = page.locator('.v-index button', { hasText: '檢査' });
  await check.click();
  const room = page.getByRole('dialog', { name: '整章校对' });
  await expect(room).toBeVisible();
  await expect(check).toHaveAttribute('aria-current', 'true');
  await expect(room.locator('.rv-summary')).toContainText('2 句待核对');
  await expect(room.locator('.rv-summary')).toContainText('当前列表 2 句');
  const items = room.locator('.proof-list').getByRole('option');
  await expect(items).toHaveCount(2);
  await expect(items.first()).toHaveAttribute('aria-selected', 'true');
  await expect(items.first()).toHaveAttribute('aria-label', '第 1 页 · 1 句，机器稿待定稿');
  await expect(room.locator('.rv-issue')).toHaveText(['机器稿待定稿']);
  await expect(room.locator('.pf-title')).toHaveText(['原图', '译图']);
  await expect(room.locator('.pf-source')).toHaveText(['原文', '阿明   行こうか！']);
  await expect(room.locator('.pf-fit').first()).toHaveText('原图 · 滚轮缩放，拖动查看');
  await expect(room.locator('.pf-fit').nth(1)).toHaveText(/^\d+ px · \d+ 行$/);
  await expect(room.locator('.rv-save')).toContainText('定稿并继续');
  await expect(room.locator('.rv-message')).toHaveText('修改右侧译文后保存。需要改角色、原文或排版时，请回画布定位。');
  await expect(room.getByLabel('译图译文')).toBeFocused();
  await platesDecoded(page);
  await page.screenshot({ path: path.join(SHOTS, '21-review-light.png') });

  // The draft letters on the 译图 plate as it is typed; nothing is saved yet.
  const text = room.getByLabel('译图译文');
  await text.fill('我们出发吧！');
  await expect(room.locator('img.cv-layer[src*="draft.png"]')).toHaveCount(1);
  expect((await detail()).bubbles[0].translation).toBe('我们\n走吧！');
  // An unsaved draft asks before another line replaces it; Esc keeps it.
  await page.keyboard.press('Alt+ArrowDown');
  const ask = room.getByRole('alertdialog', { name: '未保存的修改' });
  await expect(ask).toContainText('放弃未保存的修改并继续？');
  await page.keyboard.press('Escape');
  await expect(ask).toHaveCount(0);
  await expect(room).toBeVisible();
  await expect(text).toHaveValue('我们出发吧！');

  // A pointer save: the line turns final and strokes itself through; the next line comes up.
  await recordMoves(page);
  await room.locator('.rv-save').click();
  await expect(room.locator('.rv-message')).toHaveText('已保存，继续核对下一句。');
  await expect(room.locator('.pl-item[data-done]')).toHaveCount(1);
  await expect.poll(async () => (await recordedMoves(page)).some((m) => m.includes('pl-text'))).toBe(true);
  await expect(room.locator('.pf-source').nth(1)).toHaveText('阿明   まだ終わってない');
  await expect(room.locator('.rv-summary')).toContainText('1 句待核对');
  // The finished line keeps its place, struck through, while the room is open.
  await expect(room.locator('.proof-list').getByRole('option').first()).toHaveAttribute('data-done', 'true');
  // A keyed save (Ctrl+Enter) of the untouched draft confirms it in 0ms: no stroke drawn.
  await page.waitForTimeout(700);
  await recordMoves(page);
  await page.keyboard.press('Control+Enter');
  await expect(room.locator('.pl-item[data-done]')).toHaveCount(2);
  await expect(room.locator('.rv-message')).toHaveText('已保存，已到列表末尾。');
  await expect(room.locator('.rv-summary')).toContainText('0 句待核对');
  await page.waitForTimeout(500);
  expect((await recordedMoves(page)).filter((m) => m.includes('pl-'))).toEqual([]);
  const after = await detail();
  expect(after.bubbles.map((b) => [b.translation, b.state])).toEqual([['我们出发吧！', 'manual'], ['还没\n结束呢', 'confirmed']]);

  // 回画布定位: back on the canvas at that line, the index on 頁次 again.
  await room.getByRole('button', { name: '回画布定位' }).click();
  await expect(room).toHaveCount(0);
  await expect(page.locator('.v-index button', { hasText: '頁次' })).toHaveAttribute('aria-current', 'true');
  await expect(page.locator('#f-translation')).toHaveValue('还没\n结束呢');
  expect(d.bubbles[0].id).toBe(after.bubbles[0].id);
});

test('a foreshadowing pair keeps its secret out of the setup; remembered wording is filed (night)', async ({ page }) => {
  await practice(page, 'dark');
  await page.keyboard.press('Control+k');
  await page.keyboard.type('整章校对');
  await page.keyboard.press('Enter');
  const room = page.getByRole('dialog', { name: '整章校对' });
  await expect(room).toBeVisible();

  const link = room.getByRole('button', { name: /跨页伏笔/ });
  await expect(link).toContainText('单句校对');
  await link.click();
  await room.getByLabel('关联揭晓句').selectOption({ index: 1 });
  await expect(room.locator('.pf-title')).toHaveText(['铺垫', '揭晓']);
  await room.getByLabel('谜底').fill('结束');
  await expect(room.locator('.rv-message')).toHaveText('左侧保留悬念，右侧揭晓谜底。两句一起保存，记忆范围只针对左句。');
  const setup = room.getByLabel('铺垫译文');
  await setup.fill('走吧，还没结束');
  await expect(room.locator('.rv-message')).toHaveText('铺垫提前出现谜底，请改写左侧译文。');
  await room.locator('.rv-save').click();
  await expect(room.locator('.rv-message')).toHaveText('铺垫中已出现谜底「结束」，请改写铺垫或调整检查词。');
  await setup.fill('我们走吧！');

  const memory = room.getByRole('button', { name: /跨章记忆/ });
  await expect(memory).toContainText('仅改当前对白');
  await memory.click();
  await room.getByRole('tab', { name: '整部作品通用' }).click();
  await expect(room.getByLabel('原词')).toHaveValue('行こうか！');
  await room.getByLabel('原词').fill('行こう');
  await room.getByLabel('译法').fill('走吧');
  await platesDecoded(page);
  await page.screenshot({ path: path.join(SHOTS, '22-review-pair-dark.png') });

  await room.locator('.rv-save').click();
  await expect(room.locator('.rv-message')).toHaveText('已保存，继续核对下一句。');
  const filter = room.getByLabel('筛选');
  await filter.selectOption('跨页关联');
  await expect(room.locator('.proof-list').getByRole('option')).toHaveCount(1);
  await expect(room.locator('.proof-list').getByRole('option').first()).toHaveAttribute('aria-label', /第 1 页 · 1 句/);
  await expect(room.locator('.pf-title')).toHaveText(['铺垫', '揭晓']);
  await expect(room.getByLabel('谜底')).toHaveValue('结束');
  await filter.selectOption('已记住的译法');
  await expect(room.locator('.proof-list').getByRole('option')).toHaveCount(1);
  await filter.selectOption('前章建议');
  await expect(room.locator('.proof-list').getByRole('option')).toHaveCount(0);
  await expect(room.locator('.rv-summary')).toContainText('没有符合条件的对白');
  await filter.selectOption('优先处理');
  await room.getByLabel('搜索对白').fill('まだ');
  await expect(room.locator('.proof-list').getByRole('option')).toHaveCount(1);

  // Nothing unsaved: Esc leaves at once, and the editor says what happened.
  await page.keyboard.press('Escape');
  await expect(room).toHaveCount(0);
  await expect(page.locator('.sb-message')).toContainText('校改已保存，可继续校对或导出。');
  const lines = (await detail()).bubbles;
  expect(lines[0].translation).toBe('我们走吧！');
  // The canvas keeps the pair's promise too.
  await page.locator('.insp-list .ln').first().click();
  await page.locator('#f-translation').fill('结束了');
  await expect(page.locator('.toast, .sb-message').filter({ hasText: '谜底「结束」' }).first()).toBeVisible();
});
