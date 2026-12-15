// 设置 (Ctrl+,): one place for appearance, workflow, the translation defaults, files, keys and the
// install. Switches apply at once; the translation service waits for 保存 and asks before an unsaved
// change is thrown away. 自动接续 does what it says: after a whole chapter is translated it goes on to
// the next step that 校对方式 leaves. The isolated Translation.ini and Workbench.ini are restored.
import { expect, test, type Page } from '@playwright/test';
import { existsSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const TRANSLATION = path.join(DATA, 'settings', 'Translation.ini');
const WORKBENCH = path.join(DATA, 'settings', 'Workbench.ini');
let translationBefore: string | null = null;
let workbenchBefore: string | null = null;

interface Prefs { theme: string; largeText: boolean; autoContinue: boolean; reviewMode: string; tint: boolean }
interface Defaults { language: string; channel: string; endpoint: string; model: string; hasKey: boolean }
interface Bubble { id: number; state: string }

test.describe.configure({ mode: 'serial' });

test.beforeAll(() => {
  translationBefore = existsSync(TRANSLATION) ? readFileSync(TRANSLATION, 'utf8') : null;
  workbenchBefore = existsSync(WORKBENCH) ? readFileSync(WORKBENCH, 'utf8') : null;
});

test.afterAll(async () => {
  await api('POST', '/api/session/close').catch(() => undefined);
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoFind: false, autoContinue: false, reviewMode: 'anomalies' });
  for (const [file, before] of [[TRANSLATION, translationBefore], [WORKBENCH, workbenchBefore]] as const) {
    if (before === null) rmSync(file, { force: true });
    else writeFileSync(file, before, 'utf8');
  }
});

const prefs = async () => (await api<{ prefs: Prefs }>('GET', '/api/bootstrap')).prefs;
const room = (page: Page) => page.getByRole('dialog', { name: '设置' });

async function home(page: Page) {
  await api('POST', '/api/session/close').catch(() => undefined);
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoFind: false, autoContinue: false, reviewMode: 'anomalies', tint: true });
  await openWorkbench(page);
  await page.locator('.home').waitFor();
}

test('three ways in: the gear, Ctrl+, and Ctrl+K; sections by click and by arrow keys; Esc closes', async ({ page }) => {
  await home(page);
  await page.getByRole('button', { name: '设置', exact: true }).click();
  await expect(room(page)).toBeVisible();
  const tabs = room(page).getByRole('tablist', { name: '设置分区' }).getByRole('tab');
  await expect(tabs).toHaveText([/外观/, /流程/, /翻译/, /文件/, /快捷键/, /关于/]);
  await expect(tabs.first()).toHaveAttribute('aria-selected', 'true');
  await tabs.first().focus();
  await page.keyboard.press('ArrowDown');
  await expect(tabs.nth(1)).toHaveAttribute('aria-selected', 'true');
  await expect(tabs.nth(1)).toBeFocused();
  await expect(room(page).locator('.st-head h3')).toHaveText('流程');
  await page.keyboard.press('End');
  await expect(room(page).locator('.st-head h3')).toHaveText('关于');
  await expect(room(page).locator('.st-facts')).toContainText(/v\d+\.\d+/);
  await page.keyboard.press('Escape');
  await expect(room(page)).toHaveCount(0);

  await page.keyboard.press('Control+Comma');
  await expect(room(page)).toBeVisible();
  // A press outside points at the room; it stays open.
  await page.mouse.click(8, 300);
  await expect(room(page)).toBeVisible();
  await room(page).getByRole('button', { name: /关闭设置/ }).click();
  await expect(room(page)).toHaveCount(0);

  await page.keyboard.press('Control+k');
  await page.getByRole('combobox').fill('快捷键一览');
  await page.keyboard.press('Enter');
  await expect(room(page).locator('.st-head h3')).toHaveText('快捷键');
  await expect(room(page).locator('.st-keylist').first()).toContainText('Ctrl+,');
  await page.keyboard.press('Escape');
});

