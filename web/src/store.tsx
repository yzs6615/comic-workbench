// App state and actions. Every action goes through server/app.py; nothing is simulated here.
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { api, ApiError, readSettled, waitJob } from './lib/api';
import { describeUnsaved, discardAll, focusUnsaved, hasUnsaved, registerPending, settle } from './lib/pending';
import { closeAsked, inShell, previewChrome, shell, shellReady, windowState } from './lib/shell';
import { currentTheme, paintLarge, paintTheme } from './lib/theme';
import type { Bootstrap, ImportPlan, Job, Prefs, RecentCard, ScanState, Session, SettingsSection, ShelfBook, Theme, TranslateState } from './lib/types';
import { laterRun } from './lib/types';
import type { ToastItem } from './components/Chrome';

/** Why leaving the chapter stopped to ask, and what the user chose. */
export type LeaveReason = 'refused' | 'slow';
/** The question on leaving: why it stopped, and what is unsaved, in the holders' own words. */
export type LeaveQuestion = { reason: LeaveReason; details: string[] };
export type LeaveChoice = 'stay' | 'retry' | 'discard';

export interface StatusLine {
  text: string;
  kind: 'info' | 'warn';
  stamp: number;
  action?: { label: string; run: () => void };
}

export type View = 'home' | 'project' | 'reader';
export type HomeTab = 'recent' | 'shelf';

export interface BusyState {
  title: string;
  message: string;
  done: number;
  total: number;
}

export interface PendingImport {
  paths: string[];
  plan: ImportPlan;
  after?: number;
}

