// Editor state and actions. Each action is the web twin of a Workbench method in app.py; every
// change goes through server/editor.py, and every reply carries the page as the server now has it.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ApiError, openEvents, readSettled, scopedApi, waitJob } from '../lib/api';
import { flushAll, registerPending } from '../lib/pending';
import { shell } from '../lib/shell';
import type {
  BubbleData, EditResponse, EditorState, EffectItem, EffectsView, ExportKind, InkLayer, Job, Lines, PageDetail, Point,
  ReviewData, RoleConfirmed, StatusKey, TranslateScope, UndoState,
  PageOcrFound, ReviewMode,
} from '../lib/types';
import { afterStop, STATUS_HINTS, STATUS_LABELS, type TranslateState } from '../lib/types';
import { useWorkbench } from '../store';
import { Drafts, type DraftIo } from './drafts';
import { neighbourLine, nextPlace } from './geometry';

export type Mode = 'normal' | 'cut' | 'delete';
export type ShapeTarget = 'cut' | 'add' | 'points' | 'erase_points' | 'layout_points';
export type DrawTarget =
  | { kind: 'new' }
  | { kind: 'shape'; id: number; target: ShapeTarget }
  | { kind: 'split'; id: number; parts: Point[][] }
  | { kind: 'merge'; id: number; other: number | null; ok: boolean }
  /** 圈选并添加拟声词 / 重新圈定位置: the circled box becomes the effect's text box. */
  | { kind: 'effect'; effect: EffectItem | null };

/** SoundEffectDialog over the page: the effect being edited, previewed with the page's others. */
export interface EffectEdit {
  pageId: number;
  version: number;
  original: EffectItem | null;
  draft: EffectItem;
  others: EffectItem[];
  fonts: EffectsView['fonts'];
  stamp: number;
}

export interface CanvasHandle {
  zoomBy(factor: number): void;
  zoomTo(scale: number): void;
  fit(): void;
  reveal(id: number): void;
  focus(): void;
  isBusy(): boolean;
  /** The last pointer position over the page, in page pixels (where Ctrl+V pastes). */
  pointer(): Point | null;
}

export interface MenuRequest {
  x: number;
  y: number;
  kind: 'region' | 'page' | 'rail';
  id: number | null;
  at?: Point | null;
}

const EMPTY_LINES: Lines = { lines: [], doubts: [], review: [], emptySources: [] };
const EMPTY_UNDO: UndoState = { canUndo: false, canRedo: false, undoLabel: '', redoLabel: '' };

const MODE_MESSAGES: Record<Mode, string> = {
  cut: '切割模式：圈住气泡溢出的部分，松开就切掉，可以一直切。Esc 或 V 退出，Ctrl+Z 撤回。',
  delete: '删除模式：点哪处对白就删哪处。Esc 或 V 退出，Ctrl+Z 撤回。',
  normal: '已回到选择模式。',
};

const DRAW_MESSAGES: Record<ShapeTarget, string> = {
  cut: '圈出要切掉的部分（可以圈到气泡外），松开即切掉。Esc 取消，Ctrl+Z 撤销。',
  add: '圈出要补进气泡的部分，松开即补上。Esc 取消，Ctrl+Z 撤销。',
  points: '沿新边界拖动，松开保存。Esc 取消。',
  erase_points: '沿新边界拖动，松开保存。Esc 取消。',
  layout_points: '沿新边界拖动，松开保存。Esc 取消。',
};

