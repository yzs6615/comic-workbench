// Phase 4b — 角色与资料 against the real service. 看图校对 opens over the editor on the numbered
// page: a click on a bubble finds its line, ↑/↓ move in 0ms, a person mark is asked for where
// the click lands, a WorkBuddy reply is checked whole, 填入明确的空缺 fills only untouched blanks,
// and confirming offers just the changed lines for retranslation. The model's 角色与字体建议
// is adopted by choice, and 章节资料 keeps its glossary honest. The chapter is a copy of the
// 看图校对 sample made for this file.
import { expect, test, type Page } from '@playwright/test';
import { copyFileSync, existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, imagesSettled, openWorkbench } from './helpers';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SHOTS = path.join(HERE, 'shots');
const SAMPLE = path.resolve(HERE, '../../样例/看图校对/排练场-看图校对.comicproj');
const COPY = path.join(DATA, 'projects', 'e2e 看图校对.comicproj');
// Retranslating changed roles remembers the channel, as TranslationDialog(affected=…) does; the
// translation tests after this file start from a computer that has never translated.
const SETTINGS = path.join(DATA, 'settings', 'Translation.ini');
let settingsBefore: string | null = null;

interface Line { id: number; order: number; speaker: string; listener: string; points: [number, number][] }
interface Room { bubbles: Line[]; image: { width: number; height: number }; size: [number, number] }
interface Bubble {
  id: number; speaker: string; listener: string; translation: string; state: string; hasAdvice: boolean;
  font: { family: string; size: number; bold: boolean; source: string };
}

test.describe.configure({ mode: 'serial' });

let pageId = 0;

test.beforeAll(async () => {
  copyFileSync(SAMPLE, COPY);
  settingsBefore = existsSync(SETTINGS) ? readFileSync(SETTINGS, 'utf8') : null;
});

test.afterAll(async () => {
  await api('POST', '/api/roles/close').catch(() => undefined);
  await api('POST', '/api/session/close').catch(() => undefined);
  rmSync(COPY, { force: true });
  if (settingsBefore === null) rmSync(SETTINGS, { force: true });
  else writeFileSync(SETTINGS, settingsBefore, 'utf8');
  await api('PUT', '/api/prefs', { theme: 'light' });
});

async function open(page: Page, theme: 'light' | 'dark') {
  await api('PUT', '/api/prefs', { theme, largeText: false, autoFind: false, autoContinue: false, railOpen: true, inspectorOpen: true, foldRoles: true });
  const session = await api<{ pages: { id: number }[] }>('POST', '/api/projects/open', { path: COPY });
  pageId = session.pages[0].id;
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
}

async function bubbles(): Promise<Bubble[]> {
  return (await api<{ bubbles: Bubble[] }>('GET', `/api/session/pages/${pageId}`)).bubbles;
}

async function palette(page: Page, words: string) {
  await page.keyboard.press('Control+k');
  await page.locator('.palette input').fill(words);
  await page.keyboard.press('Enter');
}

/** Click the middle of a line's bubble on the numbered page, wherever the room has it now. */
async function clickBubble(page: Page, room: Room, id: number) {
  const line = room.bubbles.find((b) => b.id === id)!;
  const xs = line.points.map((p) => p[0]);
  const ys = line.points.map((p) => p[1]);
  const cx = (Math.min(...xs) + Math.max(...xs)) / 2;
  const cy = (Math.min(...ys) + Math.max(...ys)) / 2;
  const box = (await page.locator('.ro-view').boundingBox())!;
  const m = await page.locator('.ro .cv-stage').evaluate((el) => new DOMMatrix(getComputedStyle(el).transform));
  const k = room.image.width / room.size[0];
  await page.mouse.click(box.x + m.e + cx * k * m.a, box.y + m.f + cy * k * m.a);
}

