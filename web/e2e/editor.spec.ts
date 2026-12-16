// Phase 2 — the editor against the real service: every canvas gesture and core shortcut of the
// desktop editor, on fresh practice chapters (so no other test sees these edits).
import { expect, test, type Page } from '@playwright/test';
import { readdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { DATA } from './global-setup';
import { api, openWorkbench } from './helpers';

const RAW = path.join(DATA, 'raw', '灯下的修锁铺', '第01话 开张');

interface Bubble { id: number; index: number; points: [number, number][]; translation: string; state: string; ink: { key: string } | null }
interface Detail { page: { id: number; width: number; height: number }; bubbles: Bubble[] }
interface Session { pages: { id: number; name: string }[] }

async function job(id: string) {
  let state = await api<{ status: string; error: string | null }>('GET', `/api/jobs/${id}`);
  while (state.status === 'running') {
    await new Promise((r) => setTimeout(r, 120));
    state = await api('GET', `/api/jobs/${id}`);
  }
  if (state.status !== 'done') throw new Error(state.error ?? 'job failed');
}

/** A new practice chapter, optionally with more pages, opened in the editor. */
async function fresh(page: Page, extraPages = 0) {
  await api('PUT', '/api/prefs', {
    theme: 'light', largeText: false, autoFind: false, tint: true, foldRoles: false, foldLettering: false,
    railOpen: true, inspectorOpen: true,
  });
  if (extraPages) {
    await api('POST', '/api/projects/practice');
    const paths = ['001.png', '002.png', '003.png'].slice(0, extraPages).map((n) => path.join(RAW, n));
    const started = await api<{ id: string }>('POST', '/api/import/run', { paths, intoCurrent: true });
    await job(started.id);
    await openWorkbench(page);
  } else {
    // From the home page, as a first-time user starts it: on the first line, cursor in the translation.
    await api('POST', '/api/session/close');
    await openWorkbench(page);
    await page.getByRole('button', { name: '试用示例' }).first().click();
  }
  await page.locator('.cv-page').waitFor();
  await page.waitForFunction(() => (document.querySelector('.cv-page') as HTMLImageElement | null)?.complete);
  // The practice notice slides in (toast-in, 160ms) as the chapter opens: let it land, so the 0ms
  // checks below see only what the keys themselves start.
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished)));
}

async function session() {
  return (await api<{ session: Session }>('GET', '/api/session/state')).session;
}
async function detail(pageId?: number) {
  const id = pageId ?? (await session()).pages[0].id;
  return api<Detail>('GET', `/api/session/pages/${id}`);
}

/** Page pixels → client pixels, from the stage's own transform. */
async function screen(page: Page, x: number, y: number) {
  return page.evaluate(([px, py]) => {
    const stage = document.querySelector<HTMLElement>('.cv-stage')!;
    const m = new DOMMatrixReadOnly(getComputedStyle(stage).transform);
    const box = document.querySelector('.cv')!.getBoundingClientRect();
    return { x: box.left + m.e + px * m.a, y: box.top + m.f + py * m.a };
  }, [x, y]);
}
function centre(points: [number, number][]): [number, number] {
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  return [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2];
}
function area(points: [number, number][]) {
  let s = 0;
  points.forEach(([x, y], i) => {
    const [nx, ny] = points[(i + 1) % points.length];
    s += x * ny - y * nx;
  });
  return Math.abs(s) / 2;
}
async function stroke(page: Page, pts: [number, number][]) {
  const first = await screen(page, ...pts[0]);
  await page.mouse.move(first.x, first.y);
  await page.mouse.down();
  for (const p of pts.slice(1)) {
    const s = await screen(page, ...p);
    await page.mouse.move(s.x, s.y, { steps: 4 });
  }
  await page.mouse.up();
}
const odometer = (page: Page) => page.locator('.cap-odometer b');
const animations = async (page: Page) => {
  const list = await page.evaluate(() => document.getAnimations().filter((a) => a.playState === 'running').map((a) => {
    const t = (a.effect as KeyframeEffect | null)?.target as Element | null;
    return `${a.constructor.name}:${(a as CSSTransition).transitionProperty ?? (a as CSSAnimation).animationName ?? ''}@${t?.className ?? t?.tagName}`;
  }));
  if (list.length) console.log('ANIMATIONS', JSON.stringify(list));
  return list.length;
};