function useWorkbenchState() {
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [bootError, setBootError] = useState<string | null>(null);
  const [prefs, setPrefs] = useState<Prefs>({
    theme: currentTheme(), reviewMode: 'anomalies', autoContinue: false, autoFind: true, largeText: false, tint: true,
    foldRoles: false, foldLettering: false, railOpen: true, inspectorOpen: true,
  });
  const [session, setSessionState] = useState<Session | null>(null);
  // The chapter shown, and how many times one was opened or closed here. A summary asked for before
  // the last of these (an answer held up on its way) never puts back the chapter shown before it.
  const sessionNow = useRef<Session | null>(null);
  const sessionTurns = useRef(0);
  /** A chapter opened or closed here: the one shown from now on. */
  const showSession = useCallback((next: Session | null) => {
    sessionNow.current = next;
    sessionTurns.current += 1;
    setSessionState(next);
  }, []);
  /** What is known now of the chapter shown (its pages, its steps): a summary of another opening —
   *  one shown before, or one opened in another window since — changes nothing here. */
  const setSession = useCallback((next: Session) => {
    if (!sessionNow.current || next.openId !== sessionNow.current.openId) return;
    sessionNow.current = next;
    setSessionState(next);
  }, []);
  const [view, setView] = useState<View>('home');
  const viewNow = useRef(view);
  viewNow.current = view;
  const [homeTab, setHomeTab] = useState<HomeTab>('recent');
  const [recent, setRecent] = useState<RecentCard[] | null>(null);
  const [shelf, setShelf] = useState<ShelfBook[] | null>(null);
  const [shelfError, setShelfError] = useState<string | null>(null);
  const [busy, setBusy] = useState<BusyState | null>(null);
  const [pending, setPending] = useState<PendingImport | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [paletteOpen, setPaletteOpen] = useState(false);
  /** 设置 is open, at this section (null: closed). */
  const [settings, setSettings] = useState<SettingsSection | null>(null);
  const [dragging, setDragging] = useState(false);
  const [maximized, setMaximized] = useState(false);
  const [hasShell, setHasShell] = useState(false);
  // Pages just added to the open chapter: the editor shows the first of them.
  const [lastAdded, setLastAdded] = useState<{ ids: number[]; stamp: number } | null>(null);
  // The status line (the desktop window's statusBar().showMessage) and the dialogue scan's progress.
  const [status, setStatus] = useState<StatusLine | null>(null);
  const [scan, setScanState] = useState<ScanState>({ running: false, message: '' });
  // A view of the scan heard late (a start or stop answered after it ended, an old summary) never
  // shows an ended scan running again.
  const scanNow = useRef(scan);
  const setScan = useCallback((next: ScanState | ((prev: ScanState) => ScanState)) => {
    setScanState((prev) => {
      const value = typeof next === 'function' ? next(prev) : laterRun(prev, next);
      scanNow.current = value;
      return value;
    });
  }, []);
  const [translate, setTranslateState] = useState<TranslateState>({ running: false });
  // How each recent run ended, as heard (its last progress event): a run whose 开始 was answered
  // only after a later one began can still be told how it ended (the WorkBuddy replies it took).
  const runEnds = useRef(new Map<number, TranslateState>());
  const translateNow = useRef(translate);
  const setTranslate = useCallback((next: TranslateState | ((prev: TranslateState) => TranslateState)) => {
    setTranslateState((prev) => {
      // Heard as it stands (an event, a summary, an answer): never an earlier or ended run revived.
      const value = typeof next === 'function' ? next(prev) : laterRun(prev, next);
      translateNow.current = value;
      if (!value.running && value.token !== undefined) {
        runEnds.current.set(value.token, value);
        if (runEnds.current.size > 24) runEnds.current.delete(runEnds.current.keys().next().value!);
      }
      return value;
    });
  }, []);
  const runEnd = useCallback((token: number) => runEnds.current.get(token), []);
  /** A summary (an answer, a chapter read) taken while a run was going that is already known to have
   *  ended, or before a later run began: all of it is older than what is shown (the step the chapter
   *  is at, its lines), not only its run. */
  const behind = useCallback((state: { scan?: ScanState | null; translate?: TranslateState | null }) =>
    Boolean((state.scan && laterRun(scanNow.current, state.scan) !== state.scan)
      || (state.translate && laterRun(translateNow.current, state.translate) !== state.translate)), []);
  // 整章校对 open over the editor: the index shows 檢査 as the current place.
  const [reviewing, setReviewing] = useState(false);
  // The reader (ReaderDialog): which book, and the chapter asked for (null = where it was left).
  const [reading, setReading] = useState<{ bookId: number; chapterId: number | null; stamp: number } | null>(null);
  // What the editor should do once a chapter opens: the practice chapter starts on its first line.
  const [intent, setIntent] = useState<'practice' | null>(null);
  const statusTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const themeInstant = useRef(false);
  const intoCurrent = view === 'project' && session !== null;
  const toastId = useRef(0);

  // -- feedback

  const dismissToast = useCallback((id: number) => setToasts((all) => all.filter((t) => t.id !== id)), []);
  const toast = useCallback(
    (text: string, kind: ToastItem['kind'] = 'info') => {
      const id = ++toastId.current;
      setToasts((all) => [...all.slice(-2), { id, text, kind }]);
      setTimeout(() => dismissToast(id), kind === 'error' ? 7000 : 4500);
    },
    [dismissToast],
  );
  /** The status bar's message; ``action`` is the offer beside it (statusBar().offer: 打开文件夹). */
  const say = useCallback((text: string, kind: 'info' | 'warn' = 'info', ms = 8000, action?: StatusLine['action']) => {
    clearTimeout(statusTimer.current);
    if (!text) {
      setStatus(null);
      return;
    }
    const stamp = Date.now();
    setStatus({ text, kind, stamp, action });
    if (ms > 0) statusTimer.current = setTimeout(() => setStatus((s) => (s?.stamp === stamp ? null : s)), ms);
  }, []);
  const fail = useCallback((error: unknown) => {
    toast(error instanceof ApiError || error instanceof Error ? error.message : String(error), 'error');
  }, [toast]);

  // -- leaving the open chapter

  /** Before the chapter is left (home, another chapter, the reader, closing the window): every typed
   *  change is saved and every save on its way has landed. If one was refused (or the service does not
   *  answer), the user chooses: 继续修改, 重试保存, or 放弃修改并离开 — nothing is given up unasked.
   *  A second request to leave while the first is still deciding (a double click, a repeated key)
   *  joins the first instead of counting as an answer. */
  const [leaveAsk, setLeaveAsk] = useState<LeaveQuestion | null>(null);
  const leaveAnswer = useRef<((choice: LeaveChoice) => void) | null>(null);
  const leaving = useRef<Promise<boolean> | null>(null);
  /** Leaving under way (the saves being waited for, the chapter being closed or another one opened):
   *  the editor takes no new change meanwhile, so nothing is typed that the leaving would not wait
   *  for (or that would be written into a chapter already closed). Counted: leavings can nest. */
  const [leavingNow, setLeavingNow] = useState(false);
  const holds = useRef(0);
  const hold = useCallback(() => {
    holds.current += 1;
    setLeavingNow(true);
    // Nothing new is opened from here on (a command could open a sheet with a draft of its own).
    setPaletteOpen(false);
    // The editor's field being typed in lets go (and saves at once), so no key reaches it meanwhile.
    // A sheet keeps its cursor: it is above the hold, with its own draft (and the question about it).
    const active = document.activeElement;
    if (active instanceof HTMLElement && active !== document.body
        && !active.closest('.scrim, [role="dialog"], [role="alertdialog"]')) active.blur();
    let released = false;
    return () => {
      if (released) return;
      released = true;
      holds.current -= 1;
      // At once (not on the next render): 继续修改 puts the cursor back in a field the hold had
      // made inert and read-only.
      if (!holds.current) flushSync(() => setLeavingNow(false));
    };
  }, []);
  /** ``work`` (a way of leaving) runs with the editor held still from its first step to its last. */
  const held = useCallback(<A extends unknown[]>(work: (...args: A) => Promise<void>) => async (...args: A) => {
    const release = hold();
    try {
      await work(...args);
    } finally {
      release();
    }
  }, [hold]);
  const answerLeave = useCallback((choice: LeaveChoice) => {
    const answer = leaveAnswer.current;
    leaveAnswer.current = null;
    setLeaveAsk(null);
    answer?.(choice);
  }, []);
  const settleEdits = useCallback((): Promise<boolean> => {
    if (leaving.current) return leaving.current;
    const run = (async () => {
      let settled = await settle();
      // A change that came in while the others were saved (a sheet above the hold) is waited for too.
      for (let round = 0; settled === 'ok' && hasUnsaved() && round < 2; round += 1) settled = await settle();
      while (settled !== 'ok') {
        const reason = settled;
        const choice = await new Promise<LeaveChoice>((resolve) => {
          leaveAnswer.current = resolve;
          setLeaveAsk({ reason, details: describeUnsaved() });
        });
        if (choice === 'stay') {
          // Back to where the unsaved change is (its line, its sheet), the cursor in it, once the
          // editor takes changes again.
          setTimeout(() => {
            if (!focusUnsaved()) window.dispatchEvent(new CustomEvent('cw:editor', { detail: 'focusTranslation' }));
          }, 0);
          return false;
        }
        if (choice === 'discard') {
          discardAll();
          return true;
        }
        settled = await settle({ retry: true });
      }
      return true;
    })().finally(() => {
      leaving.current = null;
    });
    leaving.current = run;
    return run;
  }, []);

  // -- start-up

  // Counts the reads of the home page: one overtaken by a later read (asked after it, answered
  // before it) never puts back the older shelf — a read mark made in between, say.
  const homeAsked = useRef(0);
  const refreshHome = useCallback(async () => {
    const asked = ++homeAsked.current;
    try {
      const [r, s] = await Promise.all([
        api<{ items: RecentCard[] }>('GET', '/api/recent?limit=20'),
        api<{ books: ShelfBook[]; error: string | null }>('GET', '/api/shelf'),
      ]);
      if (asked !== homeAsked.current) return;
      setRecent(r.items);
      setShelf(s.books);
      setShelfError(s.error);
    } catch (error) {
      if (asked !== homeAsked.current) return;
      fail(error);
      setRecent((v) => v ?? []);
      setShelf((v) => v ?? []);
    }
  }, [fail]);

  useEffect(() => {
    const turns = sessionTurns.current;
    // Anything the user does before the start-up answer comes (a click, a key: the shelf chosen, a
    // book being named, another chapter opened) is newer than it: the answer then neither switches
    // to the chapter open at load nor puts its failure in place of the page.
    let touched = false;
    const touch = () => {
      touched = true;
    };
    window.addEventListener('pointerdown', touch, true);
    window.addEventListener('keydown', touch, true);
    const untouch = () => {
      window.removeEventListener('pointerdown', touch, true);
      window.removeEventListener('keydown', touch, true);
    };
    const untouched = () => !touched && turns === sessionTurns.current && viewNow.current === 'home';
    api<Bootstrap>('GET', '/api/bootstrap')
      .then((data) => {
        untouch();
        setBoot(data);
        // Settings changed here before this answer came are newer: they stay.
        const now = { ...data.prefs, ...prefsLocal.current };
        setPrefs(now);
        paintTheme(now.theme);
        paintLarge(now.largeText);
        // The chapter open when the page loaded is shown only if the user has done nothing yet:
        // whatever they turned to meanwhile is never taken away for it.
        if (data.session && untouched()) {
          showSession(data.session);
          setView('project');
        }
      })
      .catch((error) => {
        untouch();
        // Nothing done on the page yet: the failure is the page. Otherwise what is open (a chapter,
        // a sheet being filled in) stays, and the failure is said.
        if (untouched()) setBootError(error.message);
        else say(`没有读到工作台的启动信息（${error.message}）。正在做的事不受影响；刷新页面可以重试。`, 'warn', 10000);
      });
    void refreshHome();
    void shellReady.then(async (ready) => {
      setHasShell(ready);
      if (ready) setMaximized((await shell.info()).maximized);
    });
    const offState = windowState.on((state) => setMaximized(state === 'maximized'));
    return () => {
      untouch();
      offState();
    };
  }, [refreshHome, say]);

  // -- preferences

  const prefsRequest = useRef(0);
  // Written one at a time, in the order chosen: a change held up on its way never lands after a
  // later one (the last choice is the one kept, here and after a reload).
  const prefsWriting = useRef<Promise<unknown>>(Promise.resolve());
  /** Changes waiting behind another one, not sent yet: the page going away sends them (beacon). */
  const prefsUnsent = useRef<(Partial<Prefs> & { stamp: number })[]>([]);
  /** When each change was made (its milliseconds, never twice the same): the service keeps a
   *  setting's latest change, even if an earlier one — sent from this page before a reload, held up
   *  on its way — reaches it last. */
  const prefsStamp = useRef(0);
  /** Every change made on this page: the start-up answer, if later, does not undo them. */
  const prefsLocal = useRef<Partial<Prefs>>({});
  const savePrefs = useCallback(
    async (patch: Partial<Prefs>) => {
      setPrefs((p) => ({ ...p, ...patch }));
      prefsLocal.current = { ...prefsLocal.current, ...patch };
      const request = ++prefsRequest.current;
      prefsStamp.current = Math.max(Date.now(), prefsStamp.current + 1);
      const entry = { ...patch, stamp: prefsStamp.current };
      prefsUnsent.current.push(entry);
      try {
        const write = () => {
          prefsUnsent.current = prefsUnsent.current.filter((e) => e !== entry);
          return api<Prefs>('PUT', '/api/prefs', entry);
        };
        const run = prefsWriting.current.then(write, write);
        prefsWriting.current = run.catch(() => undefined);
        const saved = await run;
        // A quicker second toggle wins: an older reply never flips the switch back. Only what was
        // changed here is taken from the answer: a setting another window changed meanwhile (large
        // text, say) is not shown as on while this page is still painted without it.
        if (request === prefsRequest.current) {
          const mine = Object.fromEntries(Object.keys(patch).map((key) => [key, saved[key as keyof Prefs]])) as Partial<Prefs>;
          setPrefs((p) => ({ ...p, ...mine }));
          prefsLocal.current = { ...prefsLocal.current, ...mine };
          // The service may keep another value (a later change made elsewhere wins over this one, made
          // earlier but heard last): the page is painted as the switch now shows, never only the switch.
          if (mine.theme !== undefined) paintTheme(mine.theme);
          if (mine.largeText !== undefined) paintLarge(mine.largeText);
        }
      } catch (error) {
        fail(error);
      }
    },
    [fail],
  );
  // Reloaded or closed with a change still waiting behind another: it leaves in a request that
  // outlives the page, so the last choice is the one kept.
  useEffect(() => registerPending({
    flush: () => Promise.resolve(true),
    dirty: () => false,
    beacon: () => {
      if (!prefsUnsent.current.length) return;
      // Each setting as last chosen; stamped with the latest change, as all of them were made after
      // anything already sent.
      const last = Object.assign({}, ...prefsUnsent.current) as Partial<Prefs> & { stamp: number };
      prefsUnsent.current = [];
      void api('PUT', '/api/prefs', last, { keepalive: true }).catch(() => undefined);
    },
  }), []);

  const setTheme = useCallback(
    (theme: Theme, viaKeyboard = false) => {
      themeInstant.current = viaKeyboard;
      paintTheme(theme); // same frame as the keypress / click
      void shell.setTheme(theme);
      void savePrefs({ theme });
    },
    [savePrefs],
  );
  const toggleTheme = useCallback(
    (viaKeyboard = false) => setTheme(currentTheme() === 'light' ? 'dark' : 'light', viaKeyboard),
    [setTheme],
  );
  const toggleLarge = useCallback(() => {
    const next = !prefs.largeText;
    paintLarge(next);
    void savePrefs({ largeText: next });
    toast(next ? '已放大提示与正文文字，导出字号不变。' : '已恢复默认文字大小。');
  }, [prefs.largeText, savePrefs, toast]);

  // -- opening projects

  const enter = useCallback(
    (summary: Session) => {
      showSession(summary);
      setView('project');
      if (summary.added?.length) setLastAdded({ ids: summary.added, stamp: Date.now() });
      if (summary.scan) setScan(summary.scan);
      if (summary.notice) toast(summary.notice);
      void refreshHome();
    },
    [refreshHome, showSession, toast],
  );

  const guard = useCallback(
    async (title: string, work: () => Promise<void>) => {
      if (busy) return;
      setBusy({ title, message: title, done: 0, total: 0 });
      try {
        await work();
      } catch (error) {
        fail(error);
      } finally {
        setBusy(null);
      }
    },
    [busy, fail],
  );

  const openProject = useCallback(
    held(async (path: string) => {
      if (!(await settleEdits())) return;
      await guard('正在打开工程…', async () => enter(await api<Session>('POST', '/api/projects/open', { path })));
    }),
    [enter, guard, held, settleEdits],
  );

  const chooseProject = useCallback(async () => {
    const path = await shell.pickProject();
    if (path) await openProject(path);
  }, [openProject]);

  const newProject = useCallback(held(async () => {
    if (!(await settleEdits())) return;
    const path = await shell.pickNewProject(boot?.folders.projects ?? '');
    if (path === null) return;
    await guard('正在新建工程…', async () =>
      enter(await api<Session>('POST', '/api/projects/new', path ? { path } : { name: '未命名漫画' })),
    );
  }), [boot, enter, guard, held, settleEdits]);

  const practice = useCallback(
    held(async () => {
      if (!(await settleEdits())) return;
      await guard('正在准备示例…', async () => {
        const summary = await api<Session>('POST', '/api/projects/practice');
        setIntent('practice');
        enter(summary);
      });
    }),
    [enter, guard, held, settleEdits],
  );

  const followJob = useCallback(
    async (start: Promise<Job>) => {
      const job = await start;
      const summary = await waitJob(job, (j) =>
        setBusy({ title: j.title, message: j.message || j.title, done: j.done, total: j.total }),
      );
      enter(summary);
    },
    [enter],
  );

  // -- importing

  // Pages "into the open chapter" name that chapter: if another one was opened meanwhile, the server
  // refuses instead of adding them there.
  const openId = intoCurrent ? session?.openId ?? null : null;
  const runImport = useCallback(
    async (paths: string[], choice?: number, chapterChoices?: Record<number, number>, after?: number,
      kind: ImportPlan['kind'] | undefined = pending?.plan.kind) => {
      // An import that opens another chapter (a project, a series, a choice, pages from outside the
      // editor) is a way of leaving: what is typed is settled first, as for any other way out.
      const stays = intoCurrent && kind === 'pages';
      const release = stays ? () => undefined : hold();
      try {
        if (!stays && !(await settleEdits())) {
          setPending(null);
          return;
        }
        setPending(null);
        return await guard('正在导入…', () =>
          followJob(api<Job>('POST', '/api/import/run', { paths, choice, chapterChoices, intoCurrent, after }, { open: openId })),
        );
      } finally {
        release();
      }
    },
    [followJob, guard, hold, intoCurrent, openId, pending, settleEdits],
  );

  const importPaths = useCallback(
    async (paths: string[], after?: number) => {
      if (!paths.length || busy) return;
      try {
        const plan = await api<ImportPlan>('POST', '/api/import/plan', { paths, intoCurrent });
        if (plan.kind === 'empty') {
          toast(`${plan.title}。${plan.detail}`, 'error');
        } else if (plan.kind === 'project' || (plan.kind === 'pages' && !plan.needsChoice)) {
          await runImport(paths, undefined, undefined, after, plan.kind);
        } else {
          setPending({ paths, plan, after });
        }
      } catch (error) {
        fail(error);
      }
    },
    [busy, fail, intoCurrent, runImport, toast],
  );

  const importImages = useCallback(async () => importPaths(await shell.pickImages()), [importPaths]);
  /** The page list's 「在此页后插入图片…」. */
  const insertAfter = useCallback(
    async (pageId: number) => importPaths(await shell.pickImages(), pageId),
    [importPaths],
  );
  const importFolder = useCallback(async () => {
    const folder = await shell.pickFolder();
    if (folder) await importPaths([folder]);
  }, [importPaths]);

  const pasteFiles = useCallback(
    async (files: File[]) => {
      const images = files.filter((f) => f.type.startsWith('image/'));
      if (!images.length) {
        toast('剪贴板里没有图片。先截图或复制图片文件，再按 Ctrl+V。', 'error');
        return;
      }
      const stamp = new Date();
      const pad = (n: number) => String(n).padStart(2, '0');
      const items = await Promise.all(
        images.map(async (file, i) => {
          const buffer = new Uint8Array(await file.arrayBuffer());
          let binary = '';
          for (let o = 0; o < buffer.length; o += 0x8000) binary += String.fromCharCode(...buffer.subarray(o, o + 0x8000));
          const generic = !file.name || file.name === 'image.png';
          const name = generic
            ? `粘贴 ${pad(stamp.getMonth() + 1)}-${pad(stamp.getDate())} ${pad(stamp.getHours())}${pad(stamp.getMinutes())}${pad(stamp.getSeconds())}${images.length > 1 ? `-${i + 1}` : ''}.png`
            : file.name;
          return { name, data: btoa(binary) };
        }),
      );
      // Pasted from outside the editor, the images make a new chapter: a way of leaving, settled first.
      const release = intoCurrent ? () => undefined : hold();
      try {
        if (!intoCurrent && !(await settleEdits())) return;
        await guard('正在导入粘贴的图片…', () =>
          followJob(api<Job>('POST', '/api/import/pasted', { items, intoCurrent }, { open: openId })));
      } finally {
        release();
      }
    },
    [followJob, guard, hold, intoCurrent, openId, settleEdits, toast],
  );

  const goHome = useCallback(held(async () => {
    if (!(await settleEdits())) return;
    setView('home');
    void refreshHome();
  }), [held, refreshHome, settleEdits]);

  /** ShelfDialog → ReaderDialog: read a book from where it was left, or the chapter chosen. */
  const openReader = useCallback(held(async (bookId: number, chapterId: number | null = null) => {
    if (!(await settleEdits())) return;
    setReading({ bookId, chapterId, stamp: Date.now() });
    setView('reader');
  }), [held, settleEdits]);

  /** 返回书架 (or 首页 / 最近打开 with ``tab``): home again, with the progress and read marks just
   *  made. A change being typed in the reader is settled first, as for any other way out; the tab
   *  is chosen only once that is done, so the reader never ends on another tab than the one asked. */
  const closeReader = useCallback(held(async (tab: HomeTab = 'shelf') => {
    if (!(await settleEdits())) return;
    // The reader lets go of its chapter itself as it closes, naming its own opening: a second,
    // anonymous close sent from here could arrive late and close the chapter opened after it.
    setReading(null);
    setHomeTab(tab);
    setView('home');
    void refreshHome();
  }), [held, refreshHome, settleEdits]);

  /** The open chapter's summary again, after it was changed from somewhere else (the reader). */
  const refreshSession = useCallback(async () => {
    const turns = sessionTurns.current;
    try {
      // Read again if a change made here (a page deleted, say) crossed it on the way.
      const state = await readSettled<{ session: Session | null }>('/api/session');
      // Another chapter opened (or this one closed) here since it was asked: its answer is old.
      if (!state || turns !== sessionTurns.current) return;
      if (state.session) setSession(state.session);
      else showSession(null);
    } catch {
      /* the next action reports it */
    }
  }, [setSession, showSession]);

  /** 返回「…」 from the shelf or the reader: back to the open chapter, settling the reader first. */
  const returnToProject = useCallback(held(async () => {
    if (!(await settleEdits())) return;
    setView('project');
  }), [held, settleEdits]);

  /** 关闭当前工程: held still from the first save waited for until home is shown, so nothing is
   *  typed while the chapter is being closed (it could no longer be saved there). */
  const closeProject = useCallback(held(async () => {
    if (!(await settleEdits())) return;
    try {
      // Names the opening it closes: a late close never closes a chapter opened after it.
      await api('POST', '/api/session/close', undefined, { open: session?.openId });
    } catch (error) {
      fail(error);
      await goHome();
      return;
    }
    // Closed: home at once. Everything was settled before the close and nothing could be typed or
    // opened since (held), so there is nothing left to ask about — and nowhere left to save it.
    showSession(null);
    setView('home');
    void refreshHome();
  }), [fail, goHome, held, refreshHome, session?.openId, settleEdits, showSession]);

  /** The window's × and the system's close (Alt+F4): the last change is saved before it goes. */
  const closeWindow = useCallback(held(async () => {
    if (await settleEdits()) await shell.close();
  }), [held, settleEdits]);
  useEffect(() => closeAsked.on(() => void closeWindow()), [closeWindow]);

  const reveal = useCallback(
    async (path: string) => {
      try {
        await api('POST', '/api/reveal', { path });
      } catch (error) {
        fail(error);
      }
    },
    [fail],
  );


  return {
    boot, bootError, prefs, session, view, homeTab, recent, shelf, shelfError, busy, pending, toasts,
    paletteOpen, settings, setSettings, dragging, maximized, themeInstant, lastAdded, status, scan, translate, intent, reviewing,
    showWindowControls: hasShell || previewChrome,
    inShell: hasShell || inShell(),
    setHomeTab, setPaletteOpen, setDragging, setPending, dismissToast, toast, fail,
    savePrefs, setTheme, toggleTheme, toggleLarge, refreshHome,
    openProject, chooseProject, newProject, practice, importImages, importFolder, importPaths, runImport,
    insertAfter, pasteFiles, goHome, closeProject, returnToProject, closeWindow, leaveAsk, answerLeave, leaving: leavingNow, reveal, setView, setSession, say, setScan, setTranslate, runEnd, behind, setIntent,
    setBusy, setReviewing, reading, openReader, closeReader, refreshSession,
  };
}

export type Workbench = ReturnType<typeof useWorkbenchState>;

const Context = createContext<Workbench | null>(null);

export function WorkbenchProvider({ children }: { children: ReactNode }) {
  const state = useWorkbenchState();
  return <Context.Provider value={state}>{children}</Context.Provider>;
}

export function useWorkbench(): Workbench {
  const value = useContext(Context);
  if (!value) throw new Error('useWorkbench outside provider');
  return value;
}
