// Bridge to the desktop shell (server/shell.py → window.pywebview.api). In a plain browser
// (dev or --serve) every call degrades gracefully: window buttons hide, dialogs fall back to
// typing a path.
import type { Theme } from './types';

interface PyApi {
  info(): Promise<{ platform: string; maximized: boolean; nativeFrame: boolean }>;
  minimize(): Promise<void>;
  toggle_maximize(): Promise<boolean>;
  close(): Promise<void>;
  close_heard?(): Promise<void>;
  start_drag(): Promise<boolean>;
  start_resize(edge: string): Promise<boolean>;
  set_theme(theme: Theme): Promise<void>;
  pick_images(): Promise<string[]>;
  pick_folder(): Promise<string | null>;
  pick_project(): Promise<string | null>;
  pick_projects(): Promise<string[]>;
  pick_new_project(folder: string): Promise<string | null>;
  read_clipboard(): Promise<string>;
  pick_save(folder: string, name: string, kind: string): Promise<string | null>;
}

declare global {
  interface Window {
    pywebview?: { api: PyApi };
    __cwShell?: { windowState(state: string): void; dropped(paths: string[]): void; closeRequested(): void };
  }
}

type Listener<T> = (value: T) => void;

class Emitter<T> {
  private listeners = new Set<Listener<T>>();
  on(listener: Listener<T>) {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  }
  emit(value: T) {
    this.listeners.forEach((listener) => listener(value));
  }
}

export const windowState = new Emitter<'maximized' | 'normal'>();
export const droppedPaths = new Emitter<string[]>();
/** The system asked to close the window (Alt+F4, the taskbar): save first, then shell.close(). */
export const closeAsked = new Emitter<void>();

window.__cwShell = {
  windowState: (state) => windowState.emit(state === 'maximized' ? 'maximized' : 'normal'),
  dropped: (paths) => droppedPaths.emit(paths),
  // Answered at once (the shell then never closes the window on its own: pressing × again only asks
  // again), then settled: saved and closed, or kept open if the user chooses to stay.
  closeRequested: () => {
    void Promise.resolve(py?.close_heard?.()).catch(() => undefined);
    closeAsked.emit(undefined);
  },
};

let py: PyApi | null = window.pywebview?.api ?? null;

const declaredShell = document.documentElement.dataset.shell === 'pywebview';

/** Resolves true once the native window API is ready, false in a plain browser. */
export const shellReady: Promise<boolean> = new Promise((resolve) => {
  if (py) return resolve(true);
  const onReady = () => {
    py = window.pywebview?.api ?? null;
    resolve(Boolean(py));
  };
  window.addEventListener('pywebviewready', onReady, { once: true });
  // Pages loaded from the Vite dev server do not carry data-shell, so wait briefly either way.
  setTimeout(() => resolve(Boolean(py)), declaredShell ? 4000 : 1200);
});

export function inShell() {
  return py !== null;
}

/** Design previews can force the window buttons on with ?chrome=1. */
export const previewChrome = new URLSearchParams(location.search).get('chrome') === '1';

async function call<T>(fn: (api: PyApi) => Promise<T>, fallback: T): Promise<T> {
  if (!py) return fallback;
  try {
    return await fn(py);
  } catch (error) {
    console.error('shell call failed', error);
    return fallback;
  }
}

export const shell = {
  minimize: () => call((a) => a.minimize(), undefined),
  toggleMaximize: () => call((a) => a.toggle_maximize(), false),
  close: () => call((a) => a.close(), undefined),
  startDrag: () => call((a) => a.start_drag(), false),
  startResize: (edge: string) => call((a) => a.start_resize(edge), false),
  setTheme: (theme: Theme) => call((a) => a.set_theme(theme), undefined),
  info: () => call((a) => a.info(), { platform: 'browser', maximized: false, nativeFrame: false }),

  async pickImages(): Promise<string[]> {
    if (py) return call((a) => a.pick_images(), []);
    const typed = window.prompt('浏览器预览无法打开系统对话框。请输入图片的完整路径（多个用 ; 分隔）：');
    return typed ? typed.split(';').map((s) => s.trim()).filter(Boolean) : [];
  },
  async pickFolder(ask = '请输入要导入的文件夹完整路径：'): Promise<string | null> {
    if (py) return call((a) => a.pick_folder(), null);
    return window.prompt(ask)?.trim() || null;
  },
  /** Several chapter projects (书架 · 加入章节…). */
  async pickProjects(): Promise<string[]> {
    if (py) return call((a) => a.pick_projects(), []);
    const typed = window.prompt('请输入章节工程（.comicproj）的完整路径，多个用 ; 分隔：');
    return typed ? typed.split(';').map((s) => s.trim()).filter(Boolean) : [];
  },
  async pickProject(): Promise<string | null> {
    if (py) return call((a) => a.pick_project(), null);
    return window.prompt('请输入 .comicproj 工程的完整路径：')?.trim() || null;
  },
  /** The clipboard's text. In the window it is read natively: WebView2 would stop and ask for
   *  permission. null = could not be read (the user can still press Ctrl+V in the field). */
  async readClipboard(): Promise<string | null> {
    if (py) return call((a) => a.read_clipboard(), null);
    try {
      return await navigator.clipboard.readText();
    } catch {
      return null;
    }
  },
  /** A save dialog for one exported file (the system dialog asks before replacing a file).
   *  The browser preview asks for the full path instead; null = cancelled. */
  async pickSave(folder: string, name: string, kind: 'page' | 'effects' | 'book'): Promise<string | null> {
    if (py) return call((a) => a.pick_save(folder, name, kind), null);
    const sep = folder.includes('\\') ? '\\' : '/';
    return window.prompt('请输入导出文件的完整路径：', folder ? `${folder}${sep}${name}` : name)?.trim() || null;
  },
  /** Whether a system dialog (which confirms replacing a file itself) is available. */
  hasDialogs: () => Boolean(py),
  /** null = cancelled; '' = no dialog available (create in the projects folder instead). */
  async pickNewProject(folder: string): Promise<string | null> {
    if (py) return call((a) => a.pick_new_project(folder), null);
    return '';
  },
};