function useEditorState() {
  const wb = useWorkbench();
  const session = wb.session!;
  // This opening of the chapter. Every request the editor makes carries it, and the server refuses
  // one that arrives after another chapter was opened: an edit never lands in the wrong chapter,
  // even if it leaves after the editor is gone (a typing delay, a request still queued).
  const openId = useRef(session.openId).current;
  const api = useMemo(() => scopedApi(openId), [openId]);
  const [pageId, setPageId] = useState<number | null>(session.pages[0]?.id ?? null);
  const [detail, setDetail] = useState<PageDetail | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [lines, setLines] = useState<Lines>(EMPTY_LINES);
  const [undo, setUndo] = useState<UndoState>(EMPTY_UNDO);
  const [clipboard, setClipboard] = useState(false);
  const [mode, setModeState] = useState<Mode>('normal');
  const [draw, setDraw] = useState<DrawTarget | null>(null);
  const [peek, setPeek] = useState(false);
  const [original, setOriginal] = useState(false);
  const [zoom, setZoom] = useState({ scale: 1, fit: true });
  const [menu, setMenu] = useState<MenuRequest | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const [focusRequest, setFocusRequest] = useState<{ field: 'translation' | 'source'; stamp: number } | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const [renaming, setRenaming] = useState<number | null>(null);
  const [ocrResult, setOcrResult] = useState<{ pageId: number; id: number; text: string; current: string } | null>(null);
  const [refindAsk, setRefindAsk] = useState<{ pages: number[] | null; replaceable: number; scope: string } | null>(null);
  // id null: the whole page (Windows 文字识别 · 本页（逐条确认）).
  const [ocrLanguage, setOcrLanguage] = useState<{ pageId: number; id: number | null } | null>(null);
  // The translation sheet (TranslationDialog), and the 翻译记录 table.
  // pageId / selectedId: the page and line it was asked for, kept whatever is chosen meanwhile.
  const [translating, setTranslating] = useState<{
    scope: TranslateScope; quick: boolean; stamp: number; ids?: number[]; language?: string;
    pageId: number | null; selectedId: number | null;
    /** 重译这句: the line's source as saved from this page at the press, the one to be translated. */
    expectSource?: string;
  } | null>(null);
  const translatingNow = useRef(translating);
  translatingNow.current = translating;
  const [historyOpen, setHistoryOpen] = useState(false);
  // 整章校对: the scanned chapter, and the line to open on (else the first of 优先处理).
  const [review, setReview] = useState<{ data: ReviewData; start: number | null; stamp: number } | null>(null);
  // 导出整章: the format to show first, and whether to start at once (Ctrl+Shift+E · 存到导出文件夹).
  const [exporting, setExporting] = useState<{ extension: string | null; start: boolean; stamp: number } | null>(null);
  // 看图校对说话人与听话人 (review_roles), 角色与字体建议 (show_translation_advice), 章节资料 (edit_notes).
  const [roleRoom, setRoleRoom] = useState<{ pageId: number; stamp: number } | null>(null);
  const [advising, setAdvising] = useState<{ pageId: number; id: number; stamp: number } | null>(null);
  const [notesOpen, setNotesOpen] = useState(false);
  // 长短译文试排 (open_selected_variants), 字太小 · 检查整章 (review_text_sizes), 拟声词图层.
  const [variantFor, setVariantFor] = useState<{ pageId: number; id: number; from: 'editor' | 'sizes'; stamp: number } | null>(null);
  const [sizesOpen, setSizesOpen] = useState(false);
  const [effectEdit, setEffectEdit] = useState<EffectEdit | null>(null);
  // The edited effect, drawn in place of the page's layer while the dialog is open (and its text box).
  const [effectsPreview, setEffectsPreview] = useState<{
    pageId: number; layer: InkLayer | null; box: { x: number; y: number; width: number; height: number } | null;
  } | null>(null);
  // 页面处理: 裁边与超分 (prepare_image) and the page's recognised lines to confirm (OcrReviewDialog).
  const [preparing, setPreparing] = useState<{ pageId: number; stamp: number } | null>(null);
  const [pageOcr, setPageOcr] = useState<(PageOcrFound & { stamp: number }) | null>(null);
  // 定稿并指定语言… (confirm_translation): the line asked about.
  const [confirmAsFor, setConfirmAsFor] = useState<{ pageId: number; id: number; stamp: number } | null>(null);
  const ocrTag = useRef<string | null>(null);          // Workbench.ocr_language: the last language chosen

  const canvas = useRef<CanvasHandle | null>(null);
  const copiedText = useRef<string | null>(null);   // what Ctrl+C put on the system clipboard
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const pageRequest = useRef(0);
  /** Counts the lines the user chose (a click, a key): an edit's reply selects its line only if none
   *  was chosen while it was on its way (applyResponse). */
  const userChose = useRef(0);
  /** Counts, page by page, the pages taken in from this window's own changes: a read of a page
   *  begun before one of them landed never replaces it. */
  const pageWrites = useRef(new Map<number, number>());
  const live = useRef({ pageId, detail, selectedId, lines, session, mode, draw, review: wb.prefs.reviewMode });
  live.current = { pageId, detail, selectedId, lines, session, mode, draw, review: wb.prefs.reviewMode };

  const { say, fail, setSession, setScan, setTranslate, toast } = wb;
  const pageIds = session.pages.map((p) => p.id);
  const selected: BubbleData | null = detail?.bubbles.find((b) => b.id === selectedId) ?? null;

  // -- loading

  // This editor is gone (another chapter opened, or this one again): what it asked for is old news.
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true; // mounted (again, under React's development double mount)
    return () => {
      alive.current = false;
    };
  }, []);
  const adoptState = useCallback(
    (state: Partial<EditorState>) => {
      // An answer about another opening of the chapter (one opened since, here or in another
      // window), or one arriving after this editor went, changes nothing it shows.
      if (!alive.current || (state.session && state.session.openId !== openId)) return;
      // Taken while a run was going that has ended since (or before a later one): all of it is old.
      if (wb.behind(state)) return;
      if (state.session) setSession(state.session);
      if (state.lines) setLines(state.lines);
      if (state.undo) setUndo(state.undo);
      if (state.scan) setScan(state.scan);
      if (state.translate) setTranslate(state.translate);
      if (state.clipboard !== undefined) setClipboard(state.clipboard);
    },
    [openId, setScan, setSession, setTranslate, wb.behind],
  );

  const refreshState = useCallback(async () => {
    try {
      const state = await readSettled<EditorState & { session: EditorState['session'] | null }>('/api/session/state', { open: openId }, () => alive.current);
      if (state?.session) adoptState(state);
    } catch (error) {
      // Asked by an editor since left (another chapter opened): its failure is not this chapter's.
      if (alive.current) fail(error);
    }
  }, [adoptState, fail]);

  const loadPage = useCallback(
    async (id: number | null, select: number | null | undefined = null) => {
      const request = ++pageRequest.current;
      // The page shown, read again (a refresh): the line chosen at the start, to tell whether the
      // user chose another one while it was being read.
      const again = id !== null && id === live.current.pageId && live.current.detail?.page.id === id;
      const chosen = live.current.selectedId;
      setPageId(id);
      if (id === null) {
        setDetail(null);
        setSelectedId(null);
        return;
      }
      try {
        let page: PageDetail;
        for (let tries = 0; ; tries += 1) {
          const wrote = pageWrites.current.get(id) ?? 0;
          page = await api<PageDetail>('GET', `/api/session/pages/${id}`);
          if (request !== pageRequest.current) return;
          if (wrote === (pageWrites.current.get(id) ?? 0)) break;
          // A change made here landed while this was being read: what was read may be older than
          // it (the field would go back to words already replaced, and the next save be refused),
          // so it is read again. Still overtaken after a few tries, it is dropped: the page stays
          // as the latest change brought it, never older.
          if (tries >= 4) return;
        }
        setDetail(page);
        if (select !== undefined) {
          // A line chosen while the page was read again stays chosen (the read only brings the page
          // up to date): what the next key does is about that line, not the one asked for earlier.
          const now = live.current.selectedId;
          const wanted = again && now !== chosen ? now : select;
          setSelectedId(wanted !== null && page.bubbles.some((b) => b.id === wanted) ? wanted : null);
        }
      } catch (error) {
        if (request !== pageRequest.current) return;
        if (error instanceof ApiError && error.status === 404) {
          // The page is gone (deleted in another window): the chapter is read again, and what is
          // shown moves to its first page (or to none), so nothing is left pointing at it.
          try {
            const state = await readSettled<EditorState & { session: EditorState['session'] | null }>('/api/session/state', { open: openId }, () => alive.current);
            if (request !== pageRequest.current) return;
            if (state?.session && !state.session.pages.some((p) => p.id === id)) {
              adoptState(state);
              say('这一页已经不在了（可能在别的窗口删掉了），已转到现有的页面。', 'warn', 8000);
              void reloadRef.current(state.session.pages[0]?.id ?? null, null);
              return;
            }
          } catch {
            // Said below, as any other failure to read the page.
          }
        }
        fail(error);
      }
    },
    [adoptState, fail, say],
  );
  const reloadRef = useRef(loadPage);
  reloadRef.current = loadPage;

  /** Take in an edit's reply: the page, the chapter, the selection and the status message.
   *  ``sent`` is the page-navigation count when the edit was made: if the user has moved to another
   *  page since, the reply still updates the chapter but never pulls the view back to its page. */
  const applyResponse = useCallback(
    (response: EditResponse, { select = true, sent, chosen }: { select?: boolean; sent?: number; chosen?: number } = {}) => {
      adoptState(response);
      const moved = sent !== undefined && sent !== pageRequest.current;
      // A line chosen by the user while the edit was on its way stays chosen.
      if (chosen !== undefined && chosen !== userChose.current) select = false;
      if (response.page) {
        if (!moved || response.page.page.id === live.current.pageId) {
          if (response.page.page.id !== live.current.pageId) pageRequest.current += 1;
          pageWrites.current.set(response.page.page.id, (pageWrites.current.get(response.page.page.id) ?? 0) + 1);
          setPageId(response.page.page.id);
          setDetail(response.page);
        }
      } else if (response.pageId === null && live.current.pageId !== null
                 && !response.session.pages.some((p) => p.id === live.current.pageId)) {
        void loadPage(response.session.pages[0]?.id ?? null);
      }
      if (select && !moved) setSelectedId(response.selected ?? null);
      if (response.message) say(response.message);
    },
    [adoptState, loadPage, say],
  );

  /** A request refused because another chapter is open now: said once, nothing reloaded. */
  const failEdit = useCallback(
    (error: unknown) => {
      if (error instanceof ApiError && error.stale) {
        toast(error.message, 'error');
        return;
      }
      fail(error);
    },
    [fail, toast],
  );

  /** One edit at a time, in order: a reply never lands on a page newer than itself.
   *  ``onError`` may take a refusal itself (returning true), instead of the usual error notice. */
  const edit = useCallback(
    (op: string, body: Record<string, unknown> = {},
      { select = true, pageId: target, onError }: { select?: boolean; pageId?: number; onError?: (error: unknown) => boolean } = {}) => {
      const page = target ?? live.current.pageId;
      if (page === null) return Promise.resolve(null);
      const sent = pageRequest.current;
      const chosen = userChose.current;
      const run = queue.current.then(async () => {
        try {
          const response = await api<EditResponse>('POST', `/api/session/pages/${page}/edit`, { op, ...body });
          applyResponse(response, { select, sent, chosen });
          return response;
        } catch (error) {
          if (error instanceof ApiError && error.status === 404) void loadPage(live.current.pageId, live.current.selectedId);
          if (!onError?.(error)) failEdit(error);
          return null;
        }
      });
      queue.current = run;
      return run;
    },
    [api, applyResponse, failEdit, loadPage],
  );

  const post = useCallback(
    (path: string, body?: unknown, method: 'POST' | 'PUT' = 'POST') => {
      const sent = pageRequest.current;
      // As for edit(): a line the user chooses while this is on its way (an undo, a redo…) stays chosen.
      const chosen = userChose.current;
      const run = queue.current.then(async () => {
        try {
          const response = await api<EditResponse>(method, path, body);
          applyResponse(response, { sent, chosen });
          return response;
        } catch (error) {
          failEdit(error);
          return null;
        }
      });
      queue.current = run;
      return run;
    },
    [api, applyResponse, failEdit],
  );

  // Leaving the chapter or closing the window waits for the edits already on their way.
  useEffect(() => registerPending({ flush: () => queue.current.then(() => true, () => true), dirty: () => false }), []);

  // Words typed into a line that is gone (deleted, split or merged in another window) before they
  // could be saved: kept, where they can be read and copied, until the user copies them into a line
  // or gives them up; a refresh keeps them (sessionStorage) and leaving the work asks about them.
  const lostKey = `cw-lost-words:${session.path}`;
  const [lostWords, setLostWords] = useState<LostWords[]>(() => {
    try {
      const kept = JSON.parse(sessionStorage.getItem(lostKey) ?? '[]');
      return Array.isArray(kept) ? kept : [];
    } catch {
      return [];
    }
  });
  const lostNow = useRef(lostWords);
  lostNow.current = lostWords;
  useEffect(() => {
    try {
      if (lostWords.length) sessionStorage.setItem(lostKey, JSON.stringify(lostWords));
      else sessionStorage.removeItem(lostKey);
    } catch {
      // Kept for this page only.
    }
  }, [lostKey, lostWords]);
  const keepLost = useCallback((words: string, page: number, id: number) => {
    const at = live.current.session.pages.find((p) => p.id === page);   // index counts from 1
    const number = at ? at.index : null;
    const entry = { key: Date.now() + Math.random(), words, page: number, line: id };
    const add = (all: LostWords[]) => (all.some((w) => w.page === number && w.line === id && w.words === words) ? all
      : [...all, entry]);
    // Written down at once: the answer may come once the editor is gone (the chapter left), and the
    // words must still be there when it is opened again.
    try {
      const stored = JSON.parse(sessionStorage.getItem(lostKey) ?? '[]');
      sessionStorage.setItem(lostKey, JSON.stringify(add(Array.isArray(stored) ? stored : [])));
    } catch {
      // Kept for this page only.
    }
    setLostWords(add);
    toast('这句对白已经不存在（可能在别的窗口删掉了），没有保存的文字留在了画布下方的「没能写入的文字」里，可以复制到新的对白里。', 'error');
  }, [lostKey, toast]);
  const dropLost = useCallback((key: number) => setLostWords((all) => all.filter((w) => w.key !== key)), []);
  useEffect(() => registerPending({
    flush: () => Promise.resolve(lostNow.current.length === 0),
    retry: () => Promise.resolve(lostNow.current.length === 0),
    dirty: () => lostNow.current.length > 0,
    discard: () => setLostWords([]),
    describe: () => `${lostNow.current.length} 段没能写入的文字（对白已在别处删掉）`,
    focus: () => document.querySelector<HTMLElement>('.lost-words .lw-text')?.focus(),
  }), []);

  // The words typed into the right panel, line by line, for this opening (editor/drafts.ts): they
  // outlive the fields that show them, so choosing another line or page never loses them.
  const draftIo = useRef<DraftIo>({ edit: () => Promise.resolve(null), beacon: () => undefined, lost: () => undefined });
  draftIo.current = {
    edit: (op, body, options) => edit(op, body, options),
    beacon: (page, body) =>
      void api('POST', `/api/session/pages/${page}/edit`, body, { keepalive: true }).catch(() => undefined),
    lost: (words, page, id) => keepLost(words, page, id),
  };
  const draftsRef = useRef<Drafts | null>(null);
  if (!draftsRef.current) draftsRef.current = new Drafts(draftIo);
  const drafts = draftsRef.current;

  useEffect(() => {
    void refreshState();
    void loadPage(pageId, null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The practice chapter opens on its first line, cursor in the translation (start_practice).
  useEffect(() => {
    if (wb.intent !== 'practice' || !detail) return;
    wb.setIntent(null);
    const first = detail.bubbles[0];
    if (first) {
      setSelectedId(first.id);
      setFocusRequest({ field: 'translation', stamp: Date.now() });
    }
  }, [detail, wb]);

  // Pages just imported into this chapter: show the first of them (reload_pages(added[0])).
  const seenAdded = useRef(wb.lastAdded?.stamp ?? 0);
  useEffect(() => {
    const added = wb.lastAdded;
    if (!added || added.stamp === seenAdded.current) return;
    seenAdded.current = added.stamp;
    void loadPage(added.ids[0] ?? null, null);
    void refreshState();
  }, [loadPage, refreshState, wb.lastAdded]);

  // Server-sent progress: scan state, pages the scan committed, chapter-wide changes.
  useEffect(() => {
    let pending: ReturnType<typeof setTimeout> | undefined;
    const soon = (fn: () => void, ms = 250) => {
      clearTimeout(pending);
      pending = setTimeout(fn, ms);
    };
    const reloadCurrent = (attempt = 0) => {
      if (canvas.current?.isBusy() && attempt < 20) {
        setTimeout(() => reloadCurrent(attempt + 1), 400);   // refresh_page_regions waits for the edit in hand
        return;
      }
      void loadPage(live.current.pageId, live.current.selectedId);
    };
    return openEvents({
      scan: (data) => setScan(data),
      // Each saved batch shows on the canvas as it lands (run_translation saves batch by batch).
      translate: (data) => {
        setTranslate(data);
        if (data.landed) {
          soon(() => void refreshState(), 150);
          reloadCurrent();
        }
      },
      page: (data) => {
        soon(() => void refreshState());
        if (data.pageId === live.current.pageId) reloadCurrent();
      },
      session: () => {
        void refreshState();
        reloadCurrent();
      },
      notice: (data) => (data.error ? toast(data.message, 'error') : say(data.message)),
    });
  }, [loadPage, refreshState, say, setScan, setTranslate, toast]);

  // A scan's closing message, when it ends while this chapter is open (finish_auto_dialogue);
  // the result of an earlier scan is not replayed on opening a chapter.
  // With 自动接续 on, a scan that leaves every page found goes on to 翻译对白 (app.py
  // finish_auto_dialogue → continue_workflow("translate"), which opens it only when the chapter's next
  // step is translating): the sheet opens, and nothing is sent until it is confirmed there.
  const wasRunning = useRef(false);
  useEffect(() => {
    const scan = wb.scan;
    if (wasRunning.current && !scan.running) {
      if (scan.message) say(scan.message, scan.error ? 'warn' : 'info', 12000);
      if (wb.prefs.autoContinue && !scan.cancelled && !scan.error && !scan.failed && !scan.queued) {
        void refreshState().then(() =>
          setTimeout(() => {
            if (live.current.session.workflow.task.action === 'translate') continueRef.current.translate();
          }, 300),
        );
      }
    }
    wasRunning.current = scan.running;
  }, [refreshState, say, wb.prefs.autoContinue, wb.scan]);

  // open_translation's finished(): the page again, the result in the status line or as an error,
  // and after a whole chapter, on to its next step when 自动接续 is on.
  const translateToken = useRef<number | null>(null);
  const openReviewRef = useRef<() => void>(() => undefined);
  /** Where 自动接续 goes next; set on every render so each opener sees the current state. */
  const continueRef = useRef({ translate: () => {}, doubt: () => {}, export: () => {} });
  useEffect(() => {
    const t = wb.translate;
    if (t.running) {
      translateToken.current = t.token ?? null;
      return;
    }
    if (translateToken.current === null || t.token !== translateToken.current) return;
    translateToken.current = null;
    void refreshState();
    void loadPage(live.current.pageId, live.current.selectedId);
    if (t.error) toast(t.detail ? `${t.detail}\n${t.error}` : t.error, 'error');
    else if (t.detail) say(t.detail, 'info', 12000);
    // resume_pending_continuation("check"), by 校对方式: the first 原文疑点 when there is one; 整章校对
    // when every line waits for 定稿; 选择导出格式 when the chapter is ready to export.
    if (t.continueCheck && !t.stopped && wb.prefs.autoContinue) {
      setTimeout(() => {
        const action = live.current.session.workflow.task.action;
        if (action === 'doubt') continueRef.current.doubt();
        else if (action === 'review' || action === 'confirm') openReviewRef.current();
        else if (action === 'export') continueRef.current.export();
      }, 300);
    }
  }, [loadPage, refreshState, say, toast, wb.prefs.autoContinue, wb.translate]);

  // -- selection and navigation

  const select = useCallback((id: number | null) => {
    userChose.current += 1;
    setSelectedId(id);
  }, []);

  const goToPage = useCallback(
    (id: number, selectId: number | null = null) => {
      setMenu(null);
      if (id === live.current.pageId) {
        userChose.current += 1;
        setSelectedId(selectId);
        return Promise.resolve();
      }
      setDraw(null);
      return loadPage(id, selectId);
    },
    [loadPage],
  );

  const goToLine = useCallback(
    async (page: number, bubble: number, editField = false) => {
      await goToPage(page, bubble);
      setSelectedId(bubble);
      requestAnimationFrame(() => canvas.current?.reveal(bubble));
      if (editField) setFocusRequest({ field: 'translation', stamp: Date.now() });
    },
    [goToPage],
  );

  // Leaving the work waits for the typed words; one that cannot be saved is asked about by line.
  const goLine = useRef(goToLine);
  goLine.current = goToLine;
  useEffect(() => registerPending({
    flush: () => drafts.flushAll(),
    retry: () => drafts.retryAll(),
    // Anything typed that the service has not taken yet counts: words still waiting for their typing
    // delay too. Ways out inside the workbench save them first (flush), so they ask only when a save
    // is refused; but when the tab itself goes away the last request can only be sent blind (the
    // beacon) and, refused because the line changed elsewhere, nobody would be left to see it. So
    // the browser asks first, and staying lets the save go on in its usual order.
    dirty: () => drafts.unsaved().length > 0,
    discard: () => drafts.discardAll(),
    beacon: () => drafts.beacon(),
    describe: () => {
      const items = drafts.unsaved();
      const order = live.current.session.pages.map((p) => p.id);
      const where = [...new Set(items.map((i) => order.indexOf(i.page) + 1))].filter((n) => n > 0)
        .sort((a, b) => a - b).map((n) => `第 ${n} 页`).join('、');
      const elsewhere = items.some((i) => i.refusal?.theirs);
      const reason = items.find((i) => i.refusal?.message && !i.refusal.theirs)?.refusal?.message;
      const saving = items.every((i) => i.refusal === null);
      return `${where || '本章'}有 ${items.length} 句对白的修改还没有保存`
        + (elsewhere ? '：这句在别处改过了，要先选用哪一版。'
          : reason ? `：${reason.replace(/。$/, '')}。`
          : saving ? '：正在保存，稍等一下再离开。' : '。');
    },
    focus: () => {
      const first = drafts.unsaved().find((line) => line.refusal !== null) ?? drafts.unsaved()[0];
      if (first) void goLine.current(first.page, first.id, true);
    },
  }), [drafts]);

  /** step_page / wheel_page: the next or previous page, with the boundary said out loud. */
  const stepPage = useCallback(
    (step: number, { wheel = false } = {}) => {
      const ids = live.current.session.pages.map((p) => p.id);
      const here = ids.indexOf(live.current.pageId ?? -1);
      const target = here + step;
      if (target < 0 || target >= ids.length) {
        if (wheel || ids.length) say(step > 0 ? '已经是最后一页。' : '已经是第一页。', 'info', 2500);
        return;
      }
      void goToPage(ids[target]);
      if (wheel) {
        const page = live.current.session.pages[target];
        say(`第 ${target + 1} / ${ids.length} 页 · ${page.name}　滚轮或左右键翻页，Ctrl+滚轮缩放`, 'info', 4000);
      }
    },
    [goToPage, say],
  );

  /** Still on the line ``from`` names (no other line or page chosen since). */
  const stillAt = useCallback(
    (from: { page: number | null; line: number | null }) =>
      live.current.pageId === from.page && live.current.selectedId === from.line,
    [],
  );

  const stepRegion = useCallback(
    (step: number, editField = false, from?: { page: number | null; line: number | null }) => {
      if (from && !stillAt(from)) return;              // another line was chosen meanwhile: it stays
      const { lines: l, pageId: p, selectedId: s } = live.current;
      const place = neighbourLine(l, live.current.session.pages.map((x) => x.id), p, s, step);
      if (!place) {
        if (l.lines.length) say(step > 0 ? '已经是本章最后一句。' : '已经是本章第一句。');
        return;
      }
      void goToLine(place[0], place[1], editField);
    },
    [goToLine, say, stillAt],
  );

  const jumpTo = useCallback(
    (places: [number, number][], label: string, empty: string) => {
      const { lines: l, pageId: p, selectedId: s } = live.current;
      const found = nextPlace(places, l, live.current.session.pages.map((x) => x.id), p, s);
      if (!found) {
        say(empty);
        return;
      }
      void goToLine(found.place[0], found.place[1]);
      say(`${label} ${found.index}/${found.total}`);
    },
    [goToLine, say],
  );

  const nextDoubt = useCallback(() => jumpTo(live.current.lines.doubts, '原文疑点', '整章没有待处理的原文疑点。'), [jumpTo]);
  const nextReview = useCallback(() => {
    const l = live.current.lines;
    if (l.doubts.length) return nextDoubt();
    if (!l.review.length) {
      const progress = live.current.session.workflow.progress;
      const missing = progress.regions - progress.translated;
      if (missing) return say(`还有 ${missing} 处没有译文，先翻译再校对。`);
      // No machine drafts left, but lines corrected by hand may still wait to be made final.
      const place = neighbourLine(l, live.current.session.pages.map((x) => x.id), live.current.pageId,
        live.current.selectedId, 1, { unfinished: true, wrap: true });
      if (!place) return say('整章的译文都已定稿。');
      void goToLine(place[0], place[1]);
      say(`还有 ${l.lines.filter(([, , final]) => !final).length} 句改过但没定稿。`);
      return;
    }
    jumpTo(l.review, '待校对的机器草稿', '');
  }, [goToLine, jumpTo, nextDoubt, say]);

  /** 采用 / 忽略 one 原文疑点. Unless every line is proofread (逐句定稿), the next doubt comes up at
   *  once: with nothing else waiting, handling the doubts is the whole of proofreading. */
  const resolveDoubt = useCallback(
    async (op: 'adoptCheck' | 'dismissCheck', id: number, shown: { source: string; quote: string; fix: string },
      page: number | null = live.current.pageId) => {
      if (page === null) return;
      // Sent for the page the doubt was shown on, whatever page is open by the time it goes.
      const response = await edit(op, { id, ...shown }, { pageId: page });
      if (!response?.changed || live.current.review === 'every') return;
      const l = response.lines;
      const found = nextPlace(l.doubts, l, response.session.pages.map((x) => x.id), live.current.pageId, id);
      if (!found) {
        say(`${response.message} 原文疑点都处理完了，可以导出了。`);
        return;
      }
      await goToLine(found.place[0], found.place[1]);
      say(`${response.message} 下一处原文疑点 ${found.index}/${found.total}。`);
    },
    [edit, goToLine, say],
  );

  /** 采用原文疑点建议 (right panel or canvas menu): what is typed in the line is saved first (nothing
   *  is adopted over a change that could not be saved), and the request names the source and the
   *  suggestion that were on screen; the service refuses one that is no longer the line's doubt. */
  const adoptDoubt = useCallback(
    async (id: number, shown: { source: string; quote: string; fix: string }) => {
      const page = live.current.pageId;
      if (page === null) return;
      if (!(await drafts.flushLine(page, id))) {
        say('这句的修改还没有保存成功，没有采用建议。请先处理保存提示。', 'warn');
        return;
      }
      await resolveDoubt('adoptCheck', id, shown, page);
    },
    [drafts, resolveDoubt, say],
  );

  /** 校对方式, kept for every chapter. 全按建议 also takes every open doubt's suggestion right away. */
  const setReviewMode = useCallback(
    async (mode: ReviewMode) => {
      await wb.savePrefs({ reviewMode: mode });
      let adopted = '';
      if (mode === 'accept' && live.current.lines.doubts.length) {
        adopted = (await edit('adoptAllChecks', { id: live.current.selectedId }, { select: false }))?.message ?? '';
      }
      await refreshState();
      const said = {
        anomalies: '校对方式：只看异常。只有原文疑点需要你过目，其余译文可以直接导出。',
        accept: '校对方式：全按建议。原文疑点自动按建议改正，翻完就能导出。',
        every: '校对方式：逐句定稿。每句都要确认后才算校对完成。',
      }[mode];
      say(adopted ? `${said} ${adopted}` : said);
    },
    [edit, refreshState, say, wb.savePrefs],
  );

  /** jump_to_status: the next region of one state on this page. */
  const jumpToStatus = useCallback(
    (key: StatusKey) => {
      const page = live.current.detail;
      if (!page) return;
      const ids = page.counts[key];
      if (!ids.length) return;
      const order = page.bubbles.map((b) => b.id);
      const here = live.current.selectedId === null ? -1 : order.indexOf(live.current.selectedId);
      const target = ids.find((id) => order.indexOf(id) > here) ?? ids[0];
      setSelectedId(target);
      canvas.current?.reveal(target);
      say(`${STATUS_LABELS[key]} ${ids.indexOf(target) + 1}/${ids.length} · ${STATUS_HINTS[key]}`);
    },
    [say],
  );

  const editTranslation = useCallback(() => {
    if (live.current.selectedId === null) return;
    setFocusRequest({ field: 'translation', stamp: Date.now() });
  }, []);

  const activate = useCallback((id: number) => {
    userChose.current += 1;
    setSelectedId(id);
    setFocusRequest({ field: 'translation', stamp: Date.now() });
  }, []);

  const focusCanvas = useCallback(() => canvas.current?.focus(), []);

  // -- modes and drawing

  const setMode = useCallback(
    (next: Mode, quiet = false) => {
      if (next !== 'normal') setDraw(null);
      setModeState(next);
      if (!quiet) say(MODE_MESSAGES[next]);
      if (next !== 'normal') canvas.current?.focus();
    },
    [say],
  );

  const toggleMode = useCallback(
    (next: Exclude<Mode, 'normal'>) => {
      if (live.current.pageId === null) return;
      setMode(live.current.mode === next ? 'normal' : next);
    },
    [setMode],
  );

  const startDraw = useCallback(() => {
    if (live.current.pageId === null) return;
    if (live.current.mode !== 'normal') setModeState('normal');
    setDraw({ kind: 'new' });
    say('沿对白区域按住并拖动鼠标，松开完成。Esc 取消。');
    canvas.current?.focus();
  }, [say]);

  const drawShape = useCallback(
    (target: ShapeTarget, id = live.current.selectedId) => {
      if (id === null) return;
      if (live.current.mode !== 'normal') setModeState('normal');
      setDraw({ kind: 'shape', id, target });
      say(DRAW_MESSAGES[target]);
      canvas.current?.focus();
    },
    [say],
  );

  const cancelDraw = useCallback(() => {
    setDraw(null);
  }, []);

  /** edit_group(False), on the canvas itself: circle the two new dialogues in turn. */
  const startSplit = useCallback(() => {
    const id = live.current.selectedId;
    if (id === null) return;
    if (live.current.mode !== 'normal') setModeState('normal');
    setDraw({ kind: 'split', id, parts: [] });
    say('拆分对白：依次圈出两条对白。第一条继承原文、译文和角色，第二条留空。Esc 取消。');
    canvas.current?.focus();
  }, [say]);

  /** edit_group(True): pick the dialogue that follows the selected one. */
  const startMerge = useCallback(() => {
    const id = live.current.selectedId;
    const page = live.current.detail;
    if (id === null || !page) return;
    if (page.bubbles.length < 2) {
      say('本页至少需要两处对白才能合并。');
      return;
    }
    if (live.current.mode !== 'normal') setModeState('normal');
    setDraw({ kind: 'merge', id, other: null, ok: false });
    say('合并对白：点选要接在当前对白之后的区域。两段原文与译文按此顺序换行拼接。Esc 取消。');
  }, [say]);

  // -- 拟声词图层 (SoundEffectControls): add, edit, move, hide, delete; no chapter undo, as before.

  const effectsUrl = (page: number) => `/api/session/pages/${page}/effects`;

  const startEffectDraw = useCallback(
    (effect: EffectItem | null) => {
      if (live.current.pageId === null) return;
      if (live.current.mode !== 'normal') setModeState('normal');
      setMenu(null);
      setDraw({ kind: 'effect', effect });
      say('沿拟声词要放的位置圈一圈，松开后使用外接文字框。Esc 取消。');
      canvas.current?.focus();
    },
    [say],
  );

  const editEffect = useCallback(
    async (effect: EffectItem | null, box?: Pick<EffectItem, 'x' | 'y' | 'width' | 'height'>) => {
      const page = live.current.pageId;
      if (page === null) return;
      try {
        const view = await api<EffectsView>('GET', effectsUrl(page));
        const original = effect && (view.effects.find((e) => e.id === effect.id) ?? null);
        if (effect && !original) {
          say('拟声词或页面版本已经变化，请刷新后重试。', 'warn');
          return;
        }
        const draft: EffectItem = original ?? {
          id: 0, text: '', family: 'Noto Sans CJK SC', size: 50, color: '#151515', visible: true,
          x: box?.x ?? 0, y: box?.y ?? 0, width: box?.width ?? 1, height: box?.height ?? 1,
        };
        setMenu(null);
        setEffectEdit({
          pageId: page, version: view.version, original, draft,
          others: view.effects.filter((e) => e.id !== original?.id), fonts: view.fonts, stamp: Date.now(),
        });
      } catch (error) {
        fail(error);
      }
    },
    [fail, say],
  );

  /** The new box from 重新圈定位置 (saved at once) or from 圈选并添加 (the dialog opens on it). */
  const effectDrawn = useCallback(
    async (effect: EffectItem | null, points: Point[]) => {
      const page = live.current.pageId;
      if (page === null) return;
      const xs = points.map((p) => p[0]);
      const ys = points.map((p) => p[1]);
      const box = { x: Math.min(...xs), y: Math.min(...ys), width: Math.max(...xs) - Math.min(...xs), height: Math.max(...ys) - Math.min(...ys) };
      if (Math.min(box.width, box.height) <= 0) return;
      if (effect) await post(`${effectsUrl(page)}/${effect.id}`, { base: effect, change: box }, 'PUT');
      else {
        say('已圈定拟声词位置，在右侧填写文字和样式。');
        await editEffect(null, box);
      }
    },
    [editEffect, post, say],
  );

  const saveEffect = useCallback(
    async (edit: EffectEdit, effect: EffectItem) => {
      const fields = { ...effect, id: undefined };
      const result = edit.original
        ? await post(`${effectsUrl(edit.pageId)}/${edit.original.id}`, { base: edit.original, change: fields }, 'PUT')
        : await post(effectsUrl(edit.pageId), { draft: fields, version: edit.version });
      return Boolean(result);
    },
    [post],
  );

  const toggleEffect = useCallback(
    (effect: EffectItem) => {
      const page = live.current.pageId;
      if (page !== null) void post(`${effectsUrl(page)}/${effect.id}`, { base: effect, change: { visible: !effect.visible } }, 'PUT');
    },
    [post],
  );

  const deleteEffect = useCallback(
    (effect: EffectItem) => {
      const page = live.current.pageId;
      if (page !== null) void post(`${effectsUrl(page)}/${effect.id}/delete`, { base: effect });
    },
    [post],
  );

  const setEffectsLayer = useCallback(
    (visible: boolean, version: number) => {
      const page = live.current.pageId;
      if (page !== null) void post(`${effectsUrl(page)}/layer`, { visible, version });
    },
    [post],
  );

  const strokeDone = useCallback(
    async (points: Point[]) => {
      const { draw: target, mode: m, selectedId: s } = live.current;
      if (target?.kind === 'split') {
        const parts = [...target.parts, points];
        const check = await edit('splitCheck', { id: target.id, parts }, { select: false });
        if (check) setDraw({ ...target, parts });
        return;
      }
      if (!target && m === 'cut') {
        await edit('cutCircled', { stroke: points });
        return;
      }
      setDraw(null);
      if (target?.kind === 'effect') {
        void effectDrawn(target.effect, points);
        return;
      }
      if (target?.kind === 'shape') {
        await edit('shape', { id: target.id, target: target.target, stroke: points });
        return;
      }
      const result = await edit('create', { points });
      if (result?.changed && result.selected !== s) setFocusRequest({ field: 'translation', stamp: Date.now() });
    },
    [edit, effectDrawn],
  );

  const confirmSplit = useCallback(async () => {
    const target = live.current.draw;
    if (target?.kind !== 'split' || target.parts.length !== 2) return;
    const result = await edit('split', { id: target.id, parts: target.parts });
    if (result) setDraw(null);
  }, [edit]);

  const pickMerge = useCallback(
    async (other: number | null) => {
      const target = live.current.draw;
      if (target?.kind !== 'merge') return;
      if (other === null || other === target.id) {
        setDraw({ ...target, other: null, ok: false });
        return;
      }
      setDraw({ ...target, other, ok: false });
      const check = await edit('mergeCheck', { id: target.id, other }, { select: false });
      setDraw((d) => (d?.kind === 'merge' && d.other === other ? { ...d, ok: Boolean(check && !check.changed) } : d));
    },
    [edit],
  );

  const confirmMerge = useCallback(async () => {
    const target = live.current.draw;
    if (target?.kind !== 'merge' || target.other === null) return;
    const result = await edit('merge', { id: target.id, other: target.other });
    if (result) setDraw(null);
  }, [edit]);

  // -- edits

  const deleteSelected = useCallback(
    async (id = live.current.selectedId) => {
      if (id === null) return;
      await edit('delete', { ids: [id] });
    },
    [edit],
  );

  /** canvas_picked: in delete mode a click removes what it hits; otherwise it selects. */
  const pick = useCallback(
    (id: number | null) => {
      if (live.current.draw?.kind === 'merge') {
        void pickMerge(id);
        return;
      }
      if (live.current.mode === 'delete') {
        if (id !== null) void deleteSelected(id);
        return;
      }
      userChose.current += 1;
      setSelectedId(id);
    },
    [deleteSelected, pickMerge],
  );

  const reshape = useCallback((id: number, points: Point[]) => void edit('reshape', { id, points }), [edit]);
  const moveRegion = useCallback((step: number) => {
    if (live.current.selectedId !== null) void edit('move', { id: live.current.selectedId, step });
  }, [edit]);
  const resetMasks = useCallback(() => {
    if (live.current.selectedId !== null) void edit('resetMasks', { id: live.current.selectedId });
  }, [edit]);

  /** confirm_and_next: this line is final; on to the next one that is not, across pages.
   *  ``flush`` saves the field first: if that save is refused nothing is made final, the line stays
   *  and the cursor stays in the field. ``text`` is the wording on screen: the server makes final only
   *  that wording, never an older saved one. */
  const confirmNext = useCallback(
    async (flush?: () => Promise<boolean>, text?: string) => {
      // From the canvas (no field of its own): everything typed is saved first; the line being
      // made final must be saved (a refused change of another line stays where it is).
      const here = live.current;
      // The line Ctrl+Enter was pressed on: only that one is made final.
      const target = { page: here.pageId, id: here.selectedId };
      // What is reviewed is what was on screen at the press: the field's words (typed or saved),
      // else what the canvas showed; never a wording the save's answer brings back afterwards.
      const pressed = here.pageId !== null && here.detail?.page.id === here.pageId
        ? here.detail.bubbles.find((b) => b.id === here.selectedId) : undefined;
      const seen = pressed && here.pageId !== null ? drafts.view(here.pageId, pressed).words : null;
      const own = here.pageId !== null && here.selectedId !== null ? drafts.flushLine(here.pageId, here.selectedId) : Promise.resolve(true);
      const saved = flush ? await flush() : (await Promise.all([own, flushAll()]))[0];
      if (!saved) {
        say('这句的新译文没能保存，所以没有定稿，也没有跳到下一句。按提示改好后再按 Ctrl+Enter。', 'warn', 12000);
        setFocusRequest({ field: 'translation', stamp: Date.now() });
        return;
      }
      // Another page or line chosen while the save was on its way: the one chosen now is not made
      // final in its place (its wording could even match), and the view is left where it was taken.
      if (live.current.pageId !== target.page || live.current.selectedId !== target.id) {
        say('保存期间换了页面或句子，这次没有定稿。回到那句再按 Ctrl+Enter。', 'warn', 8000);
        return;
      }
      const { selectedId: id, detail: page } = live.current;
      const stillHere = () => live.current.pageId === target.page && live.current.selectedId === target.id;
      let confirmedNow = false;
      let fresh: Lines | undefined;
      if (id !== null) {
        const bubble = page?.bubbles.find((b) => b.id === id);
        // The words on screen at the press (typed, saved, or taken from another window by 改用这一版):
        // the page as last read may still have the line's older, empty translation.
        if (bubble && !(seen?.translation ?? bubble.translation).trim()) {
          say('这句还没有译文，写好后再定稿。');
          setFocusRequest({ field: 'translation', stamp: Date.now() });
          return;
        }
        if (bubble && bubble.state !== 'confirmed') {
          // Names the wording made final, and the source it was read against, as seen at the press.
          // The reply never chooses a line itself (select: false): what is chosen when it arrives is
          // the user's, who may have gone on to another line or page while it was on its way.
          const result = await edit('confirm', {
            id, text: text ?? seen?.translation ?? bubble.translation, source: seen?.source ?? bubble.source,
          }, target.page === null ? { select: false } : { pageId: target.page, select: false });
          if (!result || !result.confirmed) {
            if (!result) {
              // Refused (the line changed elsewhere, say): the page is read again, so what it asks to
              // look over is the line as it is now; anything typed here stays in its field. A line
              // chosen since stays chosen, and keeps the cursor.
              if (target.page !== null && live.current.pageId === target.page) void loadPage(target.page, live.current.selectedId);
              if (stillHere()) setFocusRequest({ field: 'translation', stamp: Date.now() });
            }
            return;
          }
          confirmedNow = true;
          fresh = result.lines;
        }
      }
      // The chapter as the service has it now (another window may have made lines final, or undone
      // them, since this one last heard): the next line and the count left come from there.
      // The chapter could not be read as it is now (no answer, or changes kept crossing the read):
      // what this window knows is used to move on, but never to say the chapter is all final.
      let unsure = false;
      if (!fresh) {
        try {
          const state = await readSettled<EditorState & { session: EditorState['session'] | null }>('/api/session/state', { open: openId }, () => alive.current);
          if (state?.session) {
            adoptState(state);
            fresh = state.lines;
          } else if (!state) unsure = true;
        } catch {
          unsure = true;
        }
      }
      const unknown = '没能读到整章现在的定稿情况，这次没有跳句。稍后再按 Ctrl+Enter 确认。';
      if (unsure && !confirmedNow && stillHere()) {
        say(unknown, 'warn', 10000);
        return;
      }
      const l = fresh ?? live.current.lines;
      const left = l.lines.filter(([, , final]) => !final).length;
      // Gone on to another line or page while this was on its way: the line is final as asked, and
      // the view stays where the user is now (no jump to the next line, no cursor taken back).
      if (!stillHere()) {
        if (confirmedNow) say(`刚才那句已定稿。期间换了句子，留在现在的位置（全章还有 ${left} 句没定稿）。`);
        return;
      }
      // The line pressed on, shown final here, is not final there (undone in another window): it is
      // what is left to look over, so the view stays on it, read again, and nothing is made final.
      const pressedNow = id === null ? undefined : l.lines.find(([, bubble]) => bubble === id);
      if (!confirmedNow && pressedNow && !pressedNow[2]) {
        if (target.page !== null && live.current.pageId === target.page) void loadPage(target.page, id);
        setFocusRequest({ field: 'translation', stamp: Date.now() });
        say(`这句的定稿在别处撤回了，现在还没定稿（全章还有 ${left} 句没定稿）。看过之后再按 Ctrl+Enter 定稿。`, 'warn', 10000);
        return;
      }
      const place = neighbourLine(l, live.current.session.pages.map((x) => x.id), live.current.pageId, id, 1,
        { unfinished: true, wrap: true });
      if (!place) {
        say(unsure ? unknown : left ? `还有 ${left} 句没定稿。` : '整章的对白都已定稿。', unsure ? 'warn' : 'info');
        return;
      }
      await goToLine(place[0], place[1], true);
      say(confirmedNow ? `已定稿。还有 ${left} 句没定稿，Ctrl+Z 可撤回刚才的定稿。` : `还有 ${left} 句没定稿。`);
    },
    [adoptState, api, drafts, edit, goToLine, loadPage, say],
  );

  /** 本页机器草稿全部定稿: what is typed is saved first, and the request names the machine drafts the
   *  page shows (id → wording). If the page now holds others (a translation landed meanwhile, a line
   *  changed elsewhere), nothing is made final and the page is shown again to be looked over. */
  const confirmPage = useCallback(async () => {
    const page = live.current.pageId;
    if (page === null) return;
    const machine = (shown: boolean) => new Map((live.current.detail?.page.id === page ? live.current.detail.bubbles : [])
      .filter((b) => b.state === 'machine' && b.translation.trim())
      .map((b) => {
        // At the click: the words on screen (a source being typed included); afterwards: the saved ones.
        const words = shown ? drafts.view(page, b).words : { translation: b.translation, source: b.source };
        return [b.id, { translation: words.translation, source: words.source }];
      }));
    // What the user saw when pressing the button: only these drafts, in these words, are made final.
    const seen = machine(true);
    if (!(await drafts.flushAll())) {
      say('还有修改没有保存成功，没有定稿。请先处理保存提示。', 'warn');
      return;
    }
    // Only the page the button was pressed on: another page turned to while saving is not made final.
    if (live.current.pageId !== page || live.current.detail?.page.id !== page) {
      say('保存期间换了页面，这次没有定稿。回到那一页再选「本页机器草稿全部定稿」。', 'warn', 8000);
      return;
    }
    // A draft the user rewrote meanwhile leaves the set; one that appeared or changed meanwhile
    // (a translation landed, an undo elsewhere) was never seen, so nothing is made final.
    const now = machine(false);
    if ([...now].some(([id, w]) => seen.get(id)?.translation !== w.translation || seen.get(id)?.source !== w.source)) {
      say('等待保存期间本页出现了新的机器草稿，或草稿被改过，这次没有定稿。看过之后再选「本页机器草稿全部定稿」。', 'warn', 10000);
      return;
    }
    const shown = Object.fromEntries([...now].map(([id, w]) => [String(id), w.translation]));
    const sources = Object.fromEntries([...now].map(([id, w]) => [String(id), w.source]));
    // Its answer never chooses a line: the one chosen by the time it arrives stays chosen.
    const response = await edit('confirmPage', { id: live.current.selectedId, drafts: shown, sources }, { pageId: page, select: false });
    if (!response && live.current.pageId === page) void loadPage(page, live.current.selectedId);
  }, [drafts, edit, loadPage, say]);

  const history = useCallback(
    async (reverse: boolean) => {
      if (live.current.draw || canvas.current?.isBusy()) return;
      await post(reverse ? '/api/session/undo' : '/api/session/redo');
    },
    [post],
  );

  const copyBubble = useCallback(async () => {
    const id = live.current.selectedId;
    if (id === null) {
      say('先单击画布上的对白，再复制。');
      return;
    }
    const result = await edit('copy', { id });
    if (result?.text !== undefined) {
      try {
        await navigator.clipboard.writeText(result.text);
      } catch {
        /* the dialogue is copied inside the workbench either way */
      }
      copiedText.current = result.text;
    }
  }, [edit, say]);

  const duplicateBubble = useCallback(() => {
    const id = live.current.selectedId;
    if (id === null) {
      say('先单击画布上的对白，再复制。');
      return;
    }
    void edit('duplicate', { id }).then((r) => r && requestAnimationFrame(() => canvas.current?.reveal(r.selected ?? -1)));
  }, [edit, say]);

  const pasteBubble = useCallback(
    (at: Point | null = canvas.current?.pointer() ?? null) => {
      void edit('paste', { at }).then((r) => {
        if (r?.changed) {
          setDraw(null);
          setModeState('normal');
          requestAnimationFrame(() => canvas.current?.reveal(r.selected ?? -1));
          canvas.current?.focus();
        }
      });
    },
    [edit],
  );

  // -- pages

  const renamePage = useCallback(
    async (id: number, name: string) => {
      const result = await post(`/api/session/pages/${id}/rename`, { name });
      if (result && live.current.pageId !== id) void loadPage(live.current.pageId, live.current.selectedId);
    },
    [loadPage, post],
  );

  const orderPages = useCallback(
    async (ids: number[], current: number, label: string) => {
      if (wb.scan.running) {
        say('正在导入或找对白，完成后再调整页序。');
        return;
      }
      const result = await post('/api/session/pages/order', { ids, current, label });
      if (result && current !== live.current.pageId) void loadPage(current, null);
    },
    [loadPage, post, say, wb.scan.running],
  );

  const movePage = useCallback(
    (id: number, step: number) => {
      const ids = live.current.session.pages.map((p) => p.id);
      const index = ids.indexOf(id);
      const target = index + step;
      if (index < 0 || target < 0 || target >= ids.length) return;
      ids.splice(target, 0, ids.splice(index, 1)[0]);
      void orderPages(ids, id, '调整页序');
    },
    [orderPages],
  );

  /** The page shown, read again as it is now (its line chosen stays chosen). */
  const reloadShown = useCallback(() => loadPage(live.current.pageId, live.current.selectedId), [loadPage]);

  const deletePage = useCallback(
    (id = live.current.pageId) => {
      if (id === null) return;
      void post(`/api/session/pages/${id}/delete`);
    },
    [post],
  );

  // -- finding dialogue

  const startScan = useCallback(
    async (pages: number[] | null, mode: 'find' | 'refind' = 'find') => {
      try {
        const result = await api<{ queued: boolean; message: string; scan: EditorState['scan']; session: EditorState['session'] }>(
          'POST', '/api/session/scan', { pages, mode },
        );
        // Answered after the scan it started was heard ending: its picture of the chapter (the step
        // it is at — 停止识别) is older than what is shown.
        if (wb.behind({ scan: result.scan })) return;
        setScan(result.scan);
        setSession(result.session);
        say(result.message);
      } catch (error) {
        fail(error);
      }
    },
    [fail, say, setScan, setSession, wb.behind],
  );

  /** refind_dialogue: ask first when unchanged automatic regions would be replaced. */
  const refind = useCallback(
    async (pages: number[] | null) => {
      if (wb.scan.running) {
        say('自动找对白正在进行，完成后再重新找。');
        return;
      }
      try {
        const plan = await api<{ pages: number; replaceable: number }>('POST', '/api/session/scan/plan', { pages });
        if (!plan.pages) return;
        if (plan.replaceable) setRefindAsk({ pages, replaceable: plan.replaceable, scope: pages ? '本页' : '整章' });
        else void startScan(pages, 'refind');
      } catch (error) {
        fail(error);
      }
    },
    [fail, say, startScan, wb.scan.running],
  );

  const stopScan = useCallback(async () => {
    try {
      // The stop names the run it means: a late one never stops a newer run (server/runs.py).
      setScan(await api('POST', '/api/session/scan/stop', { token: wb.scan.token }));
    } catch (error) {
      fail(error);
    }
  }, [fail, setScan, wb.scan.token]);

  // -- translating

  /** translate_dialog / open_translation: the sheet decides; quick sends at once when settings are complete. */
  const openTranslation = useCallback(
    (scope: TranslateScope = 'chapter', quick = false, roles?: { ids: number[]; language: string },
      target?: { pageId: number | null; selectedId: number | null; expectSource?: string }) => {
      if (live.current.pageId === null) {
        say('请先导入漫画，并填写或识别原文。');
        return;
      }
      if (wb.translate.running) {
        say('翻译仍在进行，可在状态栏查看进度或停止。');
        return;
      }
      if (wb.scan.running) {
        say('正在找对白，完成或停止后再翻译。');
        return;
      }
      // 重译这句 still on its way (its settings, its plan, its start): the next one waits for it,
      // never taking over its plan.
      if (translatingNow.current) {
        say('上一次翻译还在发送，请稍候再试。');
        return;
      }
      setMenu(null);
      // The page and line it is for (as asked, or chosen now): 重译这句 never goes to a line chosen
      // while its settings are fetched.
      setTranslating({ scope, quick, stamp: Date.now(), pageId: target ? target.pageId : live.current.pageId,
        selectedId: target ? target.selectedId : live.current.selectedId, expectSource: target?.expectSource,
        ...(roles ?? {}) });
    },
    [say, wb.scan.running, wb.translate.running],
  );

  // -- 角色 (translation_actions.review_roles / retry_role_translations / show_translation_advice / edit_notes)

  /** review_roles: the page's lines, judged against the page itself. */
  const openRoles = useCallback(() => {
    const page = live.current.pageId;
    if (page === null || !live.current.detail?.bubbles.length) {
      say('请先圈选或识别本页的对白。');
      return;
    }
    if (wb.translate.running) {
      say('翻译仍在进行，完成或停止后再校对角色。');
      return;
    }
    setMenu(null);
    setRoleRoom({ pageId: page, stamp: Date.now() });
  }, [say, wb.translate.running]);

  /** The room's exits: confirmed changes reload the page, then the lines they queued are offered for retranslation. */
  const closeRoles = useCallback(
    (confirmed?: RoleConfirmed) => {
      setRoleRoom(null);
      if (!confirmed) return;
      applyResponse(confirmed, { select: false });
      if (confirmed.affected.length) openTranslation('roles', false, { ids: confirmed.affected, language: confirmed.language });
    },
    [applyResponse, openTranslation],
  );

  /** retry_role_translations: the lines of this page still waiting since their roles changed. */
  const retryRoles = useCallback(async () => {
    const page = live.current.pageId;
    if (page === null) return;
    try {
      const pending = await api<{ affected: number[]; language: string; message: string }>(
        'GET', `/api/roles/pending?pageId=${page}`,
      );
      if (pending.affected.length) openTranslation('roles', false, { ids: pending.affected, language: pending.language });
      else say(pending.message);
    } catch (error) {
      fail(error);
    }
  }, [fail, openTranslation, say]);

  const openAdvice = useCallback((id = live.current.selectedId) => {
    const page = live.current.pageId;
    const region = live.current.detail?.bubbles.find((b) => b.id === id);
    if (page === null || !region?.hasAdvice) return;
    setMenu(null);
    setAdvising({ pageId: page, id: region.id, stamp: Date.now() });
  }, []);

  const openNotes = useCallback(() => {
    setMenu(null);
    setNotesOpen(true);
  }, []);

  /** open_selected_variants: only a line that has a translation to compare. */
  const openVariants = useCallback((id = live.current.selectedId) => {
    const page = live.current.pageId;
    const region = live.current.detail?.bubbles.find((b) => b.id === id);
    if (page === null || !region?.translation.trim()) return;
    setMenu(null);
    setVariantFor({ pageId: page, id: region.id, from: 'editor', stamp: Date.now() });
  }, []);

  /** 整章按原文方向排 (page by page, the original measured) / 整章改为横排; the status line offers to put them back.
   * Lines whose direction was chosen by hand, and generated lettering, are left as they are. */
  const writingRun = useRef(false);
  const chapterWriting = useCallback(
    async (how: 'original' | 'horizontal') => {
      if (writingRun.current) return;
      writingRun.current = true;
      type Row = { pageId: number; bubbleId: number; writing: 'horizontal' | 'vertical'; to?: 'horizontal' | 'vertical' };
      const changed: Row[] = [];
      let kept = 0;
      let failed: unknown = null;
      try {
        if (how === 'horizontal') {
          const result = await api<{ changed: Row[]; kept: number }>('POST', '/api/writing/chapter', { writing: 'horizontal' });
          changed.push(...result.changed);
          kept = result.kept;
        } else {
          const pages = live.current.session.pages.map((p) => p.id);
          for (const [n, id] of pages.entries()) {
            say(`正在看原文的排版方向：第 ${n + 1} / ${pages.length} 页…`, 'info', 0);
            try {
              const page = await api<{ changed: Row[]; kept: number }>('POST', `/api/writing/original/pages/${id}`);
              changed.push(...page.changed);
              kept += page.kept;
            } catch (error) {
              failed = error;
              break;
            }
          }
        }
      } catch (error) {
        failed = error;
      } finally {
        writingRun.current = false;
      }
      if (failed && !changed.length) return fail(failed);
      const note = kept ? `；${kept} 句是手动定的方向或生成字层，没动` : '';
      const stopped = failed ? `（${failed instanceof Error ? failed.message : String(failed)}，后面的页没有处理）` : '';
      if (!changed.length) {
        return say(how === 'original' ? `整章的排版方向已经和原文一致${note}。` : `整章已经都是横排${note}。`);
      }
      const message =
        how === 'original'
          ? `已按原文方向排好：${changed.filter((r) => r.to === 'vertical').length} 句改为竖排，${changed.filter((r) => r.to === 'horizontal').length} 句改为横排${note}。${stopped}`
          : `已把整章 ${changed.length} 句改为横排${note}。`;
      say(message, failed ? 'warn' : 'info', 20000, {
        label: '撤销',
        run: () =>
          void api<{ restored: number }>('POST', '/api/writing/restore', {
            rows: changed.map(({ pageId, bubbleId, writing }) => ({ pageId, bubbleId, writing })),
          })
            .then((r) => say(`已恢复 ${r.restored} 句原来的排版方向。`))
            .catch(fail),
      });
    },
    [fail, say],
  );

  const openSizes = useCallback(() => {
    if (live.current.pageId === null) return;
    setMenu(null);
    setSizesOpen(true);
  }, []);

  /** retranslate_selected: one line, with the desktop window's two refusals. From every way in (the
   *  line's panel, the 翻译 menu, the command palette, a shortcut) the line asked for has its words
   *  saved first: if that save is refused or gets no answer, nothing is planned or sent — the model
   *  never gets another version of its source. A line chosen while the save was on its way stays
   *  chosen; the translation still goes to the line it was asked for. */
  const retranslateSelected = useCallback(
    async (id = live.current.selectedId) => {
      const pageId = live.current.pageId;
      if (id === null || pageId === null) return;
      // The source on screen at the press: once saved, it is the one to be translated — if the line
      // has another by the time it is planned (changed in another window), nothing is sent.
      const pressed = live.current.detail?.page.id === pageId ? live.current.detail.bubbles.find((b) => b.id === id) : undefined;
      const expectSource = pressed ? drafts.view(pageId, pressed).words.source : undefined;
      if (!(await drafts.flushLine(pageId, id))) {
        say('这句的修改还没有保存成功，先处理右栏的提示再继续。', 'warn');
        return;
      }
      if (live.current.pageId !== pageId) return;
      const region = live.current.detail?.bubbles.find((b) => b.id === id);
      if (!region) return;
      if (!region.source.trim()) {
        say('这句还没有原文，先识别或填写原文再翻译。');
        return;
      }
      if (region.state === 'manual' || region.state === 'confirmed') {
        say('这句是人工写的或已定稿的译文，不会被重译；要重译请先清空译文。');
        return;
      }
      if (live.current.selectedId === null) setSelectedId(region.id);
      openTranslation('selected', true, undefined, { pageId, selectedId: region.id, expectSource });
    },
    [drafts, openTranslation, say],
  );

  const stopTranslation = useCallback(async () => {
    try {
      const reply = await api<TranslateState>('POST', '/api/translate/stop', { token: wb.translate.token });
      setTranslate((prev) => afterStop(prev, reply));
    } catch (error) {
      fail(error);
    }
  }, [fail, setTranslate, wb.translate.token]);

  // -- 整章校对

  /** review_chapter / open_review: scan the chapter (a job with progress), then the review room. */
  const openReview = useCallback(
    async (start: number | null = null) => {
      if (live.current.pageId === null) {
        say('请先导入漫画，再开始整章校对。');
        return;
      }
      if (wb.scan.running) {
        say('识别结束后即可检查全章。');
        return;
      }
      if (wb.translate.running) {
        say('翻译仍在进行，完成或停止后再检查全章。');
        return;
      }
      if (wb.busy || review) return;
      setMenu(null);
      wb.setBusy({ title: '正在检查整章…', message: '正在检查整章…', done: 0, total: 0 });
      try {
        const job = await api<Job<ReviewData & { empty?: boolean; message?: string }>>('POST', '/api/review/scan');
        const result = await waitJob(job, (j) =>
          wb.setBusy({ title: '正在检查整章…', message: j.message || j.title, done: j.done, total: j.total }),
        );
        if (result.empty) {
          say(result.message ?? '本章还没有对白。');
          return;
        }
        setReview({ data: result, start, stamp: Date.now() });
        wb.setReviewing(true);
      } catch (error) {
        fail(error);
      } finally {
        wb.setBusy(null);
      }
    },
    [fail, review, say, wb],
  );
  openReviewRef.current = () => void openReview();
  continueRef.current = {
    translate: () => openTranslation('chapter'),
    doubt: () => nextDoubt(),
    export: () => openExportRef.current(),
  };

  /** The dialog's exits: 回画布定位 goes to the line; a saved chapter reloads the page it left. */
  const closeReview = useCallback(
    async ({ saved, destination, exportAfter }: { saved: boolean; destination?: [number, number]; exportAfter?: boolean }) => {
      setReview(null);
      wb.setReviewing(false);
      void api('POST', '/api/review/close').catch(() => undefined);
      if (saved) await refreshState();
      if (exportAfter) {
        // ReviewDialog.export_requested → choose_export, after the pages it saved are reloaded.
        if (saved) await loadPage(live.current.pageId, live.current.selectedId);
        openExportRef.current();
      } else if (destination) {
        if (saved && destination[0] === live.current.pageId) await loadPage(destination[0], destination[1]);
        await goToLine(destination[0], destination[1]);
      } else if (saved) {
        await loadPage(live.current.pageId, live.current.selectedId);
        say('校改已保存，可继续校对或导出。');
      }
    },
    [goToLine, loadPage, refreshState, say, wb],
  );

  // -- 导出 (export_actions.ExportActions)

  /** The guards every export shares (run_job refused while another job ran). */
  const exportBlocked = useCallback(() => {
    if (live.current.pageId === null) return '请先导入漫画，再导出。';
    if (wb.scan.running) return '正在找对白，完成或停止后再导出。';
    if (wb.translate.running) return '翻译仍在进行，完成或停止后再导出。';
    return '';
  }, [wb.scan.running, wb.translate.running]);

  /** choose_export (Ctrl+Alt+E); with ``start`` the chosen format goes at once (export_all, export_book_here). */
  const openExport = useCallback(
    (extension: string | null = null, start = false) => {
      const blocked = exportBlocked();
      if (blocked) {
        say(blocked);
        return;
      }
      if (wb.busy) return;
      setMenu(null);
      setExporting({ extension, start, stamp: Date.now() });
    },
    [exportBlocked, say, wb.busy],
  );
  const openExportRef = useRef(openExport);
  openExportRef.current = openExport;

  /** open_export_folder: the last output, else the folder beside the project once it exists. */
  const openOutput = useCallback(async () => {
    if (live.current.pageId === null) return;
    try {
      const out = await api<{ path: string | null; message: string }>('GET', '/api/export/output');
      if (out.path) await wb.reveal(out.path);
      else say(out.message, out.message.includes('找不到') ? 'warn' : 'info', 8000);
    } catch (error) {
      fail(error);
    }
  }, [fail, say, wb]);

  /** Before anything is exported: every change typed is saved and every edit on its way answered,
   *  so the file is drawn from what the chapter really holds. A change that could not be saved (a
   *  refusal, or a line changed elsewhere waiting for the choice) stops the export and is shown. */
  const settleForExport = useCallback(async (): Promise<boolean> => {
    await queue.current.catch(() => undefined);
    const saved = await drafts.flushAll();
    await queue.current.catch(() => undefined);
    if (saved) return true;
    say('还有对白的修改没有保存成功，没有导出。请先处理保存提示（在别处改过的句子要先选用哪一版），再导出。', 'warn', 12000);
    const first = drafts.unsaved().find((line) => line.refusal !== null) ?? drafts.unsaved()[0];
    if (first) void goToLine(first.page, first.id, true);
    return false;
  }, [drafts, goToLine, say]);

  /** export_current, export_sound_effects, export_book: a save dialog, then one file. */
  const exportFile = useCallback(
    async (kind: ExportKind) => {
      const blocked = exportBlocked();
      if (blocked) {
        say(blocked);
        return;
      }
      if (wb.busy) return;
      setMenu(null);
      const pageId = kind === 'book' ? null : live.current.pageId;
      if (!(await settleForExport())) return;
      try {
        const query = new URLSearchParams({ kind, ...(pageId !== null ? { pageId: String(pageId) } : {}) });
        const suggestion = await api<{ folder: string; name: string }>('GET', `/api/export/suggest?${query}`);
        const chosen = await shell.pickSave(suggestion.folder, suggestion.name, kind);
        if (!chosen) return;
        const target = await api<{ path: string; exists: boolean; seen: string }>('POST', '/api/export/exists', { kind, path: chosen, pageId });
        // The system dialog already asked before replacing; the browser preview asks here.
        if (target.exists && !shell.hasDialogs()
          && !window.confirm(`「${target.path.split(/[\\/]/).pop()}」已经存在，要替换它吗？`)) return;
        // Anything typed while the dialog was open is saved too; the page is still the one asked for.
        if (!(await settleForExport())) return;
        if (pageId !== null && live.current.pageId !== pageId) {
          say('选择保存位置期间换了页面，没有导出。请回到那一页再导出。', 'warn');
          return;
        }
        const title = '正在导出…';
        wb.setBusy({ title, message: title, done: 0, total: 0 });
        // ``seen``: the file there that replacing was agreed to; one that appears or changes meanwhile stays.
        const job = await api<Job<{ path: string; message: string }>>('POST', '/api/export/file', { kind, path: target.path, pageId, seen: target.seen });
        const result = await waitJob(job, (j) => wb.setBusy({ title, message: j.message || title, done: j.done, total: j.total }));
        say(result.message, 'info', 15000, { label: '打开位置', run: () => void wb.reveal(result.path) });
      } catch (error) {
        fail(error);
      } finally {
        wb.setBusy(null);
      }
    },
    [exportBlocked, fail, say, settleForExport, wb],
  );

  /** start_ocr(True): read the selected region, then confirm the text before it replaces the source. */
  const recognize = useCallback(
    async (language: string | null = null, target = { pageId: live.current.pageId, id: live.current.selectedId }) => {
      if (target.pageId === null || target.id === null) return;
      const models = live.current.session.modelsAvailable;
      if (!models && language === null) {
        setOcrLanguage({ pageId: target.pageId, id: target.id });
        return;
      }
      if (language !== null) ocrTag.current = language;
      setWorking('正在识别选区原文…');
      try {
        const result = await api<{ text: string; current: string }>(
          'POST', `/api/session/pages/${target.pageId}/bubbles/${target.id}/recognize`, { language },
        );
        if (!result.text.trim()) say(models ? '选区内没有识别到文字，可调整轮廓后重试。' : '未识别到文字，可检查语言或重画选区后重试。');
        else setOcrResult({ pageId: target.pageId, id: target.id, text: result.text, current: result.current });
      } catch (error) {
        fail(error);
      } finally {
        setWorking(null);
      }
    },
    [fail, say],
  );

  // -- 页面处理 (the 页面处理 menu of the desktop window)

  const openPrepare = useCallback(() => {
    const page = live.current.pageId;
    if (page === null || !live.current.detail) return;
    setPreparing({ pageId: page, stamp: Date.now() });
  }, []);

  /** start_ocr(False): the language is asked each time, the last one chosen first. */
  const openPageOcr = useCallback((pageId: number | null = live.current.pageId) => {
    if (pageId !== null) setOcrLanguage({ pageId, id: null });
  }, []);

  /** recognize_page: Windows OCR over the whole page, then every line confirmed (OcrReviewDialog). */
  const ocrPage = useCallback(
    async (language: string, pageId: number) => {
      ocrTag.current = language;
      setWorking('正在本机识别原文…');
      try {
        const found = await api<PageOcrFound>('POST', `/api/session/pages/${pageId}/ocr`, { language });
        if (!found.candidates.length) say('未识别到文字，可检查语言或重画选区后重试。');
        else setPageOcr({ ...found, stamp: Date.now() });
      } catch (error) {
        fail(error);
      } finally {
        setWorking(null);
      }
    },
    [fail, say],
  );

  const addOcrLines = useCallback(
    async (found: PageOcrFound, lines: { points: [number, number][]; text: string }[]) => {
      const result = await post(`/api/session/pages/${found.pageId}/ocr/add`, { version: found.version, lines });
      if (result) setPageOcr(null);
      return Boolean(result);
    },
    [post],
  );

  /** switch_version: the original or a processed version of this page. */
  const switchVersion = useCallback(
    async (version: number) => {
      const page = live.current.pageId;
      if (page === null || version === live.current.detail?.page.version) return;
      await post(`/api/session/pages/${page}/version`, { version });
    },
    [post],
  );

  /** The selected line with a translation, or a word about choosing one. */
  const translatedLine = useCallback(() => {
    const { selectedId: id, detail: page } = live.current;
    const bubble = id === null ? null : page?.bubbles.find((b) => b.id === id) ?? null;
    if (!bubble) say('先在画布或右栏选中一句对白。');
    else if (!bubble.translation.trim()) say('这句还没有译文，写好后再定稿。');
    else return bubble;
    return null;
  }, [say]);

  const openConfirmAs = useCallback(() => {
    const bubble = translatedLine();
    const page = live.current.pageId;
    if (bubble && page !== null) setConfirmAsFor({ pageId: page, id: bubble.id, stamp: Date.now() });
  }, [translatedLine]);

  const confirmAs = useCallback(
    async (target: { pageId: number; id: number }, language: string) => {
      // The words on screen at the click (typed or saved): only those are made final, never a
      // wording that lands while the line is being saved.
      const bubble = live.current.detail?.page.id === target.pageId
        ? live.current.detail.bubbles.find((b) => b.id === target.id) : undefined;
      if (!bubble) return say('找不到这句对白，请重新选中后再试。');
      const seen = drafts.view(target.pageId, bubble).words;
      // What is typed in the line is saved first; then the request names the wording made final.
      if (!(await drafts.flushLine(target.pageId, target.id))) {
        say('这句的新译文没能保存，所以没有定稿。按提示改好后再试。', 'warn', 12000);
        return;
      }
      const result = await post(`/api/session/pages/${target.pageId}/edit`, {
        op: 'confirmAs', id: target.id, language, text: seen.translation, source: seen.source,
      });
      if (result) setConfirmAsFor(null);
      // Refused (changed elsewhere): the line is read again, and the sheet shows it as it is now.
      else if (live.current.pageId === target.pageId) void loadPage(target.pageId, target.id);
    },
    [drafts, loadPage, post, say],
  );

  // The line asked about is gone (deleted in another window, its page removed): the question goes
  // with it and the editor's keys answer again. A page still on its way to be read is waited for.
  useEffect(() => {
    if (!confirmAsFor) return;
    const pageGone = !session.pages.some((p) => p.id === confirmAsFor.pageId);
    const lineGone = detail?.page.id === confirmAsFor.pageId && !detail.bubbles.some((b) => b.id === confirmAsFor.id);
    if (!pageGone && !lineGone) return;
    setConfirmAsFor(null);
    say('要定稿的这句已经不在了（可能在别的窗口删掉了），没有定稿。', 'warn', 8000);
  }, [confirmAsFor, detail, say, session.pages]);

  /** fallback_ink: a generated lettering layer back to local lettering. */
  const localInk = useCallback(() => {
    const { selectedId: id, detail: page } = live.current;
    const bubble = id === null ? null : page?.bubbles.find((b) => b.id === id) ?? null;
    if (!bubble) return say('先在画布或右栏选中一句对白。');
    if (bubble.gen.mode !== 'generated') return say('这句没有生成字层，已在使用本地嵌字。');
    void edit('localInk', { id: bubble.id });
  }, [edit, say]);

  /** mark_page_checked: this page's dialogue was looked for by hand. */
  const markChecked = useCallback(() => {
    const page = live.current.pageId;
    if (page === null) return;
    if (wb.scan.running) return say('自动找对白正在进行，完成后再标记。');
    void post(`/api/session/pages/${page}/checked`);
  }, [post, say, wb.scan.running]);

  return {
    confirmAsFor, setConfirmAsFor, openConfirmAs, confirmAs, localInk, markChecked,
    preparing, setPreparing, openPrepare, pageOcr, setPageOcr, openPageOcr, ocrPage, addOcrLines, switchVersion,
    ocrTag, applyEdit: applyResponse, api, openId, drafts, lostWords, dropLost,
    session, pageIds, pageId, detail, selectedId, selected, lines, undo, clipboard, mode, draw, peek, original,
    zoom, menu, working, focusRequest, helpOpen, renaming, ocrResult, refindAsk, ocrLanguage, canvas, copiedText,
    translating, historyOpen, setTranslating, setHistoryOpen, openTranslation, retranslateSelected, stopTranslation,
    review, setReview, openReview, closeReview,
    exporting, setExporting, openExport, openOutput, exportFile, settleForExport,
    roleRoom, openRoles, closeRoles, retryRoles, advising, setAdvising, openAdvice, notesOpen, setNotesOpen, openNotes,
    variantFor, setVariantFor, openVariants, sizesOpen, setSizesOpen, openSizes, chapterWriting,
    effectEdit, setEffectEdit, effectsPreview, setEffectsPreview, startEffectDraw, editEffect, saveEffect, toggleEffect,
    deleteEffect, setEffectsLayer,
    setPeek, setOriginal, setZoom, setMenu, setHelpOpen, setRenaming, setOcrResult, setRefindAsk, setOcrLanguage,
    setFocusRequest, select, pick, activate, edit, post, loadPage, reloadShown, refreshState, goToPage, goToLine, stepPage, stillAt,
    stepRegion, nextDoubt, nextReview, resolveDoubt, adoptDoubt, setReviewMode, jumpTo, jumpToStatus, editTranslation, focusCanvas, setMode, toggleMode,
    startDraw, drawShape, cancelDraw, startSplit, startMerge, strokeDone, confirmSplit, pickMerge, confirmMerge,
    deleteSelected, reshape, moveRegion, resetMasks, confirmNext, confirmPage, history, copyBubble, duplicateBubble,
    pasteBubble, renamePage, orderPages, movePage, deletePage, startScan, refind, stopScan, recognize,
  };
}

/** Words typed into a line that was gone before they could be saved (see keepLost). */
export type LostWords = { key: number; words: string; page: number | null; line: number };

export type Editor = ReturnType<typeof useEditorState>;
const Context = createContext<Editor | null>(null);

export function EditorProvider({ children }: { children: ReactNode }) {
  const state = useEditorState();
  return <Context.Provider value={state}>{children}</Context.Provider>;
}

export function useEditor(): Editor {
  const value = useContext(Context);
  if (!value) throw new Error('useEditor outside provider');
  return value;
}
