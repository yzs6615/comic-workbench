// Starts the real local service (web_app.py --serve) on isolated data, then fills the recent
// list and the shelf through the public API, exactly as a user would by opening and importing.
import { execFileSync, spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(here, '..', '..');
export const DATA = path.join(here, '.data');
export const STATE = path.join(DATA, 'server.json');
const PYTHON = path.join(ROOT, '.venv', 'Scripts', 'python.exe');

async function call<T>(origin: string, token: string, method: string, url: string, body?: unknown): Promise<T> {
  const response = await fetch(origin + url, {
    method,
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`${method} ${url} → ${response.status} ${await response.text()}`);
  return (await response.json()) as T;
}

export default async function globalSetup() {
  execFileSync(PYTHON, ['-X', 'utf8', path.join(here, 'prepare.py'), DATA], { cwd: ROOT, stdio: 'inherit' });
  mkdirSync(path.join(DATA, 'logs'), { recursive: true });

  const child = spawn(
    PYTHON,
    [
      '-X', 'utf8', 'web_app.py', '--serve',
      '--projects', path.join(DATA, 'projects'),
      '--library', path.join(DATA, 'library', 'library.sqlite3'),
      '--settings', path.join(DATA, 'settings'),
    ],
    { cwd: ROOT, env: { ...process.env, PYTHONIOENCODING: 'utf-8', QT_QPA_PLATFORM: 'offscreen' }, windowsHide: true },
  );
  const url = await new Promise<string>((resolve, reject) => {
    let out = '';
    const timer = setTimeout(() => reject(new Error(`service did not start:\n${out}`)), 60_000);
    const onData = (chunk: Buffer) => {
      out += chunk.toString('utf8');
      const match = out.match(/(http:\/\/127\.0\.0\.1:\d+\/#t=[\w-]+)/);
      if (match) {
        clearTimeout(timer);
        resolve(match[1]);
      }
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', onData);
    child.on('exit', (code) => reject(new Error(`service exited (${code}):\n${out}`)));
  });
  const origin = url.slice(0, url.indexOf('/#'));
  const token = url.slice(url.indexOf('#t=') + 3);

  // Recent list: oldest first, so the long chapter ends up on top.
  const projects = path.join(DATA, 'projects');
  for (const name of ['排练场的两句对白', '排练场（校对稿）', '修锁铺的一天', '义演之夜', '第42话 雨夜的约定']) {
    await call(origin, token, 'POST', '/api/projects/open', { path: path.join(projects, `${name}.comicproj`) });
  }
  // Shelf: import the raw three-chapter series folder.
  const series = path.join(DATA, 'raw', '灯下的修锁铺');
  const plan = await call<{ kind: string }>(origin, token, 'POST', '/api/import/plan', { paths: [series] });
  if (plan.kind !== 'series') throw new Error(`expected a series plan, got ${plan.kind}`);
  let job = await call<{ id: string; status: string; error: string | null }>(origin, token, 'POST', '/api/import/run', { paths: [series] });
  while (job.status === 'running') {
    await new Promise((r) => setTimeout(r, 150));
    job = await call(origin, token, 'GET', `/api/jobs/${job.id}`);
  }
  if (job.status !== 'done') throw new Error(`series import failed: ${job.error}`);
  // Closing names the opening it closes (X-Open-Id), as the page does.
  const opened = await call<{ session: { openId: string } | null }>(origin, token, 'GET', '/api/session/state');
  await fetch(origin + '/api/session/close', {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'X-Open-Id': opened.session?.openId ?? '' },
  });

  writeFileSync(STATE, JSON.stringify({ origin, token, pid: child.pid }), 'utf8');
  child.stdout.removeAllListeners('data');
  child.stderr.removeAllListeners('data');
  child.stdout.resume();
  child.stderr.resume();
  child.unref();
}