test('外观 and 流程 switches apply at once and are kept', async ({ page }) => {
  await home(page);
  await page.keyboard.press('Control+Comma');
  await room(page).getByRole('tab', { name: '墨韻' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await room(page).getByRole('switch', { name: '大字可读' }).click();
  await expect(page.locator('html')).toHaveAttribute('data-large', 'true');
  await room(page).getByRole('switch', { name: '按状态着色' }).click();
  await expect.poll(async () => (await prefs()).tint).toBe(false);
  await expect.poll(async () => (await prefs()).largeText).toBe(true);
  expect((await prefs()).theme).toBe('dark');
  await room(page).getByRole('switch', { name: '大字可读' }).click();
  await room(page).getByRole('tab', { name: '原稿' }).click();
  await room(page).getByRole('switch', { name: '按状态着色' }).click();

  await room(page).getByRole('tab', { name: /流程/ }).click();
  // The seal in the title bar and this switch are one setting.
  const seal = page.getByRole('button', { name: '自动接续' });
  await expect(seal).toHaveAttribute('aria-pressed', 'false');
  await room(page).getByRole('switch', { name: '自动接续' }).click();
  await expect(seal).toHaveAttribute('aria-pressed', 'true');
  await expect(seal).toHaveAttribute('title', /找完对白后打开「翻译对白」/);
  await expect.poll(async () => (await prefs()).autoContinue).toBe(true);
  await room(page).getByRole('switch', { name: '自动接续' }).click();

  const modes = room(page).getByRole('radiogroup', { name: '校对方式' }).getByRole('radio');
  await expect(modes).toHaveText([/只看异常.*推荐/, /全按建议/, /逐句定稿/]);
  await expect(modes.first()).toHaveAttribute('aria-checked', 'true');
  await modes.nth(2).click();
  await expect(modes.nth(2)).toHaveAttribute('aria-checked', 'true');
  await expect.poll(async () => (await prefs()).reviewMode).toBe('every');
  await modes.first().click();
  await expect.poll(async () => (await prefs()).reviewMode).toBe('anomalies');
  await page.keyboard.press('Escape');
});

test('翻译: the defaults the translation sheet opens with; 保存 only when changed; unsaved changes ask first', async ({ page }) => {
  await home(page);
  await page.keyboard.press('Control+Comma');
  await room(page).getByRole('tab', { name: /翻译/ }).click();
  const language = room(page).getByRole('combobox', { name: '译文语言' });
  await expect(language).toBeVisible();
  await expect(room(page).getByRole('button', { name: '保存' })).toHaveCount(0);

  await room(page).getByRole('radio', { name: /模型 API/ }).click();
  await expect(room(page).getByRole('button', { name: '保存' })).toBeVisible();
  // A remote address without HTTPS is refused, and nothing is stored.
  await room(page).getByRole('button', { name: '改地址' }).click();
  const address = room(page).getByRole('textbox', { name: '服务地址' });
  await address.fill('http://example.invalid/v1');
  await room(page).getByPlaceholder('模型名称').fill('test-model');
  await room(page).getByRole('button', { name: '保存' }).click();
  await expect(page.locator('.toasts .toast').last()).toContainText('HTTPS');
  expect((await api<Defaults>('GET', '/api/translate/settings')).model).not.toBe('test-model');

  await address.fill('http://127.0.0.1:9/v1');
  await room(page).getByRole('button', { name: '保存' }).click();
  await expect(page.locator('.toasts .toast').last()).toContainText('翻译设置已保存');
  await expect(room(page).getByRole('button', { name: '保存' })).toHaveCount(0);
  const saved = await api<Defaults>('GET', '/api/translate/settings');
  expect(saved).toMatchObject({ channel: 'api', endpoint: 'http://127.0.0.1:9/v1', model: 'test-model' });

  // An unsaved change: closing asks, and going back keeps it.
  await room(page).getByRole('radio', { name: /WorkBuddy/ }).click();
  await page.keyboard.press('Escape');
  const ask = page.getByRole('dialog', { name: '翻译设置还没保存' });
  await expect(ask).toBeVisible();
  await ask.getByRole('button', { name: '回去保存' }).click();
  await expect(room(page).getByRole('radio', { name: /WorkBuddy/ })).toHaveAttribute('aria-checked', 'true');
  await page.keyboard.press('Escape');
  await page.getByRole('dialog', { name: '翻译设置还没保存' }).getByRole('button', { name: '放弃' }).click();
  await expect(room(page)).toHaveCount(0);
  expect((await api<Defaults>('GET', '/api/translate/settings')).channel).toBe('api');
});

/** A whole-chapter WorkBuddy run on the practice chapter, its reply typed in. */
async function translateChapter(page: Page) {
  const s = await api<{ session: { pages: { id: number }[] } }>('GET', '/api/session/state');
  const lines = (await api<{ bubbles: Bubble[] }>('GET', `/api/session/pages/${s.session.pages[0].id}`)).bubbles;
  await page.keyboard.press('Control+t');
  const sheet = page.getByRole('dialog', { name: '翻译整章' });
  const redo = sheet.getByRole('switch', { name: '重新翻译范围内已有的机器译文' });
  await sheet.locator('.tr-ok').waitFor();
  if (!(await redo.isVisible())) await sheet.getByRole('button', { name: /更改设置/ }).click();
  await redo.click();
  await sheet.locator('.tr-ok').click();
  const ex = page.getByRole('dialog', { name: 'WorkBuddy 翻译' });
  await ex.locator('.wb-reply').fill(JSON.stringify({
    translations: lines.map((b) => ({
      id: b.id, text: `接续 ${b.id}`, speaker: '', listener: '',
      lettering: { tone: '平静', style: 'dialogue', weight: 'normal', size_percent: 100, family: 'ChillRoundF', font_reason: '平常对白。' },
    })),
  }));
  await expect(ex.locator('.wb-ready')).toHaveText('已就绪 1 / 1 批');
  await ex.getByRole('button', { name: '使用全部译文' }).click();
}

test('自动接续 after a whole chapter: 只看异常 opens 导出, 逐句定稿 opens 整章校对; off, nothing opens', async ({ page }) => {
  await api('PUT', '/api/translate/settings', { channel: 'workbuddy' });
  for (const [mode, auto] of [['anomalies', true], ['every', true], ['anomalies', false]] as const) {
    await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoFind: false, autoContinue: auto, reviewMode: mode, railOpen: true, inspectorOpen: true });
    await api('POST', '/api/projects/practice');
    await page.goto('about:blank');   // the same address again would not reload the page
    await openWorkbench(page);
    await page.locator('.cv-page').waitFor();
    await page.waitForFunction(() => (document.querySelector('.cv-page') as HTMLImageElement | null)?.complete);
    await translateChapter(page);
    await expect(page.locator('.sb-message')).toContainText('已保存');
    if (!auto) {
      await page.waitForTimeout(800);
      await expect(page.locator('.sheet, .rv')).toHaveCount(0);
    } else if (mode === 'anomalies') {
      await expect(page.getByRole('dialog', { name: '导出整章' })).toBeVisible();
      await page.keyboard.press('Escape');
    } else {
      await expect(page.locator('.rv')).toBeVisible();
      await expect(page.locator('.rv-head h2')).toContainText('整章校对');
    }
  }
});