/** Start (or restart) recording every transition and animation that begins on the page. */
const recordMoves = (page: Page) => page.evaluate(() => {
  const w = window as unknown as { __moves?: string[] };
  if (!w.__moves) {
    w.__moves = [];
    const note = (e: Event) => {
      const t = e.target as Element;
      w.__moves!.push(`${(e as TransitionEvent).propertyName ?? (e as AnimationEvent).animationName}@${t.getAttribute('class') ?? t.tagName}`);
    };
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
  // The practice chapters made here leave the shared recent list with their files.
  for (const name of readdirSync(path.join(DATA, 'projects'))) {
    if (!before.has(name) && name.startsWith('初次练习')) rmSync(path.join(DATA, 'projects', name), { force: true, recursive: true });
  }
  await api('PUT', '/api/prefs', { autoFind: true, foldRoles: false, foldLettering: false, tint: true, reviewMode: 'anomalies' });
});

test('practice opens on its first line; typing re-letters only that dialogue', async ({ page }) => {
  await fresh(page);
  await expect(page.locator('.insp-list .ln[aria-selected="true"] .ln-no')).toHaveText('01');
  await expect(page.locator('#f-translation')).toBeFocused();
  // The welcome notice floats above the capsule, never over its controls.
  const notice = (await page.locator('.toast').first().boundingBox())!;
  const capsule = (await page.locator('.capsule-bar').boundingBox())!;
  expect(notice.y + notice.height).toBeLessThanOrEqual(capsule.y);
  const [one, two] = (await detail()).bubbles;
  const inkOne = await page.locator(`[data-ink="${one.id}"]`).getAttribute('src');
  const inkTwo = await page.locator(`[data-ink="${two.id}"]`).getAttribute('src');
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(`${one.translation}！`);
  await expect(page.locator(`[data-ink="${one.id}"]`)).not.toHaveAttribute('src', inkOne!);
  expect(await page.locator(`[data-ink="${two.id}"]`).getAttribute('src')).toBe(inkTwo);
  await expect(page.locator('#f-translation')).toBeFocused(); // the reply never steals or rewrites the field
  await expect(page.locator('#f-translation')).toHaveValue(`${one.translation}！`);
  // Typing is undone by the field itself (as in the desktop editor), and saved again.
  await page.keyboard.press('Control+Z');
  await expect(page.locator('#f-translation')).toHaveValue(one.translation);
  await expect.poll(async () => (await detail()).bubbles[0].translation).toBe(one.translation);
  // Esc returns to the canvas.
  await page.keyboard.press('Escape');
  await expect(page.locator('.cv')).toBeFocused();
});

test('wheel scrolls then turns pages, arrows and PgDn turn, Ctrl+wheel zooms under the mouse, drag pans', async ({ page }) => {
  await fresh(page, 2);
  await expect(odometer(page)).toHaveText('01');
  const box = (await page.locator('.cv').boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.wheel(0, 120); // one notch on a page wholly in view turns it
  await expect(odometer(page)).toHaveText('02');
  await page.waitForTimeout(200);
  await page.mouse.wheel(0, -120);
  await expect(odometer(page)).toHaveText('01');
  await page.locator('.cv').focus();
  await page.keyboard.press('ArrowRight');
  await expect(odometer(page)).toHaveText('02');
  await page.keyboard.press('ArrowLeft');
  await expect(odometer(page)).toHaveText('01');
  await page.keyboard.press('PageDown');
  await expect(odometer(page)).toHaveText('02');
  await page.keyboard.press('PageUp');
  await expect(odometer(page)).toHaveText('01');

  // Ctrl+wheel: zoom in about the pointer; the page point under it stays put (once the page is
  // larger than the view — smaller, it stays centred, like the desktop canvas).
  const d = await detail();
  const before = await page.locator('.cap-percent').innerText();
  await page.keyboard.press('Control+1');
  await expect(page.locator('.cap-percent')).toHaveText('100%');
  const anchor = await screen(page, d.page.width * 0.3, d.page.height * 0.4);
  await page.mouse.move(anchor.x, anchor.y);
  await page.keyboard.down('Control');
  await page.mouse.wheel(0, -360);
  await page.keyboard.up('Control');
  await expect(page.locator('.cap-percent')).not.toHaveText('100%');
  const after = await screen(page, d.page.width * 0.3, d.page.height * 0.4);
  expect(Math.abs(after.x - anchor.x)).toBeLessThan(2);
  expect(Math.abs(after.y - anchor.y)).toBeLessThan(2);
  // Zoomed in, the wheel scrolls the page instead of turning it.
  await page.mouse.wheel(0, 120);
  await page.waitForTimeout(150);
  await expect(odometer(page)).toHaveText('01');
  // Left-drag on empty paper pans.
  const start = await screen(page, d.page.width * 0.3, d.page.height * 0.4);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x + 60, start.y + 40, { steps: 5 });
  await page.mouse.up();
  const moved = await screen(page, d.page.width * 0.3, d.page.height * 0.4);
  expect(Math.round(moved.x - start.x)).toBeGreaterThan(20);
  expect(Math.round(moved.y - start.y)).toBeGreaterThan(10);
  await expect(page.locator('.insp-hint')).toBeVisible(); // a drag is a pan, never a click
  await page.keyboard.press('F');
  await expect(page.locator('.cap-percent')).toHaveText(before);
});

test('click selects, a vertex drags to reshape, Ctrl+Z puts it back', async ({ page }) => {
  await fresh(page);
  await page.locator('.cv').focus();
  const d = await detail();
  const target = d.bubbles[1];
  const c = await screen(page, ...centre(target.points));
  await page.mouse.click(c.x, c.y);
  await expect(page.locator('.insp-list .ln[aria-selected="true"] .ln-no')).toHaveText('02');
  await expect(page.locator('.cv-handle')).toHaveCount(target.points.length);
  // Click on empty paper clears the selection; the list fills the panel again.
  const empty = await screen(page, d.page.width * 0.04, d.page.height * 0.97);
  await page.mouse.click(empty.x, empty.y);
  await expect(page.locator('.insp-hint')).toBeVisible();
  await page.mouse.click(c.x, c.y);
  const v = await screen(page, ...target.points[0]);
  await page.mouse.move(v.x, v.y);
  await page.mouse.down();
  await page.mouse.move(v.x + 30, v.y + 18, { steps: 6 });
  await page.mouse.up();
  await expect.poll(async () => (await detail()).bubbles[1].points[0][0]).toBeGreaterThan(target.points[0][0] + 10);
  await page.keyboard.press('Control+Z');
  await expect.poll(async () => (await detail()).bubbles[1].points[0][0]).toBeCloseTo(target.points[0][0], 0);
});

test('N circles a new dialogue, C cuts, D deletes — instantly, with undo for each', async ({ page }) => {
  await fresh(page);
  await page.locator('.cv').focus();
  const d = await detail();
  const { width: w, height: h } = d.page;
  await page.keyboard.press('N');
  await expect(page.locator('.modebar')).toContainText('圈选新对白');
  expect(await animations(page)).toBe(0);
  await stroke(page, [[w * 0.1, h * 0.86], [w * 0.3, h * 0.86], [w * 0.3, h * 0.95], [w * 0.1, h * 0.95]]);
  await expect.poll(async () => (await detail()).bubbles.length).toBe(3);
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.keyboard.press('Escape');

  const born = (await detail()).bubbles[2];
  await page.waitForTimeout(400); // the title bar's step track settles after the new line (a mouse action)
  await page.keyboard.press('C');
  await expect(page.locator('.modebar')).toContainText('切割模式');
  expect(await animations(page)).toBe(0);
  await stroke(page, [[w * 0.2, h * 0.84], [w * 0.36, h * 0.84], [w * 0.36, h * 0.97], [w * 0.2, h * 0.97]]);
  await expect.poll(async () => area((await detail()).bubbles[2].points)).toBeLessThan(area(born.points) * 0.8);

  await page.keyboard.press('D');
  await expect(page.locator('.modebar')).toContainText('删除模式');
  const victim = await screen(page, w * 0.14, h * 0.9);
  await page.mouse.move(victim.x, victim.y);
  await expect(page.locator('.cv-doomed')).toHaveCount(1);
  await page.mouse.click(victim.x, victim.y);
  await expect.poll(async () => (await detail()).bubbles.length).toBe(2);
  await page.keyboard.press('Escape');
  await expect(page.locator('.modebar')).toHaveCount(0);

  await page.keyboard.press('Control+Z'); // the deletion
  await expect.poll(async () => (await detail()).bubbles.length).toBe(3);
  await page.keyboard.press('Control+Z'); // the cut
  await expect.poll(async () => area((await detail()).bubbles[2].points)).toBeCloseTo(area(born.points), 0);
  await page.keyboard.press('Control+Y');
  await expect.poll(async () => area((await detail()).bubbles[2].points)).toBeLessThan(area(born.points) * 0.8);

  // Taking the new line back from the keyboard moves the chapter's progress (the title bar's step
  // track) — in 0ms: nothing may start moving after a keystroke, server reply included.
  await page.waitForTimeout(400);
  await recordMoves(page);
  await page.keyboard.press('Control+Z'); // the cut again
  await page.keyboard.press('Control+Z'); // the new line itself
  await expect.poll(async () => (await detail()).bubbles.length).toBe(2);
  await page.keyboard.press('Control+Y');
  await expect.poll(async () => (await detail()).bubbles.length).toBe(3);
  await page.waitForTimeout(500);
  expect(await recordedMoves(page)).toEqual([]);
});

test('Space shows the page as drawn, T and 着色 toggle the status tint, 原图 hides the lettering', async ({ page }) => {
  await fresh(page);
  await page.locator('.cv').focus();
  const ink = page.locator('[data-ink]').first();
  await expect(ink).toBeVisible();
  await page.keyboard.down(' ');
  await expect(page.locator('.cv')).toHaveClass(/peeking/);
  await expect(ink).toBeHidden();
  await expect(page.locator('.cv-outline')).toHaveCount(0);
  await page.keyboard.up(' ');
  await expect(ink).toBeVisible();
  await expect(page.locator('.cv-outline')).toHaveCount(2);

  await expect(page.locator('.cv-outline.tinted')).toHaveCount(1); // the selected one is drawn as selected
  await recordMoves(page);
  await page.keyboard.press('T');
  await expect(page.locator('.cv-outline.tinted')).toHaveCount(0);
  expect(await animations(page)).toBe(0);
  expect(await recordedMoves(page)).toEqual([]);
  await expect.poll(async () => (await api<{ prefs: { tint: boolean } }>('GET', '/api/bootstrap')).prefs.tint).toBe(false);
  await page.locator('.cap-tint .ink').click();
  await expect(page.locator('.cv-outline.tinted')).toHaveCount(1);

  await page.getByRole('tab', { name: '原图' }).click();
  await expect(ink).toBeHidden();
  await page.getByRole('tab', { name: '译文' }).click();
  await expect(ink).toBeVisible();
});

test('right-click opens the dialogue menu and the page menu', async ({ page }) => {
  await fresh(page);
  const d = await detail();
  const first = d.bubbles[0];
  const c = await screen(page, ...centre(first.points));
  await page.mouse.click(c.x, c.y, { button: 'right' });
  const menu = page.getByRole('menu');
  await expect(menu).toContainText('对白 1');
  await expect(menu.getByRole('menuitem', { name: '重画气泡轮廓' })).toBeVisible();
  await menu.getByRole('menuitem', { name: '阅读顺序延后一位' }).click();
  await expect.poll(async () => (await detail()).bubbles[1].id).toBe(first.id);
  await page.keyboard.press('Control+Z');
  await expect.poll(async () => (await detail()).bubbles[0].id).toBe(first.id);

  await page.mouse.click(c.x, c.y, { button: 'right' });
  await page.getByRole('menuitem', { name: '创建对白副本' }).click();
  await expect.poll(async () => (await detail()).bubbles.length).toBe(3);

  const empty = await screen(page, d.page.width * 0.04, d.page.height * 0.97);
  await page.mouse.click(empty.x, empty.y, { button: 'right' });
  await expect(page.getByRole('menu')).toContainText('圈选新对白');
  await expect(page.getByRole('menuitem', { name: /粘贴对白/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toHaveCount(0);
});

test('Ctrl+Enter confirms the line and jumps to the next unfinished one', async ({ page }) => {
  await fresh(page);
  const [one, two] = (await detail()).bubbles;
  await expect(page.locator('#f-translation')).toBeFocused();
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(two.id));
  await expect(page.locator('#f-translation')).toBeFocused();
  await expect(page.locator('.sb-message')).toContainText('已定稿');
  await page.keyboard.press('Control+Enter');
  await expect.poll(async () => (await detail()).bubbles[1].state).toBe('confirmed');
  await expect(page.locator('.sb-message')).toContainText('整章的对白都已定稿');
  // Alt+↑ moves back a line without confirming anything.
  await page.keyboard.press('Alt+ArrowUp');
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(one.id));
  // The capsule's task follows the chapter.
  await expect(page.locator('.cap-main')).toContainText('选择导出格式');
});

test('逐句定稿: the capsule finalises a corrected line in one click; the chapter opens on its next line', async ({ page }) => {
  await api('PUT', '/api/prefs', { reviewMode: 'every' });
  await fresh(page);
  const [one, two] = (await detail()).bubbles;
  const main = page.locator('.cap-main');
  await expect(main).toContainText('定稿并继续');
  // Correcting the draft by hand keeps the button: no 定位 click, and the corrected line is finalised.
  await page.keyboard.type('！');
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('manual');
  await expect(main).toContainText('定稿并继续');
  await main.click();
  await expect.poll(async () => (await detail()).bubbles[0].state).toBe('confirmed');
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(two.id));
  // Opened again with nothing selected, proofreading carries on at the line still to check.
  await page.reload();
  await page.locator('.cv-page').waitFor();
  await expect(page.locator('.insp-list .ln[aria-selected="true"]')).toHaveAttribute('data-id', String(two.id));
  await expect(main).toContainText('定稿并继续');
  expect(one.id).not.toBe(two.id);
  // 只看异常 (the default): with no doubt left, nothing waits line by line.
  await api('PUT', '/api/prefs', { reviewMode: 'anomalies' });
  await page.reload();
  await page.locator('.cv-page').waitFor();
  await expect(main).toContainText('选择导出格式');
});

test('the page rail moves, renames and deletes pages, each undoable', async ({ page }) => {
  await fresh(page, 2);
  const before = (await session()).pages;
  const rail = page.locator('.rail-page');
  await expect(rail).toHaveCount(3);
  await rail.nth(1).click({ button: 'right' });
  await page.getByRole('menuitem', { name: '下移一页' }).click();
  await expect.poll(async () => (await session()).pages.map((p) => p.id)).toEqual([before[0].id, before[2].id, before[1].id]);
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Z');
  await expect.poll(async () => (await session()).pages.map((p) => p.id)).toEqual(before.map((p) => p.id));

  await rail.nth(0).click();
  await page.keyboard.press('F2');
  await page.locator('.sheet input').fill('第一页');
  await page.keyboard.press('Enter');
  await expect.poll(async () => (await session()).pages[0].name).toBe('第一页');

  await rail.nth(2).click({ button: 'right' });
  await page.getByRole('menuitem', { name: '删除这一页' }).click();
  await expect(rail).toHaveCount(2);
  await page.locator('.cv').focus();
  await page.keyboard.press('Control+Z');
  await expect(rail).toHaveCount(3);
});

test('finding dialogue streams its progress and lands each page live', async ({ page }) => {
  test.skip(!(await api<{ modelsAvailable: boolean }>('GET', '/api/bootstrap')).modelsAvailable, 'local models not installed');
  test.setTimeout(180_000);
  await fresh(page, 1);
  const pages = (await session()).pages;
  await expect(page.locator('.rail-page').nth(1)).toContainText('待找对白');
  await expect(page.locator('.cap-main')).toContainText('自动找对白');
  await page.locator('.cap-main').click();
  await expect(page.locator('.sb-scan')).toBeVisible();
  await expect(page.locator('.cap-main')).toContainText('停止识别');
  await expect(page.locator('.sb-scan')).toHaveCount(0, { timeout: 150_000 });
  await expect(page.locator('.rail-page').nth(1)).not.toContainText('待找对白');
  const found = await detail(pages[1].id);
  await page.locator('.rail-page').nth(1).click();
  await expect(page.locator('.insp-list .ln')).toHaveCount(found.bubbles.length);
  // The whole scan is one undo step.
  await expect(page.locator('.cap-history button').first()).toHaveAttribute('title', /撤销/);
});

test('a scan\'s 开始 or 停止 answered after the scan ended does not show it running again', async ({ page }) => {
  test.skip(!(await api<{ modelsAvailable: boolean }>('GET', '/api/bootstrap')).modelsAvailable, 'local models not installed');
  test.setTimeout(240_000);
  const scan = page.locator('.sb-scan');
  const settled = async () => {
    await page.waitForTimeout(800);
    await expect(scan).toHaveCount(0);
    await expect(page.locator('.cap-main')).not.toContainText('停止识别');
    expect((await api<{ scan: { running: boolean } }>('GET', '/api/session/state')).scan.running).toBe(false);
  };
  for (const which of ['scan', 'scan/stop']) {
    await page.goto('about:blank');                                 // the same address again would not reload
    await fresh(page, 1);
    let release = () => {};
    const held = new Promise<void>((resolve) => { release = resolve; });
    const asked = { n: 0 };
    await page.route(`**/api/session/${which}`, async (route) => {
      if (route.request().method() !== 'POST' || ++asked.n > 1) return route.continue();
      const response = await route.fetch();
      await held;
      await route.fulfill({ response }).catch(() => undefined);
    });
    await expect(page.locator('.cap-main')).toContainText('自动找对白');
    await page.locator('.cap-main').click();
    await expect(scan).toBeVisible();
    if (which === 'scan/stop') {
      await expect(page.locator('.cap-main')).toContainText('停止识别');
      await page.locator('.cap-main').click();
    }
    await expect.poll(() => asked.n).toBe(1);
    // The scan ends (or stops) at the service and here, the answer still held.
    await expect(scan).toHaveCount(0, { timeout: 150_000 });
    await expect.poll(async () => (await api<{ scan: { running: boolean } }>('GET', '/api/session/state')).scan.running).toBe(false);
    release();
    await settled();
    await page.unroute(`**/api/session/${which}`);
  }
});
