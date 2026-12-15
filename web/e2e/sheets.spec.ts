// 模型服务 presets and a stray press that loses nothing: the translation sheet's service picker
// (presets fill the address and offer their models; a custom API lists its own models with the key
// typed), and sheets that stay open on a press outside, a title bar that waits while one is open,
// and pasted WorkBuddy replies that are never dropped without asking. Nothing here is sent, so the
// remembered translation settings stay as they were. Screens for review go to shots/.
import { expect, test, type Page } from '@playwright/test';
import { readdirSync, rmSync } from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const SHOTS = path.join(path.dirname(fileURLToPath(import.meta.url)), 'shots');

/** An OpenAI-compatible service on 127.0.0.1 that lists its models; /denied/… refuses every key. */
function fakeService() {
  const asked: { path: string; auth: string }[] = [];
  const srv = http.createServer((req, res) => {
    asked.push({ path: req.url ?? '', auth: req.headers.authorization ?? '' });
    if (req.method === 'GET' && req.url === '/v1/models') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ data: [{ id: 'beta-chat' }, { id: 'alpha-chat' }, { id: 'text-embedding-x' }] }));
    } else if (req.url?.startsWith('/denied/')) {
      res.writeHead(401, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ error: { message: 'invalid api key' } }));
    } else {
      res.writeHead(404);
      res.end();
    }
  });
  return {
    asked,
    start: () => new Promise<string>((resolve) => srv.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(srv.address() as AddressInfo).port}`))),
    stop: () => new Promise<void>((resolve) => srv.close(() => resolve())),
  };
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

const service = fakeService();
let origin = '';
const before = new Set(readdirSync(path.join(DATA, 'projects')));
let settingsBefore: unknown;

test.beforeAll(async () => {
  origin = await service.start();
  settingsBefore = await api('GET', '/api/translate/settings');
});

test.afterAll(async () => {
  await service.stop();
  // Nothing was sent: the remembered translation settings are exactly as they were.
  expect(await api('GET', '/api/translate/settings')).toEqual(settingsBefore);
  await api('POST', '/api/session/close');
  for (const name of readdirSync(path.join(DATA, 'projects'))) {
    if (!before.has(name) && name.startsWith('初次练习')) rmSync(path.join(DATA, 'projects', name), { force: true, recursive: true });
  }
  await api('PUT', '/api/prefs', { theme: 'light', autoFind: true, autoContinue: false });
});

test('模型服务: a preset fills the address and offers its models; a custom API lists its own', async ({ page }) => {
  await practice(page);
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await sheet.getByRole('tab', { name: '模型 API' }).click();
  const pick = sheet.getByRole('button', { name: /服务商/ });
  await expect(pick).toBeVisible();

  // The menu: services in China, abroad and on this computer, then 自定义 API.
  await pick.click();
  const menu = page.getByRole('menu', { name: '选择模型服务' });
  await expect(menu.locator('.menu-heading')).toHaveText(['国内服务', '海外服务', '本机运行']);
  for (const name of ['DeepSeek', '通义千问', '智谱 GLM', 'Kimi', '豆包', '硅基流动', 'OpenAI', 'Claude', 'Gemini', 'OpenRouter', 'Ollama', 'LM Studio']) {
    await expect(menu.getByRole('menuitemcheckbox', { name: new RegExp(`^${name}`) })).toHaveCount(1);
  }
  await expect(menu.getByRole('menuitemcheckbox', { name: /自定义 API/ })).toBeVisible();
  await page.screenshot({ path: path.join(SHOTS, '43-model-service-menu-light.png') });

  // DeepSeek: its address is shown, not typed; its models are chips; where its keys come from.
  await menu.getByRole('menuitemcheckbox', { name: /^DeepSeek/ }).click();
  await expect(menu).toHaveCount(0);
  await expect(pick).toContainText('DeepSeek');
  await expect(pick).toContainText('api.deepseek.com/v1');
  await expect(sheet.getByLabel('服务地址')).toHaveCount(0);
  const chips = sheet.getByRole('radiogroup', { name: '推荐模型' }).getByRole('radio');
  await expect(chips).toHaveText(['deepseek-v4-pro旗舰', 'deepseek-flash快速 · 便宜']);
  await expect(chips.nth(0)).toHaveAttribute('aria-checked', 'true');
  const modelField = sheet.getByLabel('模型', { exact: true });
  await expect(modelField).toHaveValue('deepseek-v4-pro');
  await expect(sheet.locator('.ms-keynote')).toContainText('密钥在 platform.deepseek.com 获取');
  await expect(sheet.locator('.tr-note')).toContainText('对白和相关资料将发给 api.deepseek.com');

  // The chips are one radio group: arrows move the choice at once (0ms, nothing animates).
  await chips.nth(0).focus();
  await recordMoves(page);
  await page.keyboard.press('ArrowRight');
  await expect(chips.nth(1)).toHaveAttribute('aria-checked', 'true');
  await expect(chips.nth(1)).toBeFocused();
  await expect(modelField).toHaveValue('deepseek-flash');
  await page.waitForTimeout(200);
  expect((await recordedMoves(page)).filter((m) => m.includes('ms-'))).toEqual([]);

  // 改地址 opens the preset's address for editing (another region, a proxy).
  await sheet.getByRole('button', { name: '改地址' }).click();
  await expect(sheet.getByLabel('服务地址')).toBeFocused();
  await expect(sheet.getByLabel('服务地址')).toHaveValue('https://api.deepseek.com/v1');

  // 自定义 API: an empty address of our own, and the service's own model list on request.
  await pick.click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  const address = sheet.getByLabel('服务地址');
  await expect(address).toBeFocused();
  await expect(address).toHaveValue('');
  await expect(pick).toContainText('自定义 API');
  await expect(sheet.getByRole('radiogroup', { name: '推荐模型' })).toHaveCount(0);
  await expect(sheet.locator('.ms-keynote')).toContainText('兼容 OpenAI');
  await address.fill(`${origin}/v1`);
  await modelField.fill('');
  const fetchList = sheet.getByRole('button', { name: '获取模型列表' });
  await fetchList.click();
  const hint = sheet.locator('.ms-hint');
  await expect(hint).toHaveText('已获取 2 个模型，在输入框里选择或搜索。');
  // Not a chat model (embeddings) is left out; with nothing chosen, the first is taken.
  await expect(sheet.locator('.ms datalist option')).toHaveCount(2);
  await expect(modelField).toHaveValue('alpha-chat');
  expect(service.asked.at(-1)).toEqual({ path: '/v1/models', auth: '' });
  // A key typed now goes with the request; a refused key is named.
  await sheet.getByLabel('API 密钥').fill('sk-test-0000');
  await fetchList.click();
  await expect.poll(() => service.asked.at(-1)).toEqual({ path: '/v1/models', auth: 'Bearer sk-test-0000' });
  await expect(hint).toHaveText('已获取 2 个模型，在输入框里选择或搜索。');
  await page.screenshot({ path: path.join(SHOTS, '44-model-service-custom-light.png') });
  await address.fill(`${origin}/denied/v1`);
  await fetchList.click();
  await expect(sheet.locator('.ms-hint.bad')).toContainText('密钥');

  // Night: Kimi picked from the menu, seen in the other theme.
  await page.keyboard.press('Control+Shift+t');
  await pick.click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /^Kimi/ }).click();
  await expect(pick).toContainText('Kimi');
  // A key typed for one service is never carried to another.
  await expect(sheet.getByLabel('API 密钥')).toHaveValue('');
  await expect(chips).toHaveCount(3);
  await expect(chips.nth(0)).toHaveAttribute('aria-checked', 'true');
  await page.screenshot({ path: path.join(SHOTS, '45-model-service-dark.png') });
  await page.keyboard.press('Control+Shift+t');

  // No address at all (自定义 API, then closed): it opens asking for a service, and a send names it.
  await pick.click();
  await page.getByRole('menu', { name: '选择模型服务' }).getByRole('menuitemcheckbox', { name: /自定义 API/ }).click();
  await expect(sheet.getByLabel('服务地址')).toHaveValue('');
  await page.keyboard.press('Escape');
  await expect(page.locator('.sheet')).toHaveCount(0);
  await page.keyboard.press('Control+t');
  await expect(pick).toContainText('选择服务商');
  await expect(sheet.getByLabel('服务地址')).toHaveCount(0);
  await expect(sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' })).toHaveAttribute('aria-checked', 'false');
  await sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' }).click();
  await expect(sheet.locator('.tr-ok')).toHaveText('填写服务地址');
  await sheet.locator('.tr-ok').click();
  await expect(pick).toBeFocused();
  await expect(pick).toHaveAttribute('aria-invalid', 'true');
  await page.keyboard.press('Escape');
  await expect(page.locator('.sheet')).toHaveCount(0);
});

test('a stray press loses nothing: sheets stay, the title bar waits, pasted replies are asked about', async ({ page }) => {
  await practice(page);
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  const redo = sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' });
  await redo.click();
  await expect(redo).toHaveAttribute('aria-checked', 'true');
  await expect(sheet.locator('.tr-count')).toContainText('待翻译 2 句');

  // A press on the dimmed page beside the sheet: it stays, and its frame points at itself.
  await recordMoves(page);
  await page.mouse.click(200, 450);
  await expect(sheet).toBeVisible();
  await expect(page.locator('.sheet')).toHaveAttribute('data-nudge', '');
  await expect(redo).toHaveAttribute('aria-checked', 'true');
  await page.screenshot({ path: path.join(SHOTS, '46-sheet-stays-light.png') });
  await expect(page.locator('.sheet')).not.toHaveAttribute('data-nudge', '', { timeout: 2000 });
  expect((await recordedMoves(page)).filter((m) => m.includes('sheet'))).toEqual([]);

  // The title bar's way out waits while the sheet is open: 首页, the steps, search and Ctrl+K.
  await expect(page.locator('.tb-way')).toHaveAttribute('data-locked', '');
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(sheet).toBeVisible();
  await expect(page.locator('.cv-page')).toBeVisible();
  await page.locator('.tb-way button.step').first().click();
  await expect(page.getByRole('menu')).toHaveCount(0);
  await page.locator('.tb-search').click();
  await page.keyboard.press('Control+k');
  await expect(page.getByRole('dialog', { name: '命令面板' })).toHaveCount(0);
  await expect(sheet).toBeVisible();

  // WorkBuddy: a pasted reply is never dropped without asking — not by Esc, not by 返回设置.
  await sheet.locator('.tr-ok').click();
  const ex = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await expect(ex).toBeVisible();
  const reply = ex.locator('.wb-reply');
  await reply.fill('{"translations": []}');
  await page.keyboard.press('Escape');
  const ask = page.getByRole('dialog', { name: '放弃已粘贴的 1 批回复？' });
  await expect(ask).toBeVisible();
  await expect(ask.getByRole('button', { name: '继续粘贴' })).toBeFocused();
  await page.screenshot({ path: path.join(SHOTS, '47-discard-replies-light.png') });
  await page.keyboard.press('Escape');                       // Esc on the question keeps the work
  await expect(ask).toHaveCount(0);
  await expect(reply).toHaveValue('{"translations": []}');
  await ex.getByRole('button', { name: '返回设置' }).click();
  await expect(ask).toBeVisible();
  await ask.getByRole('button', { name: '放弃' }).click();
  await expect(page.getByRole('dialog', { name: '翻译整章' })).toBeVisible();

  // Closed without sending, the choices come back when it opens again.
  await page.keyboard.press('Escape');
  await expect(page.locator('.sheet')).toHaveCount(0);
  await expect(page.locator('.tb-way')).not.toHaveAttribute('data-locked', '');
  await page.keyboard.press('Control+t');
  await expect(page.getByRole('dialog', { name: '翻译整章' }).locator('.tr-ok')).toBeVisible();
  await page.keyboard.press('Escape');

  // 操作指南 only reads: a press outside closes it.
  await page.keyboard.press('F1');
  await expect(page.getByRole('dialog', { name: '操作指南与快捷键' })).toBeVisible();
  await page.mouse.click(200, 450);
  await expect(page.locator('.sheet')).toHaveCount(0);
  // With no sheet open the way out works again.
  await page.locator('.tb-crumb').getByRole('button', { name: '首页' }).click();
  await expect(page.locator('.cv-page')).toHaveCount(0);
});