function reply(room: Room) {
  return JSON.stringify({
    roles: room.bubbles.map((b) => {
      if (b.order === 1) {
        return {
          id: b.id, offscreen: true,
          speaker: { name: '任', confidence: 'high', evidence: '舞台调度在画外发令，气泡尾巴伸出画面。' },
          listener: { name: '', confidence: 'unknown', evidence: '对在场的所有人说，没有唯一听众。' },
        };
      }
      const known = (name: string) => (name ? 'high' : 'unknown');
      return {
        id: b.id, offscreen: false,
        speaker: { name: b.speaker, confidence: known(b.speaker), evidence: '气泡尾巴指向说话人，嘴部张开。' },
        listener: b.order === 4
          ? { name: '主管', confidence: 'low', evidence: '视线越过米娅看向主管，但也可能是对米娅说。' }
          : { name: b.listener, confidence: known(b.listener), evidence: '说话人正看着对方。' },
      };
    }),
  });
}

test('看图校对: the numbered page, marks, a WorkBuddy reply, and only the changed lines go to retranslation', async ({ page, context }) => {
  await open(page, 'light');
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.locator('.insp-list .ln').first().click();
  await page.locator('.sec-foot').getByRole('button', { name: '看图校对…' }).click();

  const roomEl = page.getByRole('dialog', { name: '看图校对说话人与听话人' });
  await expect(roomEl.locator('.ro-line')).toHaveCount(7);
  await expect(roomEl.locator('.rv-summary')).toHaveText(/第\s*1\s*页.*7\s*句.*已改\s*0\s*处/);
  await expect(roomEl.locator('.ro-line').first()).toHaveAttribute('aria-selected', 'true');
  const room = await api<Room>('GET', '/api/roles');

  // ↑/↓ in the list, and a click on a bubble, both choose the line at once.
  await roomEl.locator('.ro-list').focus();
  await page.keyboard.press('ArrowDown');
  await expect(roomEl.locator('.ro-line').nth(1)).toHaveAttribute('aria-selected', 'true');
  await expect(roomEl.locator('.ro-said .ro-b')).toHaveText(`B${room.bubbles[1].id}`);
  await page.locator('.ro .cv-page').evaluate((img: HTMLImageElement) => img.decode());
  await clickBubble(page, room, room.bubbles[6].id);
  await expect(roomEl.locator('.ro-line').nth(6)).toHaveAttribute('aria-selected', 'true');
  await expect(roomEl.locator('.ro-current')).toHaveCount(1);

  // A person mark: asked where the click lands, sent with the next look; undone as easily.
  await roomEl.getByRole('button', { name: '在图上标记人物' }).click();
  await expect(roomEl.locator('.ro-view')).toHaveAttribute('data-marking', 'true');
  const box = (await roomEl.locator('.ro-view').boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.35);
  const ask = roomEl.locator('.ro-ask');
  await expect(ask.getByRole('combobox', { name: '人物名称' })).toBeFocused();
  await ask.getByRole('combobox').fill('任');
  await ask.getByRole('combobox').press('Enter');
  await expect(roomEl.locator('.ro-mark')).toHaveText(['P1任']);
  await expect(roomEl.locator('.ro-status')).toHaveText('人物标记已更新，下次看图时一起发送。');
  await roomEl.getByRole('button', { name: '撤销人物标记' }).click();
  await expect(roomEl.locator('.ro-mark')).toHaveCount(0);

  // The vision service is checked before anything is sent.
  await roomEl.getByRole('button', { name: '发送页图给视觉模型…' }).click();
  const vision = page.getByRole('dialog', { name: '看图判断对白角色' });
  await vision.getByRole('textbox', { name: '服务地址' }).fill('');
  await vision.getByRole('button', { name: '发送编号页图和对白' }).click();
  await expect(vision.locator('.ro-sheet-note')).toHaveClass(/warn/);
  await expect(vision.locator('.ro-sheet-note')).not.toBeEmpty();
  await vision.getByRole('button', { name: '取消' }).click();

  // WorkBuddy: page and prompt out, a wrong reply named, the right one in.
  await roomEl.getByRole('button', { name: '用 WorkBuddy 看图…' }).click();
  const ex = page.getByRole('dialog', { name: '用 WorkBuddy 看图' });
  await expect(ex.locator('.ro-prompt')).toHaveValue(/candidate_names/);
  await ex.getByRole('button', { name: '复制编号页图' }).click();
  await expect(ex.locator('.ro-sheet-note')).toHaveText('已复制页图，请先粘贴到 WorkBuddy 对话。');
  await ex.getByRole('textbox', { name: 'WorkBuddy 的回复' }).fill('好的');
  await ex.getByRole('button', { name: '核对识别建议' }).click();
  await expect(ex.locator('.ro-sheet-note')).toHaveText('角色判断回复不是有效的 JSON。');
  // A pasted reply is not lost to Esc or 取消: closing asks first, and 继续核对 brings it back.
  await page.keyboard.press('Escape');
  const askReply = page.getByRole('dialog', { name: '放弃粘贴的回复？' });
  await expect(askReply).toBeVisible();
  await askReply.getByRole('button', { name: '继续核对' }).click();
  await expect(ex.getByRole('textbox', { name: 'WorkBuddy 的回复' })).toHaveValue('好的');
  await ex.getByRole('button', { name: '取消' }).click();
  await askReply.getByRole('button', { name: '继续核对' }).click();
  await expect(ex.getByRole('textbox', { name: 'WorkBuddy 的回复' })).toHaveValue('好的');
  await ex.getByRole('textbox', { name: 'WorkBuddy 的回复' }).fill(reply(room));
  await page.screenshot({ path: path.join(SHOTS, '30-roles-workbuddy-light.png') });
  await ex.getByRole('button', { name: '核对识别建议' }).click();
  await expect(ex).toHaveCount(0);
  await expect(roomEl.locator('.ro-status')).toContainText('建议已到');
  await expect(roomEl.locator('.ro-line').nth(0).locator('.ro-tag')).toHaveText(['待判断']);
  await expect(roomEl.locator('.ro-line').nth(1).locator('.ro-tag')).toHaveText(['较确定']);

  // 填入明确的空缺: B1's speaker only (high, empty, untouched); its listener stays unknown.
  await roomEl.locator('.ro-line').first().click();
  await expect(roomEl.locator('.ro-voice')).toHaveText('画外音 · 请结合相邻分镜确认发声者。');
  await expect(roomEl.locator('.ro-proposal').first()).toContainText('较确定任舞台调度在画外发令');
  await roomEl.getByRole('button', { name: '填入明确的空缺' }).click();
  await expect(roomEl.getByRole('combobox', { name: '说话人' })).toHaveValue('任');
  await expect(roomEl.getByRole('combobox', { name: '听话人' })).toHaveValue('');
  await expect(roomEl.getByRole('button', { name: '填入明确的空缺' })).toBeDisabled();

  // B4: the low-confidence listener is adopted by hand.
  await roomEl.locator('.ro-line').nth(3).click();
  await expect(roomEl.locator('.ro-proposal').nth(1)).toHaveAttribute('data-level', 'low');
  await roomEl.getByRole('button', { name: '采用听话人建议' }).click();
  await expect(roomEl.getByRole('combobox', { name: '听话人' })).toHaveValue('主管');
  await expect(roomEl.locator('.ro-line').nth(3).locator('.ro-tag')).toHaveText(['待判断', '已修改']);
  await expect(roomEl.getByRole('button', { name: /确认 2 处角色修改/ })).toBeEnabled();
  await imagesSettled(page);
  await page.screenshot({ path: path.join(SHOTS, '29-roles-room-light.png') });

  // Ctrl+Enter confirms: saved, then only B1 and B4 are offered for retranslation.
  await page.keyboard.press('Control+Enter');
  await expect(roomEl).toHaveCount(0);
  await expect(page.locator('.sb-message')).toContainText('已更新 2 处角色，2 处可重译。');
  const saved = await bubbles();
  expect(saved.find((b) => b.id === room.bubbles[0].id)!.speaker).toBe('任');
  expect(saved.find((b) => b.id === room.bubbles[3].id)!.listener).toBe('主管');

  const sheet = page.getByRole('dialog', { name: '重译角色变更的对白' });
  await expect(sheet.locator('.tr-fixed-scope')).toHaveText('本次角色变化的对白');
  await expect(sheet.locator('.tr-count')).toHaveText(`将重译 B${room.bubbles[0].id}、B${room.bubbles[3].id}。`);
  await expect(sheet.getByRole('radio', { name: /生成式/ })).toHaveCount(0);
  await expect(sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' })).toHaveCount(0);
  await sheet.getByRole('tab', { name: 'WorkBuddy 对话' }).click();
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  await page.screenshot({ path: path.join(SHOTS, '31-roles-retranslate-light.png') });
  await sheet.locator('.tr-ok').click();
  const wb = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  const ids = [room.bubbles[0].id, room.bubbles[3].id];
  await wb.locator('.wb-reply').fill(JSON.stringify({
    // With roles just confirmed, the reply must keep them (run_translation checks each line).
    translations: ids.map((id) => ({
      id, text: id === ids[0] ? '各就各位。' : '要是她不答应呢？',
      speaker: id === ids[0] ? '任' : room.bubbles[3].speaker, listener: id === ids[0] ? '' : '主管',
      lettering: { tone: '担心', style: 'handwritten', weight: 'bold', size_percent: 120, family: 'LXGW WenKai', font_reason: '小声的担心，用手写体。' },
    })),
  }));
  await expect(wb.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  await wb.getByRole('button', { name: '使用全部译文' }).click();
  await expect(page.locator('.sb-message')).toContainText('已保存 2/2 处译文');
  await expect.poll(async () => (await bubbles()).find((b) => b.id === ids[1])!.translation).toBe('要是她不答应呢？');
  expect((await api<{ affected: number[] }>('GET', `/api/roles/pending?pageId=${pageId}`)).affected).toEqual([]);
  await palette(page, '重译本页已改角色');
  await expect(page.locator('.sb-message')).toHaveText('本页没有因角色变更而等待重译的对白。');
});

test('看图校对: leaving with changes asks first; nothing is saved', async ({ page }) => {
  await open(page, 'light');
  const before = await bubbles();
  await palette(page, '看图校对');
  const roomEl = page.getByRole('dialog', { name: '看图校对说话人与听话人' });
  await expect(roomEl.locator('.ro-line')).toHaveCount(7);
  await roomEl.getByRole('combobox', { name: '说话人' }).fill('路人');
  await expect(roomEl.locator('.rv-summary')).toHaveText(/已改\s*1\s*处/);
  await page.keyboard.press('Escape');
  const leave = page.getByRole('dialog', { name: '放弃角色修改？' });
  await expect(leave).toBeVisible();
  await leave.getByRole('button', { name: '继续校对' }).click();
  await expect(roomEl.getByRole('combobox', { name: '说话人' })).toHaveValue('路人');
  await page.keyboard.press('Escape');
  await page.getByRole('dialog', { name: '放弃角色修改？' }).getByRole('button', { name: '放弃修改' }).click();
  await expect(roomEl).toHaveCount(0);
  expect(await bubbles()).toEqual(before);
  await expect(api('GET', '/api/roles')).rejects.toThrow(/404/);
});

test('角色与字体建议: shown row by row, adopted by choice', async ({ page }) => {
  await open(page, 'dark');
  const target = (await bubbles()).find((b) => b.hasAdvice)!;
  expect(target).toBeTruthy();
  const row = page.locator('.insp-list .ln').nth((await bubbles()).findIndex((b) => b.id === target.id));
  await row.click();
  await page.locator('.sec-foot').getByRole('button', { name: '角色与字体建议…' }).click();
  const sheet = page.getByRole('dialog', { name: '角色与字体建议' });
  await expect(sheet.locator('.adv-row').filter({ hasText: '语气' })).toContainText('担心');
  await expect(sheet.locator('.adv-row').filter({ hasText: '字体风格' })).toContainText('手写体');
  await expect(sheet.locator('.adv-row').filter({ hasText: '建议字号' })).toContainText('120%');
  await expect(sheet.getByRole('button', { name: '采纳所选建议' })).toBeDisabled();
  await sheet.locator('.adv-plate img').evaluate((img: HTMLImageElement) => img.decode());
  await page.screenshot({ path: path.join(SHOTS, '32-advice-dark.png') });
  await sheet.getByRole('switch', { name: '应用字体、字重和字号' }).click();
  const family = await sheet.getByRole('combobox', { name: '试排字体' }).inputValue();
  await sheet.getByRole('button', { name: '采纳所选建议' }).click();
  await expect(sheet).toHaveCount(0);
  await expect(page.locator('.sb-message')).toContainText('已采纳所选建议。');
  const after = (await bubbles()).find((b) => b.id === target.id)!;
  expect(after.font.family).toBe(family);
  expect([after.font.bold, after.font.source]).toEqual([true, 'manual']);
  await expect(page.locator('.sec-foot').getByRole('button', { name: '角色与字体建议…' })).toBeEnabled();
});

test('章节资料: four leaves saved together; a glossary entry needs its rendering', async ({ page }) => {
  await open(page, 'dark');
  await palette(page, '章节资料');
  const sheet = page.getByRole('dialog', { name: '章节资料与人物关系' });
  await expect(sheet.getByRole('textbox', { name: '作品简介' })).toHaveValue('剧院排练，即将接受检查。');
  await expect(sheet.getByRole('combobox', { name: '称呼与术语的译入语言' })).toHaveValue('简体中文');
  await sheet.getByRole('textbox', { name: '本章剧情' }).fill('灯亮前的最后一次走位，主管要来检查。');
  await sheet.getByRole('tab', { name: /人物口吻/ }).click();
  await expect(sheet.getByRole('textbox', { name: '角色名（第 1 行）' })).toHaveValue('米娅');
  await sheet.getByRole('tab', { name: /术语表/ }).click();
  await expect(sheet.locator('.nt-empty')).toHaveText('还没有条目。');
  await sheet.getByRole('button', { name: '添加一行' }).click();
  await expect(sheet.getByRole('textbox', { name: '原词（第 1 行）' })).toBeFocused();
  await page.keyboard.type('ledger');
  await sheet.getByRole('tab', { name: /对话关系/ }).click();
  await sheet.getByRole('button', { name: '保存资料' }).click();
  await expect(sheet.locator('.ro-sheet-note')).toHaveText('请填写术语「ledger」的约定译法。');
  await expect(sheet.getByRole('tab', { name: /术语表/ })).toHaveAttribute('aria-selected', 'true');
  await sheet.getByRole('textbox', { name: '约定译法（第 1 行）' }).fill('账本');
  await page.screenshot({ path: path.join(SHOTS, '33-notes-dark.png') });
  await page.keyboard.press('Control+Enter');
  await expect(sheet).toHaveCount(0);
  await expect(page.locator('.sb-message')).toContainText('本章资料已保存。');
  const notes = await api<{ values: { chapter_summary: string; glossary: { source: string; target: string }[]; reference_language: string } }>('GET', '/api/notes');
  expect(notes.values.chapter_summary).toBe('灯亮前的最后一次走位，主管要来检查。');
  expect(notes.values.glossary).toEqual([{ source: 'ledger', target: '账本' }]);
  expect(notes.values.reference_language).toBe('zh-Hans');

  // Unsaved changes ask before they go.
  await palette(page, '章节资料');
  await sheet.getByRole('textbox', { name: '作品简介' }).fill('改过的简介');
  await page.keyboard.press('Escape');
  const discard = page.getByRole('dialog', { name: '放弃资料修改？' });
  await discard.getByRole('button', { name: '放弃' }).click();
  await expect(page.locator('.sheet')).toHaveCount(0);
  expect((await api<{ values: { synopsis: string } }>('GET', '/api/notes')).values.synopsis).toBe('剧院排练，即将接受检查。');
});
