// Phase 3a — translation against the real service and a stand-in model on 127.0.0.1: the four-tier
// plan-picker, the dialog's own words, the WorkBuddy exchange with copy-morph, the API run with its
// progress and stop in the status bar, and the translation history. Screens for review go to shots/.
import { expect, test, type Page } from '@playwright/test';
import { readdirSync, rmSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, openWorkbench, server, updateLine } from './helpers';

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), 'shots');

interface Bubble { id: number; translation: string; state: string; source: string }
interface Detail { page: { id: number }; bubbles: Bubble[] }

const PUN_NOTE = '原文是谐音梗，中文改用“咸鱼”双关。';
const READER_NOTE = '日语“干物”既指鱼干，也指不打扮的人。';

function answer(ids: number[]) {
  return JSON.stringify({
    translations: ids.map((id, n) => ({
      // The first line carries a pun the model reworked, and says so.
      id, ...(n === 0 ? { pun_note: PUN_NOTE, reader_note: READER_NOTE } : {}), text: `新译文 ${id}`, speaker: '', listener: '',
      lettering: { tone: '平静', style: 'dialogue', weight: 'normal', size_percent: 100, family: 'ChillRoundF', font_reason: '熟人间的平常对白。' },
    })),
  });
}

/** A chat-completions service that answers every requested id after `delay` ms. */
function fakeModel() {
  const seen: number[][] = [];
  let delay = 0;
  const srv = http.createServer((req, res) => {
    let body = '';
    req.on('data', (c) => (body += c));
    req.on('end', () => {
      const request = JSON.parse(body);
      const last = request.messages.at(-1).content;   // text, or text parts followed by page pictures
      const ids: number[] = JSON.parse(Array.isArray(last) ? last[0].text : last).target_ids;
      seen.push(ids);
      if (!request.stream) {
        setTimeout(() => {
          res.writeHead(200, { 'Content-Type': 'application/json' });
          res.end(JSON.stringify({ choices: [{ message: { content: answer(ids) }, finish_reason: 'stop' }], usage: { prompt_tokens: 120, completion_tokens: 40 } }));
        }, delay);
        return;
      }
      // Streamed as a real service does: reasoning first, then the reply in pieces, usage, [DONE].
      const content = answer(ids);
      const second = content.indexOf('"id"', content.indexOf('"id"') + 1);
      const pieces = second > 0 ? [content.slice(0, second), content.slice(second)] : [content];
      const send = (chunk: object) => res.write(`data: ${JSON.stringify(chunk)}\n\n`);
      res.writeHead(200, { 'Content-Type': 'text/event-stream' });
      res.write(': keep-alive\n\n');
      setTimeout(() => send({ choices: [{ delta: { reasoning_content: '先看上下文。' } }] }), delay * 0.3);
      setTimeout(() => send({ choices: [{ delta: { content: pieces[0] } }] }), delay * 0.5);
      setTimeout(() => {
        pieces.slice(1).forEach((piece) => send({ choices: [{ delta: { content: piece } }] }));
        send({ choices: [{ delta: {}, finish_reason: 'stop' }] });
        send({ choices: [], usage: { prompt_tokens: 120, completion_tokens: 40 } });
        res.end('data: [DONE]\n\n');
      }, delay);
    });
  });
  return {
    seen,
    setDelay: (ms: number) => (delay = ms),
    start: () => new Promise<string>((resolve) => srv.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(srv.address() as AddressInfo).port}/v1`))),
    stop: () => new Promise<void>((resolve) => srv.close(() => resolve())),
  };
}

async function detail(): Promise<Detail> {
  const s = await api<{ session: { pages: { id: number }[] } }>('GET', '/api/session/state');
  return api<Detail>('GET', `/api/session/pages/${s.session.pages[0].id}`);
}

async function practice(page: Page) {
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoFind: false, autoContinue: false, tint: true, railOpen: true, inspectorOpen: true });
  await api('POST', '/api/projects/practice');
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  await page.waitForFunction(() => (document.querySelector('.cv-page') as HTMLImageElement | null)?.complete);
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

test.describe.configure({ mode: 'serial' });

const model = fakeModel();
let endpoint = '';
const before = new Set(readdirSync(path.join(DATA, 'projects')));

test.beforeAll(async () => {
  endpoint = await model.start();
});

test.afterAll(async () => {
  await model.stop();
  // The practice chapters opened here would push the sample projects off the home page's
  // eight-line recent list: they are put back on top, as the files after this one expect.
  for (const name of ['排练场的两句对白', '排练场（校对稿）', '修锁铺的一天', '义演之夜', '第42话 雨夜的约定']) {
    await api('POST', '/api/projects/open', { path: path.join(DATA, 'projects', `${name}.comicproj`) });
  }
  await api('POST', '/api/session/close');
  for (const name of readdirSync(path.join(DATA, 'projects'))) {
    if (!before.has(name) && name.startsWith('初次练习')) rmSync(path.join(DATA, 'projects', name), { force: true, recursive: true });
  }
  await api('PUT', '/api/prefs', { theme: 'light', autoFind: true, autoContinue: false, reviewMode: 'anomalies' });
});

test('the sheet speaks the dialog: nothing to do until redo; tiers slide by mouse, jump by key', async ({ page }) => {
  await practice(page);
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  // First time on this computer: unfolded, every machine draft already there, so nothing to send yet.
  await expect(sheet.locator('.tr-count')).toContainText('待翻译 0 句');
  const ok = sheet.locator('.tr-ok');
  await expect(ok).toHaveText('暂无可处理的对白');
  await expect(ok).toBeDisabled();
  await expect(sheet.locator('.tr-note')).toContainText('已有机器译文可在设置里勾选重译');
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await expect(sheet.locator('.tr-count')).toContainText('待翻译 2 句，分 1 批');
  await expect(ok).toHaveText('下一步 · 复制提示');
  await expect(sheet.locator('.tr-note')).toContainText('文字翻译无需 API 密钥');

  // The plan-picker: four square cards; the mouse slides the frame, the keyboard puts it there at once.
  const cards = sheet.getByRole('radio');
  await expect(cards).toHaveCount(4);
  await expect(cards.nth(0)).toHaveAttribute('aria-checked', 'true');
  await recordMoves(page);
  await cards.nth(1).click();
  await expect(cards.nth(1)).toHaveAttribute('aria-checked', 'true');
  await expect(sheet.locator('.tr-desc')).toContainText('整页');
  await expect.poll(async () => (await recordedMoves(page)).some((m) => m.includes('plan-ring'))).toBe(true);
  await page.waitForTimeout(300);
  await recordMoves(page);
  await page.keyboard.press('ArrowRight');
  await expect(cards.nth(2)).toHaveAttribute('aria-checked', 'true');
  await expect(cards.nth(2)).toBeFocused();
  await page.waitForTimeout(260);
  expect((await recordedMoves(page)).filter((m) => m.includes('plan-ring'))).toEqual([]);
  // 生成式嵌字 asks for the image service and names the field it is missing.
  await page.keyboard.press('ArrowRight');
  await expect(sheet.getByText('图像服务', { exact: true })).toBeVisible();
  await expect(ok).toHaveText('填写图像服务地址');
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowLeft');
  await expect(cards.nth(0)).toHaveAttribute('aria-checked', 'true');
  await expect(ok).toHaveText('下一步 · 复制提示');
  await page.screenshot({ path: path.join(SHOTS, '16-translate-sheet.png') });

  // The preview shows exactly what WorkBuddy will get.
  await sheet.getByRole('button', { name: '预览发送内容' }).click();
  const preview = page.getByRole('dialog', { name: '预览发送内容' });
  await expect(preview.locator('.pv-head').first()).toContainText('文字翻译 · 第 1 批 · 2 处对白');
  await expect(preview.locator('.wb-prompt')).toContainText('仅在对话回复');
  await preview.getByRole('button', { name: '返回', exact: true }).click();
  await expect(page.getByRole('dialog', { name: '翻译整章' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.sheet')).toHaveCount(0);
});

test('WorkBuddy: copy-morph, a wrong reply is named, the right one lands on the canvas', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: server().origin });
  await practice(page);
  const lines = (await detail()).bubbles;
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  await sheet.locator('.tr-ok').click();

  const ex = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await expect(ex.locator('.wb-batch')).toHaveText('第 1 / 1 批 · 2 处对白');
  const copy = ex.locator('.copy-morph');
  await expect(copy).toBeFocused();
  await copy.click();
  await expect(copy).toHaveAttribute('data-done', '');
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain('仅在对话回复');
  await expect(ex.locator('.wb-reply')).toBeFocused();
  await expect(ex.locator('.wb-status')).toContainText('已复制。请粘贴到 WorkBuddy');
  await expect(copy).not.toHaveAttribute('data-done', '', { timeout: 2500 });   // back after 1.4s

  await ex.locator('.wb-reply').fill('好的，我来翻译。');
  await expect(ex.locator('.wb-status')).toContainText('JSON');
  await expect(ex.locator('.wb-step').first()).toHaveAttribute('data-state', 'bad');
  await expect(ex.getByRole('button', { name: '使用全部译文' })).toBeDisabled();
  await page.evaluate((text) => navigator.clipboard.writeText(text), answer(lines.map((b) => b.id)));
  await ex.getByRole('button', { name: '从剪贴板粘贴' }).click();
  await expect(ex.locator('.wb-status')).toContainText('回复格式正确');
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  await page.screenshot({ path: path.join(SHOTS, '17-workbuddy-exchange.png') });
  await ex.getByRole('button', { name: '使用全部译文' }).click();

  await expect(page.locator('.sheet')).toHaveCount(0);
  await expect(page.locator('.sb-message')).toContainText('已保存 2/2 处译文');
  await expect.poll(async () => (await detail()).bubbles.map((b) => b.translation)).toEqual(lines.map((b) => `新译文 ${b.id}`));
  await page.locator('.insp-list .ln').first().click();
  await expect(page.locator('#f-translation')).toHaveValue(`新译文 ${lines[0].id}`);
});

test('WorkBuddy replies a run could not write come back only into batches whose lines did not change', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: server().origin });
  await practice(page);
  const lines = (await detail()).bubbles;
  const exchange = async () => {
    await page.keyboard.press('Control+t');
    const sheet = page.getByRole('dialog', { name: '翻译整章' });
    await expect(sheet).toBeVisible();
    // Settings known from the first time: the sheet opens folded; the switch is under 更改设置.
    const unfold = sheet.getByRole('button', { name: /更改设置/ });
    if (await unfold.isVisible()) await unfold.click();
    const redo = sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' });
    if ((await redo.getAttribute('aria-checked')) !== 'true') await redo.click();
    await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
    await sheet.locator('.tr-ok').click();
    return page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  };
  let ex = await exchange();
  await ex.locator('.wb-reply').fill(answer(lines.map((b) => b.id)));
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  // Another window changes line 1's source before the replies are used: the run writes nothing.
  const pageId = (await detail()).page.id;
  await updateLine(pageId, lines[0].id, { source: '原文已被他人替换' });
  // Refused before it starts (the batch would no longer be what was checked): nothing written, the
  // replies kept, the settings shown again.
  await ex.getByRole('button', { name: '使用全部译文' }).click();
  await expect(page.locator('.sb-message')).toContainText('要发送的内容在别处改过');
  await expect(page.locator('.sb-message')).toContainText('粘贴的回复都保留着');
  expect((await detail()).bubbles.map((b) => b.translation)).toEqual(lines.map((b) => b.translation));
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: '翻译整章' })).toBeHidden();
  // Opened again: the batch's prompt now carries the new source, so the old reply is not put back.
  ex = await exchange();
  await expect(ex.locator('.wb-status')).toContainText('原文或提示已经改过，或已经写入），没有填回');
  await expect(ex.locator('.wb-reply')).toHaveValue('');
  await expect(ex.getByRole('button', { name: '使用全部译文' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(ex).toBeHidden();

  // The source put back as it was: the prompt is the same again, and the reply comes back.
  await updateLine(pageId, lines[0].id, { source: lines[0].source });
  ex = await exchange();
  const reply = answer(lines.map((b) => b.id));
  await expect(ex.locator('.wb-reply')).toHaveValue(reply);
  await expect(ex.locator('.wb-status')).toContainText('已填回 1 批上次没能写入的回复');
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  // An edited reply loses its old 就绪 at once, before any new check answers.
  await ex.locator('.wb-reply').fill('bad');
  await expect(ex.getByRole('button', { name: '使用全部译文' })).toBeDisabled();
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 0 / 1 批');
  await ex.locator('.wb-reply').fill(reply);
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  // Given up (放弃) here: it does not come back the next time.
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: '放弃' }).click();
  await expect(ex).toBeHidden();
  ex = await exchange();
  await expect(ex.locator('.wb-reply')).toHaveValue('');
  await expect(ex.locator('.wb-status')).not.toContainText('已填回');
});

test('WorkBuddy replies stay usable while another window plans; a plan gone keeps them to be checked again', async ({ page }) => {
  await practice(page);
  const lines = (await detail()).bubbles;
  const pageId = (await detail()).page.id;
  const exchange = async () => {
    await page.keyboard.press('Control+t');
    const sheet = page.getByRole('dialog', { name: '翻译整章' });
    await expect(sheet).toBeVisible();
    const unfold = sheet.getByRole('button', { name: /更改设置/ });
    if (await unfold.isVisible()) await unfold.click();
    const redo = sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' });
    if ((await redo.getAttribute('aria-checked')) !== 'true') await redo.click();
    await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
    await sheet.locator('.tr-ok').click();
    return page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  };
  const ex = await exchange();
  const reply = answer(lines.map((b) => b.id));
  await ex.locator('.wb-reply').fill(reply);
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  // Another window types a model name: a new plan at every pause.
  for (let n = 1; n <= 13; n += 1) {
    await api('POST', '/api/translate/plan', { pageId, language: 'zh-Hans', scope: 'chapter', tier: 'quick', channel: 'api',
      redo: true, endpoint, model: 'm'.repeat(n) });
  }
  // The plan this exchange was checked against is gone all the same (answered as such once).
  let gone = true;
  await page.route('**/api/translate/start', async (route) => {
    if (!gone) return route.continue();
    gone = false;
    await route.fulfill({ status: 404, json: { detail: '翻译设置已过期，请重新打开翻译。' } });
  });
  await ex.getByRole('button', { name: '使用全部译文' }).click();
  await expect(ex).toBeHidden();
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  await expect(page.locator('.sb-message')).toContainText('粘贴的回复都保留着');
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  await sheet.locator('.tr-ok').click();
  const again = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await expect(again.locator('.wb-reply')).toHaveValue(reply);
  await expect(again.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  await again.getByRole('button', { name: '使用全部译文' }).click();
  await expect(page.locator('.sb-message')).toContainText('已保存 2/2 处译文');
  await expect.poll(async () => (await detail()).bubbles.map((b) => b.translation)).toEqual(lines.map((b) => `新译文 ${b.id}`));
  await page.unroute('**/api/translate/start');
});

/** 翻译整章 opened on the WorkBuddy channel with 重新翻译 on: the sheet, ready to go on. */
async function workbuddySheet(page: Page) {
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  const unfold = sheet.getByRole('button', { name: /更改设置/ });
  if (await unfold.isVisible()) await unfold.click();
  const redo = sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' });
  if ((await redo.getAttribute('aria-checked')) !== 'true') await redo.click();
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  return sheet;
}

test('a preview left before it answered never closes the WorkBuddy exchange opened since, nor its replies', async ({ page }) => {
  await practice(page);
  const lines = (await detail()).bubbles;
  const sheet = await workbuddySheet(page);
  // Another window changes line 1: the plan shown is out of date, and its preview is held up.
  await updateLine((await detail()).page.id, lines[0].id, { source: '原文已被他人替换' });
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/plans/*/preview', async (route) => {
    asked.n += 1;
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await sheet.getByRole('button', { name: '预览发送内容' }).click();
  const preview = page.getByRole('dialog', { name: '预览发送内容' });
  await expect.poll(() => asked.n).toBe(1);
  await preview.getByRole('button', { name: '返回', exact: true }).click();
  // Planned anew (a setting turned off and on again), then into WorkBuddy with a reply ready.
  const redo = sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' });
  await redo.click();
  await page.waitForTimeout(500);
  const planned = page.waitForResponse('**/api/translate/plan');
  await redo.click();
  await planned;
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  await sheet.locator('.tr-ok').click();
  const ex = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  const reply = answer(lines.map((b) => b.id));
  await ex.locator('.wb-reply').fill(reply);
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  release();                                                   // the old preview's 412 arrives
  await page.waitForTimeout(800);
  await expect(ex).toBeVisible();
  await expect(ex.locator('.wb-reply')).toHaveValue(reply);
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  await page.unroute('**/api/translate/plans/*/preview');
  await page.keyboard.press('Escape');
  await page.getByRole('button', { name: '放弃' }).click();
  await expect(ex).toBeHidden();
});

test('a plan let go of while the sheet waits is planned again: the preview, and a WorkBuddy check, go on', async ({ page }) => {
  await practice(page);
  const lines = (await detail()).bubbles;
  const pageId = (await detail()).page.id;
  const others = async (n: number, exchange: boolean) => {
    for (let i = 1; i <= n; i += 1) {
      const plan = await api<{ planId: string }>('POST', '/api/translate/plan', exchange
        ? { pageId, language: 'zh-Hans', scope: 'chapter', tier: 'quick', channel: 'workbuddy', redo: true }
        : { pageId, language: 'zh-Hans', scope: 'chapter', tier: 'quick', channel: 'api', redo: true, endpoint, model: 'm'.repeat(i) });
      if (exchange) await api('GET', `/api/translate/plans/${plan.planId}/batches`);
    }
  };
  const sheet = await workbuddySheet(page);
  await others(13, false);                                     // another window types a model name
  const replanned = page.waitForResponse('**/api/translate/plan');
  await sheet.getByRole('button', { name: '预览发送内容' }).click();
  await expect(page.locator('.sb-message')).toContainText('翻译设置在别处变过，已按现在的设置重新整理');
  await expect(sheet).toBeVisible();
  await replanned;
  await sheet.getByRole('button', { name: '预览发送内容' }).click();
  const preview = page.getByRole('dialog', { name: '预览发送内容' });
  await expect(preview.locator('.pv-head').first()).toContainText('2 处对白');
  await preview.getByRole('button', { name: '返回', exact: true }).click();
  // In WorkBuddy, five exchanges opened elsewhere let this one's plan go before the reply is checked.
  await sheet.locator('.tr-ok').click();
  const ex = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await expect(ex.locator('.wb-batch')).toHaveText('第 1 / 1 批 · 2 处对白');
  await others(5, true);
  const reply = answer(lines.map((b) => b.id));
  await ex.locator('.wb-reply').fill(reply);
  await expect(ex).toBeHidden();
  await expect(page.locator('.sb-message')).toContainText('粘贴的回复都保留着');
  await sheet.locator('.tr-ok').click();
  const again = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await expect(again.locator('.wb-reply')).toHaveValue(reply);
  await expect(again.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  await again.getByRole('button', { name: '使用全部译文' }).click();
  await expect(page.locator('.sb-message')).toContainText('已保存 2/2 处译文');
});

test('a channel changed while 发送 is being checked sends nothing: the old plan is not started', async ({ page }) => {
  await practice(page);
  const lines = (await detail()).bubbles;
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  const unfold = sheet.getByRole('button', { name: /更改设置/ });
  if (await unfold.isVisible()) await unfold.click();
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  await sheet.getByRole('button', { name: /服务商/ }).click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  await sheet.getByLabel('服务地址').fill(endpoint);
  await sheet.getByLabel('模型', { exact: true }).fill('stand-in');
  await expect(sheet.locator('.tr-ok')).toHaveText('发送并翻译');
  // The check 发送并翻译 makes is held up; meanwhile the channel goes to WorkBuddy.
  const asked = model.seen.length;
  const starts: string[] = [];
  page.on('request', (request) => { if (request.url().includes('/api/translate/start')) starts.push(request.url()); });
  let hold = true;
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/translate/plan', async (route) => {
    if (!hold) return route.continue();
    hold = false;
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await sheet.locator('.tr-ok').click();
  await page.waitForTimeout(200);
  await sheet.getByRole('tab', { name: 'WorkBuddy 对话' }).click();
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  release();
  await expect(page.locator('.sb-message')).toContainText('等待期间改了翻译设置，这次没有发送');
  await page.waitForTimeout(500);
  expect(starts).toEqual([]);
  expect(model.seen.length).toBe(asked);
  expect((await detail()).bubbles.map((b) => b.translation)).toEqual(lines.map((b) => b.translation));
  await expect(sheet).toBeVisible();
  await page.unroute('**/api/translate/plan');
});

test('the main button waits for the settings just changed: it never does what an older label said', async ({ page }) => {
  await practice(page);
  const lines = (await detail()).bubbles;
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  const unfold = sheet.getByRole('button', { name: /更改设置/ });
  if (await unfold.isVisible()) await unfold.click();
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  await sheet.getByRole('button', { name: /服务商/ }).click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  await sheet.getByLabel('服务地址').fill(endpoint);
  await sheet.getByLabel('模型', { exact: true }).fill('stand-in');
  await expect(sheet.locator('.tr-ok')).toHaveText('发送并翻译');
  await sheet.getByRole('tab', { name: 'WorkBuddy 对话' }).click();
  await expect(sheet.locator('.tr-ok')).toHaveText('下一步 · 复制提示');
  // Back to the API, its plan held up: the button does not keep the WorkBuddy label meanwhile.
  const asked = model.seen.length;
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/translate/plan', async (route) => {
    const response = await route.fetch();
    await held;
    await route.fulfill({ response });
  });
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  await expect(sheet.locator('.tr-ok')).toHaveText('正在更新…');
  await expect(sheet.locator('.tr-ok')).toBeDisabled();
  // 预览发送内容 waits too: the WorkBuddy plan is not shown as what the API would send.
  await expect(sheet.getByRole('button', { name: '预览发送内容' })).toBeDisabled();
  await sheet.locator('.tr-ok').click({ force: true });
  release();
  await expect(sheet.locator('.tr-ok')).toHaveText('发送并翻译');
  await page.waitForTimeout(400);
  expect(model.seen.length).toBe(asked);
  expect((await detail()).bubbles.map((b) => b.translation)).toEqual(lines.map((b) => b.translation));
  await page.unroute('**/api/translate/plan');
});

test('the API channel: settings fold, progress and 停止 in the status bar, edits wait, history', async ({ page }) => {
  await practice(page);
  // Night mode for this one, so both themes are seen; 自動 on, so a finished chapter goes on to 整章校对.
  // 自动接续 under 逐句定稿: the whole chapter translated, 整章校对 opens next.
  await api('PUT', '/api/prefs', { theme: 'dark', autoContinue: true, reviewMode: 'every' });
  await page.reload();
  await page.locator('.cv-page').waitFor();
  await page.keyboard.press('Control+t');
  let sheet = page.getByRole('dialog', { name: '翻译整章' });
  // Remembered from last time: WorkBuddy and the cheap tier, so it opens folded to one line.
  await expect(sheet.locator('.tr-summary-text')).toHaveText('快翻 · 简体中文 · WorkBuddy 桌面对话');
  await sheet.getByRole('button', { name: '更改设置' }).click();
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  // A service of our own: 服务商 → 自定义 API… opens the address field, focused and empty.
  await sheet.getByRole('button', { name: /服务商/ }).click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  await expect(sheet.getByLabel('服务地址')).toBeFocused();
  await expect(sheet.locator('.tr-ok')).toHaveText('填写服务地址');
  await sheet.getByLabel('服务地址').fill(endpoint);
  await expect(sheet.locator('.tr-ok')).toHaveText('填写模型');
  await sheet.getByLabel('模型', { exact: true }).fill('stand-in');
  await expect(sheet.locator('.tr-ok')).toHaveText('发送并翻译');
  await expect(sheet.locator('.tr-note')).toContainText(`对白和相关资料将发给 ${endpoint.slice(7, -3)}`);
  await page.screenshot({ path: path.join(SHOTS, '18-translate-api-dark.png') });

  await page.keyboard.press('Escape');
  await page.locator('.insp-list .ln').first().click();
  await page.keyboard.press('Control+t');
  sheet = page.getByRole('dialog', { name: '翻译整章' });
  // Esc sent nothing, but the choices made come back for the session, open so they are seen
  // (never the key; 重译 is asked again each time).
  await expect(sheet.getByRole('tab', { name: '模型 API' })).toHaveAttribute('aria-selected', 'true');
  await expect(sheet.getByLabel('服务地址')).toHaveValue(endpoint);
  await expect(sheet.getByLabel('模型', { exact: true })).toHaveValue('stand-in');
  await expect(sheet.locator('.tr-ok')).toHaveText('暂无可处理的对白');
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  model.setDelay(1500);
  await sheet.locator('.tr-ok').click();
  await expect(page.locator('.sheet')).toHaveCount(0);
  // While it runs: progress and 停止 below, the capsule offers to stop, the fields only read.
  await expect(page.locator('.statusbar .sb-scan')).toContainText('快翻 · 第 1/1 批 · 2 处对白');
  // The reply streams in: how many translations are back, and how long the batch has been out.
  await expect(page.locator('.statusbar .sb-batch')).toContainText('已收到 1/2 句');
  await expect(page.locator('.statusbar .sb-clock')).toHaveText(/^0:0\d$/);
  // The same, large on the canvas: lines saved of all, the bar moving with what has come back, the
  // batch and its page, and the line under way marked in the list.
  const progress = page.getByRole('status', { name: '翻译进度' });
  await expect(progress.locator('.tp-big')).toHaveText('0 / 2 句已保存');
  await expect(progress.locator('.tp-left')).toHaveText('第一批回来后估算剩余时间');
  await expect(progress.getByRole('progressbar')).toHaveAttribute('aria-valuenow', '50');
  await expect(progress.locator('.tp-foot')).toContainText('第 1/1 批');
  await expect(progress.locator('.tp-foot')).toContainText('第 1 页');
  await expect(progress.locator('.tp-foot')).toContainText('已收到 1/2 句');
  await expect(page.locator('.insp-list .ln-mark.live')).toHaveCount(2);
  await expect(page.locator('.insp-list .ln-mark.live').first()).toHaveText('已收到');
  // As the scan does: the page out for translation sweeps in the rail, and on the canvas each of its
  // balloons sweeps until its line is back.
  await expect(page.locator('.rail-page .rp-scan')).toHaveCount(1);
  await expect(page.locator('.rail-page .rp-state').first()).toHaveText('正在翻译…');
  await expect(page.locator('.cv-translating')).toHaveCount(2);
  await expect(page.locator('.cv-translating.got')).toHaveCount(1);
  await page.screenshot({ path: path.join(SHOTS, '19c-translate-progress-dark.png') });
  await expect(page.locator('.statusbar .sb-stop')).toBeVisible();
  await expect(page.locator('.cap-main')).toContainText('停止翻译');
  await expect(page.locator('#f-translation')).toHaveAttribute('readonly', '');
  await page.screenshot({ path: path.join(SHOTS, '19-translating-dark.png') });
  await expect(page.locator('.statusbar .sb-stop')).toHaveCount(0, { timeout: 10_000 });
  await expect(progress).toHaveCount(0);
  await expect(page.locator('.cv-translating')).toHaveCount(0);
  await expect(page.locator('.rail-page .rp-scan')).toHaveCount(0);
  await expect(page.locator('#f-translation')).not.toHaveAttribute('readonly', '');
  await expect(page.locator('.sb-message')).toContainText('已保存 2/2 处译文');
  // The model's word on the pun it reworked sits under that line's translation.
  await expect(page.locator('.pun-note')).toContainText(PUN_NOTE);
  await expect(page.locator('.pun-note-reader')).toContainText(READER_NOTE);
  await page.screenshot({ path: path.join(SHOTS, '19b-pun-note-dark.png') });
  model.setDelay(0);
  // resume_pending_continuation("check"): the chapter is checked next; nothing changed, Esc leaves.
  const room = page.getByRole('dialog', { name: '整章校对' });
  await expect(room).toBeVisible();
  await expect(room.locator('.proof-list').getByRole('option')).toHaveCount(2);
  await page.keyboard.press('Escape');
  await expect(room).toHaveCount(0);
  // 放到框外: the note for readers is printed small on blank paper, as a text of the sound-effect layer.
  await page.locator('.insp-list .ln').first().click();
  await page.getByRole('button', { name: '放到框外' }).click();
  await expect(page.locator('.sb-message')).toContainText('译注已放到');
  await page.getByRole('button', { name: '放到框外' }).click();
  await expect(page.locator('.sb-message')).toContainText('这条译注已经在本页了');

  // Next time the API settings are folded into the summary, and 重译这句 sends at once.
  const first = (await detail()).bubbles[0];
  const sent = model.seen.length;
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => model.seen.length).toBe(sent + 1);
  expect(model.seen.at(-1)).toEqual([first.id]);
  await expect(page.locator('.sb-message')).toContainText('已保存 1/1 处译文');
  await expect(page.locator('.sheet')).toHaveCount(0);

  await page.keyboard.press('Control+t');
  sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet.locator('.tr-summary-text')).toHaveText('快翻 · 简体中文 · 模型 API · stand-in');
  await page.keyboard.press('Escape');

  // 翻译记录 from the command palette.
  await page.keyboard.press('Control+k');
  await page.keyboard.type('翻译记录');
  await page.keyboard.press('Enter');
  const history = page.getByRole('dialog', { name: '翻译记录' });
  await expect(history.locator('tbody tr')).toHaveCount(2);
  const rows = history.locator('tbody tr');
  await expect(rows.first().locator('td').nth(4)).toHaveText('1/1');
  await expect(rows.last().locator('td').nth(4)).toHaveText('2/2');
  await expect(rows.last().locator('td').nth(2)).toHaveText('stand-in');
  await expect(rows.last().locator('td').nth(7)).toHaveText('120/40');
  await expect(rows.last().locator('td').nth(8)).toHaveText('完成');
  await page.screenshot({ path: path.join(SHOTS, '20-translate-history-dark.png') });
  await page.keyboard.press('Escape');
  await api('PUT', '/api/prefs', { theme: 'light' });
});

// After the API run above: it sends through the API, which the next opening would remember.
test('a line given its source elsewhere after the preview is not sent unseen: the sheet shows it first', async ({ page }) => {
  await practice(page);
  const d = await detail();
  const [one, two] = d.bubbles;
  await updateLine(d.page.id, two.id, { source: '' });
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  const unfold = sheet.getByRole('button', { name: /更改设置/ });
  if (await unfold.isVisible()) await unfold.click();
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  await sheet.getByRole('button', { name: /服务商/ }).click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  await sheet.getByLabel('服务地址').fill(endpoint);
  await sheet.getByLabel('模型', { exact: true }).fill('stand-in');
  await expect(sheet.locator('.tr-ok')).toHaveText('发送并翻译');
  await expect(sheet).toContainText('待翻译 1 句');
  await sheet.getByRole('button', { name: '预览发送内容' }).click();
  const preview = page.getByRole('dialog', { name: '预览发送内容' });
  await expect(preview.locator('.pv-head').first()).toContainText('1 处对白');
  await preview.getByRole('button', { name: '返回', exact: true }).click();
  // Another window gives line 2 its source; the sheet still shows what was previewed.
  await updateLine(d.page.id, two.id, { source: 'Second window' });
  await expect(sheet).toContainText('待翻译 1 句');
  const asked = model.seen.length;
  await sheet.locator('.tr-ok').click();
  await expect(page.locator('.sb-message')).toContainText('要发送的内容刚有变化');
  await expect(sheet).toContainText('待翻译 2 句');
  await page.waitForTimeout(400);
  expect(model.seen.length).toBe(asked);                        // nothing sent unseen
  // Seen now: sent as shown, both lines.
  await sheet.locator('.tr-ok').click();
  await expect.poll(() => model.seen.length).toBe(asked + 1);
  expect([...model.seen.at(-1)!].sort((x, y) => x - y)).toEqual([one.id, two.id].sort((x, y) => x - y));
  await expect.poll(async () => (await detail()).bubbles[1].translation).toBe(`新译文 ${two.id}`);
});

test('while a send is on its way its settings stay as sent: the channel cannot be switched under it', async ({ page }) => {
  await practice(page);
  const [, two] = (await detail()).bubbles;
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await expect(sheet).toBeVisible();
  const unfold = sheet.getByRole('button', { name: /更改设置/ });
  if (await unfold.isVisible()) await unfold.click();
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  await sheet.getByRole('button', { name: /服务商/ }).click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  await sheet.getByLabel('服务地址').fill(endpoint);
  await sheet.getByLabel('模型', { exact: true }).fill('stand-in');
  await expect(sheet.locator('.tr-ok')).toHaveText('发送并翻译');
  const asked = model.seen.length;
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  await page.route('**/api/translate/start', async (route) => {
    await held;
    await route.continue();
  });
  await sheet.locator('.tr-ok').click();
  await expect(sheet.locator('.tr-ok')).toHaveText('正在发送…');
  const api = sheet.getByRole('tab', { name: '模型 API' });
  await sheet.getByRole('tab', { name: 'WorkBuddy 对话' }).click({ force: true });
  await api.focus();
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowRight');
  await expect(api).toHaveAttribute('aria-selected', 'true');
  await expect(sheet.locator('.tr-note')).not.toContainText('WorkBuddy');
  release();
  await expect(page.locator('.sheet')).toHaveCount(0);
  await expect.poll(() => model.seen.length).toBe(asked + 1);
  await expect.poll(async () => (await detail()).bubbles[1].translation).toBe(`新译文 ${two.id}`);
  await page.unroute('**/api/translate/start');
});

test('重译这句 goes to the line it was asked for, whatever is chosen while its settings come', async ({ page }) => {
  await practice(page);
  await quickReady();
  const [one, two] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/settings', async (route) => {
    asked.n += 1;
    const response = await route.fetch();
    if (asked.n === 1) await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  const sent = model.seen.length;
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  release();
  await expect.poll(() => model.seen.length).toBe(sent + 1);
  expect(model.seen.at(-1)).toEqual([one.id]);
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`新译文 ${one.id}`);
  expect((await detail()).bubbles[1].translation).toBe(two.translation);
  await page.unroute('**/api/translate/settings');
});

test('重译这句 refused because its line changed meanwhile shows the sheet to look over; the keys work again', async ({ page }) => {
  await practice(page);
  await quickReady();
  const d = await detail();
  const [one] = d.bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/start', async (route) => {
    asked.n += 1;
    if (asked.n === 1) await held;
    await route.continue().catch(() => undefined);
  });
  const sent = model.seen.length;
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await updateLine(d.page.id, one.id, { source: '另一个窗口改过的原文' });
  release();
  const sheet = page.getByRole('dialog', { name: '翻译这句' });
  await expect(sheet).toBeVisible();
  await page.waitForTimeout(400);
  expect(model.seen.length).toBe(sent);                          // nothing sent unseen
  await page.keyboard.press('Escape');
  await expect(sheet).toHaveCount(0);
  const chapter = page.getByRole('dialog', { name: '翻译整章' });
  await page.keyboard.press('Control+t');
  await expect(chapter).toBeVisible();
  await page.keyboard.press('Escape');
  await page.unroute('**/api/translate/start');
});

test('an answer to 停止 arriving after the run has ended does not bring it back', async ({ page }) => {
  await practice(page);
  await quickReady();
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/stop', async (route) => {
    asked.n += 1;
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  model.setDelay(1500);
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  const progress = page.getByRole('status', { name: '翻译进度' });
  await expect(progress).toBeVisible();
  await progress.getByRole('button', { name: '停止' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await expect.poll(async () => (await api<{ running: boolean }>('GET', '/api/translate')).running, { timeout: 10_000 }).toBe(false);
  await expect(progress).toHaveCount(0);
  release();
  await page.waitForTimeout(800);
  await expect(progress).toHaveCount(0);
  await expect(page.locator('.statusbar .sb-stop')).toHaveCount(0);
  model.setDelay(0);
  await page.unroute('**/api/translate/stop');
});

/** 重译这句 goes straight out: the model API, its service and model, kept as the settings. */
async function quickReady() {
  await api('PUT', '/api/translate/settings', { language: 'zh-Hans', channel: 'api', endpoint, model: 'stand-in' });
}

test('重译这句 with its words still being saved goes to its own line; a line chosen meanwhile stays chosen', async ({ page }) => {
  await practice(page);
  await quickReady();
  const [one, two] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op !== 'update' || !body.fields || !('source' in body.fields) || ++asked.n > 1) return route.continue();
    await held;
    await route.continue().catch(() => undefined);
  });
  const sent = model.seen.length;
  await page.locator('#f-source').fill(`${one.source}。`);
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  release();
  await expect.poll(() => model.seen.length).toBe(sent + 1);
  expect(model.seen.at(-1)).toEqual([one.id]);
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(two.id));
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`新译文 ${one.id}`);
  expect((await detail()).bubbles[1].translation).toBe(two.translation);
  await page.unroute('**/api/session/pages/*/edit');
});

test('an answer to 开始 arriving after a later run has ended does not bring the earlier one back', async ({ page }) => {
  await practice(page);
  await quickReady();
  const pageId = (await detail()).page.id;
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/start', async (route) => {
    if (++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  const idle = async () => !(await api<{ running: boolean }>('GET', '/api/translate')).running;
  await expect.poll(idle, { timeout: 10_000 }).toBe(true);
  // Another window translates the chapter, start to end.
  const plan = await api<{ planId: string }>('POST', '/api/translate/plan', {
    pageId, language: 'zh-Hans', scope: 'chapter', tier: 'quick', channel: 'api', redo: true, endpoint, model: 'stand-in',
  });
  await api('POST', '/api/translate/start', { planId: plan.planId });
  await expect.poll(idle, { timeout: 10_000 }).toBe(true);
  await page.waitForTimeout(400);
  release();
  await page.waitForTimeout(800);
  await expect(page.getByRole('status', { name: '翻译进度' })).toHaveCount(0);
  await expect(page.locator('.statusbar .sb-stop')).toHaveCount(0);
  await page.unroute('**/api/translate/start');
});

test('a second 重译这句 while the first is on its way is refused, never sent with the first one\'s plan', async ({ page }) => {
  await practice(page);
  await quickReady();
  const [one, two] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/plan', async (route) => {
    if (++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  const sent = model.seen.length;
  const again = page.locator('.line-actions').getByRole('button', { name: /^(重译|翻译)这句$/ });
  await again.click();
  await expect.poll(() => asked.n).toBe(1);
  await page.locator(`.insp-list .ln[data-id="${two.id}"]`).click();
  await again.click();
  await expect(page.locator('.sb-message')).toContainText('上一次翻译还在发送');
  release();
  await expect.poll(() => model.seen.length).toBe(sent + 1);
  expect(model.seen.at(-1)).toEqual([one.id]);
  await page.waitForTimeout(800);
  expect(model.seen.length).toBe(sent + 1);
  expect((await detail()).bubbles[1].translation).toBe(two.translation);
  await page.unroute('**/api/translate/plan');
});

test('重译这句 whose plan could not be asked for gives the editor back: 翻译整章 opens again', async ({ page }) => {
  await practice(page);
  await quickReady();
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  const asked = { n: 0 };
  await page.route('**/api/translate/plan', async (route) => {
    if (++asked.n > 1) return route.continue();
    await route.abort('failed');
  });
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await page.waitForTimeout(400);
  await expect(page.getByRole('dialog', { name: '翻译这句' })).toHaveCount(0);
  await page.keyboard.press('Control+t');
  const chapter = page.getByRole('dialog', { name: '翻译整章' });
  await expect(chapter).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(chapter).toHaveCount(0);
  await page.unroute('**/api/translate/plan');
});

test('重译这句 whose words were refused (the line was saved elsewhere first) sends nothing', async ({ page }) => {
  await practice(page);
  await quickReady();
  const d = await detail();
  const [one] = d.bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op !== 'update' || !body.fields || !('source' in body.fields) || ++asked.n > 1) return route.continue();
    await held;                                                    // held before it reaches the service
    await route.continue().catch(() => undefined);
  });
  const sent = model.seen.length;
  await page.locator('#f-source').fill(`${one.source}（这边改的）`);
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await updateLine(d.page.id, one.id, { source: '另一个窗口先存的原文' });
  release();
  await expect(page.locator('.sb-message')).toContainText('还没有保存成功');
  await page.waitForTimeout(800);
  expect(model.seen.length).toBe(sent);
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
  await page.unroute('**/api/session/pages/*/edit');
});

test('WorkBuddy replies whose 开始 is answered after a later run ended are settled: leaving does not ask', async ({ page }) => {
  await api('PUT', '/api/translate/settings', { language: 'zh-Hans', channel: 'workbuddy' });
  await practice(page);
  const d = await detail();
  const sheet = await workbuddySheet(page);
  await sheet.locator('.tr-ok').click();
  const ex = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await ex.locator('.wb-reply').fill(answer(d.bubbles.map((b) => b.id)));
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/translate/start', async (route) => {
    if (++asked.n > 1) return route.continue();
    const response = await route.fetch();
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  await ex.getByRole('button', { name: '使用全部译文' }).click();
  await expect.poll(() => asked.n).toBe(1);
  const idle = async () => !(await api<{ running: boolean }>('GET', '/api/translate')).running;
  await expect.poll(idle, { timeout: 10_000 }).toBe(true);        // the replies are in the chapter
  await expect.poll(async () => (await detail()).bubbles.map((b) => b.translation)).toEqual(d.bubbles.map((b) => `新译文 ${b.id}`));
  // Another window translates the chapter, start to end.
  const plan = await api<{ planId: string }>('POST', '/api/translate/plan', {
    pageId: d.page.id, language: 'zh-Hans', scope: 'chapter', tier: 'quick', channel: 'api', redo: true, endpoint, model: 'stand-in',
  });
  await api('POST', '/api/translate/start', { planId: plan.planId });
  await expect.poll(idle, { timeout: 10_000 }).toBe(true);
  await page.waitForTimeout(400);
  release();
  await page.waitForTimeout(800);
  await page.getByRole('navigation', { name: '位置' }).getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.home')).toBeVisible();
  await page.unroute('**/api/translate/start');
});

test('重译所选这句 from the 翻译 menu or the command palette, with the line\'s words refused, sends nothing either', async ({ page }) => {
  await practice(page);
  await quickReady();
  const d = await detail();
  const [one] = d.bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op !== 'update' || !body.fields || !('source' in body.fields) || ++asked.n > 1) return route.continue();
    await held;                                                    // held before it reaches the service
    await route.continue().catch(() => undefined);
  });
  const sent = model.seen.length;
  await page.locator('#f-source').fill(`${one.source}（这边改的）`);
  // 翻译 → 重译所选这句, the field's save on its way.
  await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^翻译/ }).click();
  await page.getByRole('menu', { name: '翻译' }).locator('[role^="menuitem"]').filter({ hasText: /^重译所选这句/ }).click();
  await expect.poll(() => asked.n).toBe(1);
  await updateLine(d.page.id, one.id, { source: '另一个窗口先存的原文' });
  release();
  await expect(page.locator('.sb-message')).toContainText('还没有保存成功');
  await page.waitForTimeout(800);
  expect(model.seen.length).toBe(sent);
  // The refusal still standing: the command palette's 重译所选这句 sends nothing either.
  await page.keyboard.press('Control+k');
  const palette = page.getByRole('dialog', { name: '命令面板' });
  await palette.getByRole('combobox').fill('重译所选这句');
  await palette.getByRole('option', { name: /重译所选这句/ }).first().click();
  await page.waitForTimeout(800);
  expect(model.seen.length).toBe(sent);
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
  await page.unroute('**/api/session/pages/*/edit');
});

test('a chapter summary read while a line was being translated, answered after it was written, does not bring the run back', async ({ page }) => {
  await api('PUT', '/api/prefs', { reviewMode: 'anomalies' });
  await practice(page);
  await quickReady();
  const [one] = (await detail()).bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  model.setDelay(1500);
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  try {
    await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
    await expect(page.getByRole('status', { name: '翻译进度' })).toBeVisible();
    await page.route('**/api/session/state', async (route) => {
      if (route.request().method() !== 'GET' || ++asked.n > 1) return route.continue();
      const response = await route.fetch();                        // taken while the run goes on
      await held;
      await route.fulfill({ response }).catch(() => undefined);
    });
    // 校对 → 逐句定稿 reads the chapter's summary again, while the model is still answering.
    await page.getByRole('group', { name: /章节流程/ }).getByRole('button', { name: /^校对/ }).click();
    await page.getByRole('menu', { name: '校对' }).locator('[role^="menuitem"]').filter({ hasText: /^逐句定稿/ }).click();
    await expect.poll(() => asked.n).toBe(1);
    await expect.poll(async () => (await detail()).bubbles[0].translation, { timeout: 10_000 }).toBe(`新译文 ${one.id}`);
    await expect(page.getByRole('status', { name: '翻译进度' })).toHaveCount(0);
    release();
    await page.waitForTimeout(800);
    await expect(page.getByRole('status', { name: '翻译进度' })).toHaveCount(0);
    await page.locator('.cv').focus();
    await page.keyboard.press('Control+t');
    await expect(page.getByRole('dialog', { name: '翻译整章' })).toBeVisible();
    await page.keyboard.press('Escape');
  } finally {
    model.setDelay(0);
    release();
    await page.unroute('**/api/session/state');
    await api('PUT', '/api/prefs', { reviewMode: 'anomalies' });
  }
});

test('重译这句 whose source, once saved, was changed elsewhere before it was planned sends nothing', async ({ page }) => {
  await practice(page);
  await quickReady();
  const d = await detail();
  const [one] = d.bubbles;
  await page.locator(`.insp-list .ln[data-id="${one.id}"]`).click();
  let release = () => {};
  const held = new Promise<void>((resolve) => { release = resolve; });
  const asked = { n: 0 };
  await page.route('**/api/session/pages/*/edit', async (route) => {
    const body = route.request().postDataJSON() as { op: string; fields?: Record<string, unknown> };
    if (body.op !== 'update' || !body.fields || !('source' in body.fields) || ++asked.n > 1) return route.continue();
    const response = await route.fetch();                          // saved at the service; answer held
    await held;
    await route.fulfill({ response }).catch(() => undefined);
  });
  const sent = model.seen.length;
  await page.locator('#f-source').fill(`${one.source}（这边改的）`);
  await page.locator('.line-actions').getByRole('button', { name: '重译这句' }).click();
  await expect.poll(() => asked.n).toBe(1);
  await expect.poll(async () => (await detail()).bubbles[0].source).toBe(`${one.source}（这边改的）`);
  await updateLine(d.page.id, one.id, { source: '另一个窗口随后改的原文' });   // after this page's save landed
  release();
  await expect(page.locator('.toast', { hasText: '原文刚在别处被改过' })).toBeVisible();
  await page.waitForTimeout(800);
  expect(model.seen.length).toBe(sent);
  expect((await detail()).bubbles[0].translation).toBe(one.translation);
  await page.unroute('**/api/session/pages/*/edit');
});
