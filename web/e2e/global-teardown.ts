import { readFileSync } from 'node:fs';
import { STATE } from './global-setup';

export default async function globalTeardown() {
  try {
    const { pid } = JSON.parse(readFileSync(STATE, 'utf8')) as { pid: number };
    process.kill(pid);
  } catch {
    /* already gone */
  }
}
