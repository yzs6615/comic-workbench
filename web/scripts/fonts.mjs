// Build the serif faces used by eyebrows and headlines from Noto Serif CJK SC (../fonts, SIL OFL):
// cw-serif.woff holds exactly the characters the UI source uses (~140 KB, preloaded, first paint);
// cw-serif-ext.woff holds all GB2312 hanzi + kana for names typed by users (loaded on demand).
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const root = resolve(web, '..');
const python = join(root, '.venv', 'Scripts', 'python.exe');
const out = join(web, 'public', 'fonts', 'cw-serif.woff');
const outExt = join(web, 'public', 'fonts', 'cw-serif-ext.woff');

function walk(dir, files = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) walk(full, files);
    else if (/\.(tsx?|css|html)$/.test(name)) files.push(full);
  }
  return files;
}

const chars = new Set();
for (let c = 0x20; c < 0x7f; c++) chars.add(String.fromCodePoint(c));
for (const ch of '，。、：；！？「」『』（）·—…《》〈〉【】／＋－×÷々〇一二三四五六七八九十百千万') chars.add(ch);
for (const file of [...walk(join(web, 'src')), join(web, 'index.html')]) {
  for (const ch of readFileSync(file, 'utf8')) if (ch.codePointAt(0) > 0x7f) chars.add(ch);
}
const text = [...chars].join('');

const listFile = join(web, 'node_modules', '.cw-serif-chars.txt');
mkdirSync(dirname(listFile), { recursive: true });
mkdirSync(dirname(out), { recursive: true });
const previous = existsSync(listFile) ? readFileSync(listFile, 'utf8') : '';
const uiFresh = previous === text && existsSync(out);
if (uiFresh && existsSync(outExt)) {
  console.log(`serif subsets up to date (${chars.size} UI characters)`);
  process.exit(0);
}
if (!existsSync(python)) {
  if (existsSync(out) && existsSync(outExt)) {
    console.warn('python venv not found; keeping the existing serif subsets');
    process.exit(0);
  }
  console.error('need comic-workbench/.venv (fontTools) to build the serif subsets');
  process.exit(1);
}
const script = join(web, 'scripts', 'subset_serif.py');
const run = (args) => spawnSync(python, ['-X', 'utf8', script, ...args], { stdio: 'inherit' }).status ?? 1;
if (!uiFresh) {
  writeFileSync(listFile, text, 'utf8');
  if (run([listFile, out, 'CW Serif'])) process.exit(1);
}
if (!existsSync(outExt) && run(['--common', outExt, 'CW Serif Ext'])) process.exit(1);