test('the capsule’s keys do what they say: F6 runs its task, holding Space shows the original from anywhere', async ({ page }) => {
  await api('PUT', '/api/prefs', { theme: 'light', largeText: false, autoFind: false, autoContinue: false, reviewMode: 'anomalies', railOpen: true, inspectorOpen: true });
  await api('POST', '/api/projects/practice');
  await page.goto('about:blank');
  await openWorkbench(page);
  await page.locator('.cv-page').waitFor();
  await expect(page.locator('.cap-main')).toContainText('选择导出格式');
  await expect(page.locator('.cap-main .kbd')).toHaveText('F6');
  await page.keyboard.press('F6');
  await expect(page.getByRole('dialog', { name: '导出整章' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.locator('.sheet')).toHaveCount(0);

  // Focus on a capsule button, not the canvas: Space still peeks, and does not press the button.
  const shown = page.getByRole('tab', { name: '译文' });
  await expect(shown).toHaveAttribute('aria-selected', 'true');
  await page.getByRole('button', { name: /着色|重做|撤销/ }).first().focus();
  await page.keyboard.down('Space');
  await expect(page.locator('.cv')).toHaveClass(/peeking/);
  await page.keyboard.up('Space');
  await expect(page.locator('.cv')).not.toHaveClass(/peeking/);
  await expect(shown).toHaveAttribute('aria-selected', 'true');
});
