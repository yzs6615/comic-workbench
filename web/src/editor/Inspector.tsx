// The right panel: 本页对白, then for the chosen line 03 対白 · 04 角色 · 05 嵌字.
// Fields save as typed (save_region), a moment after the last key, and at once on leaving the
// field, changing line or page, or Ctrl+Enter. A field being typed in is never overwritten.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Eyebrow } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { api, ApiError } from '../lib/api';
import { registerPending } from '../lib/pending';
import type { BubbleData, FontMenu, StatusKey } from '../lib/types';
import { STATUS_HINTS, STATUS_LABELS, STATUS_ORDER } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { MenuButton, type MenuEntry } from './Menu';

type Field = 'source' | 'translation' | 'speaker' | 'listener';
const SAVE_DELAY = 320;

type Job = { id: number; page: number; fields: Partial<Record<Field, string>> };
/** A save of this line the server refused; ``theirs`` when it was because the line changed elsewhere. */
export type Refusal = { id: number; theirs: Partial<Record<Field, string>> | null };
const FIELDS: Field[] = ['source', 'translation', 'speaker', 'listener'];

/** The fields being typed, saved a moment after the last key.
 *  Each save names the text it replaces (what this page last knew the line to hold), so a line
 *  changed meanwhile in another window is never overwritten: the save is refused and both versions
 *  are shown, for the user to choose. A refused save keeps the typed text in its field (``held``).
 *  It is sent again only when the user acts — types on, presses Ctrl+Enter, chooses 保留我的 or
 *  重试保存 — never by itself, and leaving the line or the chapter waits for it. */
function useDrafts(bubble: BubbleData | null) {
  const ed = useEditor();
  // The editor changes with every reply: read it through a ref, so the save functions below stay
  // the same functions and a re-render never starts a save by itself.
  const edRef = useRef(ed);
  edRef.current = ed;
  const [draft, setDraft] = useState<Record<Field, string>>({ source: '', translation: '', speaker: '', listener: '' });
  const [refusal, setRefusalState] = useState<Refusal | null>(null);
  const refusalRef = useRef<Refusal | null>(null);
  const setRefusal = useCallback((next: Refusal | null) => {
    refusalRef.current = next;
    setRefusalState(next);
  }, []);
  const pending = useRef<Job | null>(null);
  const held = useRef<Job | null>(null);       // refused by the server, still on screen
  // What the server holds for each line, as far as this page knows: what each save replaces.
  const known = useRef(new Map<number, Record<Field, string>>());
  const inFlight = useRef<Promise<boolean>>(Promise.resolve(true));
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const focused = useRef<Field | null>(null);
  const shownId = useRef<number | null>(null);

  const keep = useCallback((job: Job) => {
    // Refused: keep it typed, together with anything typed since.
    const newer = pending.current;
    if (newer && newer.id === job.id) newer.fields = { ...job.fields, ...newer.fields };
    held.current = newer && newer.id === job.id ? newer : job;
  }, []);

  const send = useCallback((job: Job): Promise<boolean> => {
    const run = inFlight.current.then(async () => {
      // A line whose change elsewhere is still to be settled is not sent again over it.
      if (refusalRef.current?.id === job.id && refusalRef.current.theirs) {
        keep(job);
        return false;
      }
      const base = known.current.get(job.id);
      const expect = base ? Object.fromEntries(Object.keys(job.fields).map((f) => [f, base[f as Field]])) : undefined;
      let theirs: Refusal['theirs'] = null;
      const response = await edRef.current.edit('update', { id: job.id, fields: job.fields, expect }, {
        select: false,
        pageId: job.page,
        onError: (error) => {
          if (!(error instanceof ApiError) || !error.conflict) return false;
          theirs = error.conflict as Refusal['theirs'];
          return true;
        },
      });
      if (response) {
        if (base) Object.assign(base, job.fields);
        if (held.current?.id === job.id) held.current = null;
        if (refusalRef.current?.id === job.id) setRefusal(null);
        return true;
      }
      keep(job);
      setRefusal({ id: job.id, theirs });
      return false;
    });
    inFlight.current = run;
    return run;
  }, [keep, setRefusal]);

  /** Save what is typed now, and wait for the saves on their way: false while a refused one stands. */
  const flush = useCallback((): Promise<boolean> => {
    clearTimeout(timer.current);
    const job = pending.current;
    pending.current = null;
    if (!job || !Object.keys(job.fields).length) return inFlight.current.then((ok) => ok && held.current === null);
    return send(job);
  }, [send]);

  /** Asked for (Ctrl+Enter, 重试保存): a refused change is sent once more as it is. */
  const retry = useCallback((): Promise<boolean> => {
    if (!pending.current && held.current) pending.current = held.current;
    return flush();
  }, [flush]);

  /** 保留我的: the line changed elsewhere; save the typed text over it, knowingly. */
  const keepMine = useCallback(() => {
    const current = refusalRef.current;
    if (!current?.theirs) return Promise.resolve(false);
    const base = known.current.get(current.id);
    if (base) Object.assign(base, current.theirs);
    setRefusal(null);
    return retry();
  }, [retry, setRefusal]);

  /** 改用这一版: drop what was typed in the fields changed elsewhere and show their text. */
  const takeTheirs = useCallback(() => {
    const current = refusalRef.current;
    if (!current?.theirs) return;
    const theirs = current.theirs;
    const base = known.current.get(current.id);
    if (base) Object.assign(base, theirs);
    setRefusal(null);
    const rest = (job: Job | null) => {
      if (!job || job.id !== current.id) return job;
      const fields = Object.fromEntries(Object.entries(job.fields).filter(([f]) => !(f in theirs)));
      return Object.keys(fields).length ? { ...job, fields } : null;
    };
    held.current = rest(held.current);
    pending.current = rest(pending.current);
    if (shownId.current === current.id) setDraft((d) => ({ ...d, ...theirs }));
    if (held.current) void retry();
  }, [retry, setRefusal]);

  // Take in the server's values for every field not being typed in; a field typed in keeps what
  // the page last knew, so its save is checked against that.
  useEffect(() => {
    if (!bubble) {
      shownId.current = null;
      setDraft({ source: '', translation: '', speaker: '', listener: '' });
      return;
    }
    const next = { source: bubble.source, translation: bubble.translation, speaker: bubble.speaker, listener: bubble.listener };
    const typed = (f: Field) =>
      (pending.current?.id === bubble.id && f in pending.current.fields) || (held.current?.id === bubble.id && f in held.current.fields);
    const fresh = shownId.current !== bubble.id;
    const base = known.current.get(bubble.id);
    if (!base) known.current.set(bubble.id, { ...next });
    else FIELDS.forEach((f) => {
      if (!typed(f) && (fresh || focused.current !== f)) base[f] = next[f];
    });
    if (fresh) {
      shownId.current = bubble.id;
      const kept = held.current?.id === bubble.id ? held.current.fields : {};
      setDraft({ ...next, ...kept });
      return;
    }
    setDraft((old) => {
      const merged = { ...old };
      FIELDS.forEach((f) => {
        if (focused.current !== f && !typed(f)) merged[f] = next[f];
      });
      return merged;
    });
  }, [bubble]);

  // Leaving the line or the page saves what was typed (only then: not on every re-render).
  useEffect(() => () => void flush(), [bubble?.id, flush]);

  // Leaving the chapter or closing the window waits for these fields; the page going away sends
  // what is still waiting for its typing delay in a request that outlives the page.
  useEffect(() => registerPending({
    flush,
    retry,
    dirty: () => held.current !== null,
    discard: () => {
      clearTimeout(timer.current);
      pending.current = null;
      held.current = null;
      setRefusal(null);
    },
    beacon: () => {
      const job = pending.current;
      if (!job || !Object.keys(job.fields).length) return;
      clearTimeout(timer.current);
      pending.current = null;
      const base = known.current.get(job.id);
      const expect = base ? Object.fromEntries(Object.keys(job.fields).map((f) => [f, base[f as Field]])) : undefined;
      void edRef.current.api('POST', `/api/session/pages/${job.page}/edit`, { op: 'update', id: job.id, fields: job.fields, expect },
        { keepalive: true }).catch(() => undefined);
    },
  }), [flush, retry, setRefusal]);

  const change = (field: Field, value: string) => {
    if (!bubble || ed.pageId === null) return;
    setDraft((d) => ({ ...d, [field]: value }));
    if (pending.current && pending.current.id !== bubble.id) void flush();
    const base = pending.current ?? (held.current?.id === bubble.id ? held.current : null);
    pending.current = { id: bubble.id, page: ed.pageId, fields: { ...(base?.fields ?? {}), [field]: value } };
    clearTimeout(timer.current);
    // Names are kept as typed and saved on leaving the field (finish_role_input).
    if (field === 'source' || field === 'translation') timer.current = setTimeout(() => void flush(), SAVE_DELAY);
  };

  // While a translation runs the desktop window greyed itself out; here the fields only read.
  const locked = useWorkbench().translate.running;
  const bind = (field: Field) => ({
    value: draft[field],
    readOnly: locked,
    title: locked ? '正在翻译，完成或停止后再修改。' : undefined,
    onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => change(field, event.target.value),
    onFocus: () => {
      focused.current = field;
    },
    onBlur: () => {
      focused.current = null;
      void flush();
    },
  });

  const shownRefusal = refusal && bubble && refusal.id === bubble.id ? refusal : null;
  return { draft, bind, flush, retry, refusal: shownRefusal, keepMine, takeTheirs };
}

/** Field keys: Ctrl+Enter confirms and moves on, Alt+↓/↑ changes line, Esc returns to the canvas.
 *  A refused save stops both: the line stays, with the typed text and the cursor in place.
 *  Ctrl+Enter is also the way to try a refused save again (once per press). */
function useFieldKeys(flush: () => Promise<boolean>, retry: () => Promise<boolean>, text?: () => string) {
  const ed = useEditor();
  return (event: React.KeyboardEvent) => {
    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault();
      event.stopPropagation();
      void ed.confirmNext(retry, text?.());
    } else if (event.altKey && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      event.preventDefault();
      event.stopPropagation();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      void flush().then((ok) => {
        if (ok) ed.stepRegion(step, true);
        else ed.setFocusRequest({ field: 'translation', stamp: Date.now() });
      });
    } else if (event.key === 'Escape' && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      event.stopPropagation();
      void flush();
      ed.focusCanvas();
    }
  };
}

const FIELD_NAMES: Record<Field, string> = { source: '原文', translation: '译文', speaker: '说话人', listener: '听话人' };

/** The line changed elsewhere while it was being typed here: both versions, and the choice. */
function ConflictNote({ theirs, onKeepMine, onTakeTheirs }: {
  theirs: Partial<Record<Field, string>>;
  onKeepMine: () => void;
  onTakeTheirs: () => void;
}) {
  const fields = FIELDS.filter((f) => f in theirs);
  return (
    <div className="conflict-note" role="alert">
      <div className="conflict-words">
        <p className="conflict-text">这句在别处改过了。你输入的还在框里，没有保存。</p>
        {fields.map((f) => (
          <p key={f} className="conflict-theirs">
            <span>别处的{FIELD_NAMES[f]}</span>
            {theirs[f] ? `「${theirs[f]}」` : '（空）'}
          </p>
        ))}
      </div>
      <div className="conflict-actions">
        <button type="button" className="btn btn-sm btn-primary" title="用你输入的内容覆盖别处的修改" onClick={onKeepMine}>保留我的</button>
        <button type="button" className="btn btn-sm btn-quiet" title="放弃你在这些栏里的输入，改用别处的版本" onClick={onTakeTheirs}>改用这一版</button>
      </div>
    </div>
  );
}

function oneLine(text: string) {
  return text.split(/\s+/).filter(Boolean).join(' ');
}

export function Inspector() {
  const ed = useEditor();
  const wb = useWorkbench();
  const { detail, selected } = ed;
  const listRef = useRef<HTMLOListElement>(null);
  const doubts = useMemo(() => new Set(ed.lines.doubts.map(([, b]) => b)), [ed.lines.doubts]);
  const batchIds = wb.translate.running ? wb.translate.batchIds : undefined;
  const inBatch = useMemo(() => new Set(batchIds ?? []), [batchIds]);
  const received = wb.translate.received ?? 0;
  const arrived = useMemo(() => new Set((batchIds ?? []).slice(0, received)), [batchIds, received]);

  useEffect(() => {
    if (ed.selectedId === null) return;
    listRef.current?.querySelector(`[data-id="${ed.selectedId}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [ed.selectedId, selected !== null]);

  const bubbles = detail?.bubbles ?? [];
  const onListKey = (event: React.KeyboardEvent) => {
    const index = bubbles.findIndex((b) => b.id === ed.selectedId);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const next = bubbles[Math.min(bubbles.length - 1, Math.max(0, index + (event.key === 'ArrowDown' ? 1 : -1)))];
      if (next) {
        ed.select(next.id);
        ed.canvas.current?.reveal(next.id);
      }
    } else if (event.key === 'Enter' && ed.selectedId !== null) {
      ed.editTranslation();
    } else {
      return;
    }
    event.preventDefault();
  };

  return (
    <aside className="insp" aria-label="对白">
      <header className="insp-head">
        <Eyebrow no="02" zh="本頁對白" en="DIALOGUE" />
        <span className="insp-count num">{String(bubbles.length).padStart(2, '0')}</span>
      </header>
      {detail && bubbles.length > 0 && (
        <div className="insp-legend" role="group" aria-label="本页状态">
          {STATUS_ORDER.filter((key) => detail.counts[key].length).map((key: StatusKey) => (
            <button
              key={key}
              type="button"
              className="chip"
              data-status={key}
              title={`${STATUS_HINTS[key]}\n点按跳到本页下一处。`}
              onClick={() => ed.jumpToStatus(key)}
            >
              <i />
              {STATUS_LABELS[key]}
              <span className="num">{detail.counts[key].length}</span>
            </button>
          ))}
        </div>
      )}
      <ol
        ref={listRef}
        className={`insp-list ${selected ? 'compact' : ''}`}
        role="listbox"
        aria-label="当前页对白，按回车编辑译文"
        tabIndex={bubbles.length ? 0 : -1}
        onKeyDown={onListKey}
      >
        {bubbles.map((b) => {
          const mark = inBatch.has(b.id)
            ? arrived.has(b.id) ? '已收到' : '翻译中'
            : doubts.has(b.id) ? '原文疑点' : b.beside ? '画面字' : b.sourceOrigin === 'ocr' && !b.translation ? '自动识别' : '';
          return (
            <li
              key={b.id}
              data-id={b.id}
              role="option"
              aria-selected={b.id === ed.selectedId}
              className="ln"
              title={`${b.source}\n${b.translation}`.trim()}
              onClick={() => {
                ed.select(b.id);
                ed.canvas.current?.reveal(b.id);
              }}
              onDoubleClick={() => ed.activate(b.id)}
            >
              <span className="ln-dot" data-status={b.status} />
              <span className="ln-no num">{String(b.index).padStart(2, '0')}</span>
              <span className="ln-text">
                <span className={`ln-src ${b.source.trim() ? '' : 'faint'}`}>{oneLine(b.source) || '（还没有原文）'}</span>
                <span className={`ln-tr ${b.translation.trim() ? '' : 'faint'}`}>{oneLine(b.translation) || '未翻译'}</span>
              </span>
              {mark && <span className={`ln-mark ${mark === '原文疑点' ? 'flag' : mark === '翻译中' || mark === '已收到' ? 'live' : ''}`}>{mark}</span>}
            </li>
          );
        })}
        {!bubbles.length && detail && (
          <li className="insp-empty" role="presentation">
            {wb.scan.running && wb.scan.pageId === detail.page.id ? '正在找这一页的对白…' : '这一页还没有对白。按 N 圈选一处，或让程序自动找对白。'}
          </li>
        )}
      </ol>
      {selected ? (
        <Fields key={`${ed.pageId}:${selected.id}`} bubble={selected} />
      ) : (
        <p className="insp-hint">
          单击画布上的对白开始编辑 · <kbd>N</kbd> 圈选 · <kbd>[</kbd> <kbd>]</kbd> 换句
        </p>
      )}
    </aside>
  );
}

function Section({
  no,
  zh,
  en,
  summary,
  open,
  onToggle,
  children,
  warn,
}: {
  no: string;
  zh: string;
  en: string;
  summary?: string;
  open?: boolean;
  onToggle?: (open: boolean) => void;
  children: ReactNode;
  warn?: boolean;
}) {
  const foldable = onToggle !== undefined;
  const shown = !foldable || open;
  return (
    <section className={`insp-sec ${shown ? 'open' : ''}`}>
      {foldable ? (
        <button type="button" className="sec-head" aria-expanded={shown} onClick={() => onToggle(!open)}>
          <Eyebrow no={no} zh={zh} en={en} />
          {!shown && summary && <span className={`sec-summary ${warn ? 'warn' : ''}`}>{summary}</span>}
          <Icon name={shown ? 'chevronDown' : 'chevronRight'} size={12} className="sec-caret" />
        </button>
      ) : (
        <div className="sec-head">
          <Eyebrow no={no} zh={zh} en={en} />
        </div>
      )}
      {shown && <div className="sec-body">{children}</div>}
    </section>
  );
}

function Fields({ bubble }: { bubble: BubbleData }) {
  const ed = useEditor();
  const wb = useWorkbench();
  const { draft, bind, flush, retry, refusal, keepMine, takeTheirs } = useDrafts(bubble);
  // The chapter's one recommended step is exporting (只看异常 / 全按建议 need no line made final):
  // making lines final here is then optional, so this button is not a second red one.
  const exportReady = ed.session.workflow.task.action === 'export' && !wb.translate.running;
  const keys = useFieldKeys(flush, retry, () => draft.translation);
  const sourceRef = useRef<HTMLTextAreaElement>(null);
  const translationRef = useRef<HTMLTextAreaElement>(null);

  // Focus requests: double-click, Enter, Ctrl+Enter onto the next line, the practice start.
  useEffect(() => {
    const request = ed.focusRequest;
    if (!request) return;
    const el = request.field === 'source' ? sourceRef.current : translationRef.current;
    if (!el) return;
    el.focus({ preventScroll: false });
    const end = el.value.length;
    el.setSelectionRange(end, end);
    ed.setFocusRequest(null);
  }, [ed, ed.focusRequest]);

  const sourceLabel = bubble.sourceOrigin === 'ocr' ? '原文 · 自动识别（请核对）' : bubble.source ? '原文 · 手动' : '原文';
  const translationLabel = ['译文', bubble.stateLabel, bubble.languageName].filter(Boolean).join(' · ');
  const human = bubble.state === 'manual' || bubble.state === 'confirmed';
  const hasText = Boolean(draft.translation.trim());

  return (
    <div className="insp-fields" onKeyDown={keys}>
      <Section no="03" zh="對白" en="LINE">
        <div className="field-head">
          <label htmlFor="f-source">{sourceLabel}</label>
          <button type="button" className="link" onClick={() => void flush().then(() => ed.recognize())} title="重新识别这处对白的原文">
            <Icon name="scan" size={12} />
            识别选区…
          </button>
        </div>
        <textarea
          id="f-source"
          ref={sourceRef}
          className="field"
          rows={2}
          placeholder="输入原对白"
          spellCheck={false}
          {...bind('source')}
        />
        {bubble.check && (
          <div className="doubt" role="note">
            <div className="doubt-words">
              <p className="doubt-text">
                疑似认错　「{bubble.check.quote}」→「{bubble.check.fix}」
              </p>
              {(bubble.check.quoteMeaning || bubble.check.fixMeaning) && (
                <dl className="doubt-meanings">
                  {bubble.check.quoteMeaning && (
                    <><dt>按「{bubble.check.quote}」</dt><dd>{bubble.check.quoteMeaning}</dd></>
                  )}
                  {bubble.check.fixMeaning && (
                    <><dt>按「{bubble.check.fix}」</dt><dd>{bubble.check.fixMeaning}</dd></>
                  )}
                </dl>
              )}
              {bubble.check.reason && <p className="doubt-reason">{bubble.check.reason}</p>}
            </div>
            <div className="doubt-actions">
              <button
                type="button"
                className="btn btn-sm btn-primary"
                title="按建议改正原文，译文保持不变"
                onClick={() => void flush().then(() => ed.resolveDoubt('adoptCheck', bubble.id))}
              >
                采用
              </button>
              <button
                type="button"
                className="btn btn-sm btn-quiet"
                title="原文没认错，保持不变；这句原文以后不再提示疑点"
                onClick={() => void ed.resolveDoubt('dismissCheck', bubble.id)}
              >
                忽略
              </button>
            </div>
          </div>
        )}
        <div className="field-head">
          <label htmlFor="f-translation">{translationLabel}</label>
          <EmphasisMenu bubble={bubble} field={translationRef} flush={flush} text={draft.translation} />
        </div>
        <EmphasisField bubble={bubble} text={draft.translation}>
          <textarea
            id="f-translation"
            ref={translationRef}
            className="field"
            rows={3}
            placeholder="输入译文 · Ctrl+Enter 定稿并跳到下一句 · Esc 回到画布"
            spellCheck={false}
            {...bind('translation')}
          />
        </EmphasisField>
        {refusal?.theirs && <ConflictNote theirs={refusal.theirs} onKeepMine={() => void keepMine()} onTakeTheirs={takeTheirs} />}
        {bubble.beside && (
          <div className="pun-note" role="note">
            <span className="pun-note-label">画面字</span>
            <div className="pun-note-body">
              <p className="pun-note-text">画面上原有的字（标题、招牌、衣服上的印字），原图保持不动，译文用小字排在旁边的框里。在画布上拖动译文可以挪位置。</p>
            </div>
          </div>
        )}
        {bubble.punNote && (
          <div className="pun-note" role="note" title="模型对这句里的梗的说明：原文字面意思、笑点在哪、译文怎么处理">
            <span className="pun-note-label">梗</span>
            <div className="pun-note-body">
              <p className="pun-note-text">{bubble.punNote}</p>
              {bubble.readerNote && <p className="pun-note-reader">译注　{bubble.readerNote}</p>}
              <button
                type="button"
                className="pun-note-out"
                title="把译注用小字印在离这句最近的空白处：先找画框外，放不下再找画面里的空白（拟声词图层，可移动、改字、删除）"
                onClick={() => void ed.edit('noteOut', { id: bubble.id })}
              >
                放到框外
              </button>
            </div>
          </div>
        )}
        <div className="line-actions">
          <button
            type="button"
            className="btn btn-sm btn-quiet"
            disabled={human || !draft.source.trim() || wb.translate.running}
            title={human ? '人工写的或已定稿的译文不会被重译；要重译请先清空译文。'
              : draft.source.trim() ? '沿用上次的翻译方式。已配置 API 时会直接发送这句及相关上下文，服务商可能收费。' : '这句还没有原文'}
            onClick={() => void flush().then(() => ed.retranslateSelected(bubble.id))}
          >
            {hasText ? '重译这句' : '翻译这句'}
          </button>
          <span className="grow" />
          <button
            type="button"
            className={`btn btn-sm ${exportReady ? 'btn-quiet' : 'btn-primary'}`}
            title={'把这句标为定稿，并跳到下一处还没定稿的对白（Ctrl+Enter）\n只换句不定稿：Alt+↓ / Alt+↑　回到画布：Esc'}
            onClick={() => void ed.confirmNext(retry, draft.translation)}
          >
            {bubble.state === 'confirmed' ? '已定稿 · 下一句' : '定稿 · 下一句'}
            <span className="kbd">Ctrl Enter</span>
          </button>
        </div>
        {exportReady && bubble.state !== 'confirmed' && (
          <p className="line-why" role="note">
            没有发现异常，整章可以直接导出（画布下方的「{ed.session.workflow.task.button}」）。想逐句把关，也可以在这里定稿每一句。
          </p>
        )}
      </Section>

      <Section
        no="04"
        zh="角色"
        en="ROLES"
        open={wb.prefs.foldRoles}
        onToggle={(open) => void wb.savePrefs({ foldRoles: open })}
        summary={draft.speaker || draft.listener ? `${draft.speaker || '？'} → ${draft.listener || '？'}` : '未填写'}
      >
        <div className="roles">
          {(['speaker', 'listener'] as const).map((name) => (
            <label key={name} className="role">
              <span className="field-label">{name === 'speaker' ? '说话人' : '听话人'}</span>
              <input className="field" list="cw-names" placeholder="角色名" {...bind(name)} />
            </label>
          ))}
        </div>
        <div className="sec-foot">
          <button type="button" className="link" disabled={wb.translate.running}
            title="对照本页原图，逐句核对说话人与听话人；可请视觉模型或 WorkBuddy 给出建议。"
            onClick={() => void flush().then(() => ed.openRoles())}>
            <Icon name="eye" size={12} />
            看图校对…
          </button>
          <button type="button" className="link" disabled={!bubble.hasAdvice}
            title={bubble.hasAdvice ? '查看这句的模型回复，选择要采纳的字段。' : '这句当前没有对应的角色与字体建议。'}
            onClick={() => void flush().then(() => ed.openAdvice(bubble.id))}>
            角色与字体建议…
          </button>
        </div>
      </Section>

      <Lettering bubble={bubble} flush={flush} />

      <div className="insp-foot">
        <RegionMenu bubble={bubble} />
        <span className="grow" />
        <DeleteButton bubble={bubble} />
      </div>
    </div>
  );
}

/** Underlines the emphasised words under the transparent textarea (the editor's ExtraSelections). */
function EmphasisField({ bubble, text, children }: { bubble: BubbleData; text: string; children: ReactNode }) {
  const mirror = useRef<HTMLDivElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const spans = text === bubble.translation ? bubble.emphasis : [];
  useLayoutEffect(() => {
    const area = wrap.current?.querySelector('textarea');
    if (!area || !mirror.current) return;
    const sync = () => {
      if (mirror.current) mirror.current.scrollTop = area.scrollTop;
    };
    area.addEventListener('scroll', sync);
    sync();
    return () => area.removeEventListener('scroll', sync);
  });
  const parts: ReactNode[] = [];
  let at = 0;
  spans.forEach(([start, end], i) => {
    if (start > at) parts.push(text.slice(at, start));
    parts.push(<u key={i}>{text.slice(start, end)}</u>);
    at = end;
  });
  parts.push(`${text.slice(at)}​`);
  return (
    <div ref={wrap} className="emph-field">
      <div ref={mirror} className="field emph-mirror" aria-hidden="true">{parts}</div>
      {children}
    </div>
  );
}

function EmphasisMenu({
  bubble,
  field,
  flush,
  text,
}: {
  bubble: BubbleData;
  field: React.RefObject<HTMLTextAreaElement | null>;
  flush: () => Promise<boolean>;
  text: string;
}) {
  const ed = useEditor();
  const count = bubble.emphasis.length;
  const selection = () => {
    const el = field.current;
    if (!el || el.selectionStart === el.selectionEnd) return null;
    return [el.selectionStart, el.selectionEnd] as [number, number];
  };
  const save = (spans: [number, number][] | null) => void flush().then(() => ed.edit('emphasis', { id: bubble.id, spans }, { select: false }));
  const editSpans = (operation: 'add' | 'remove') => {
    const picked = selection();
    if (!picked) return;
    let [start, end] = picked;
    const spans: [number, number][] = [];
    for (const [left, right] of bubble.emphasis) {
      if (right <= start || end <= left) spans.push([left, right]);
      else if (operation === 'add') {
        start = Math.min(start, left);
        end = Math.max(end, right);
      } else {
        if (left < start) spans.push([left, start]);
        if (right > end) spans.push([end, right]);
      }
    }
    if (operation === 'add') spans.push([start, end]);
    save(spans.filter(([a, b]) => text.slice(a, b).trim()).sort((a, b) => a[0] - b[0]));
  };
  const entries = (): MenuEntry[] => {
    const picked = selection();
    return [
      { label: '加粗选中文字', disabled: !picked, onSelect: () => editSpans('add') },
      {
        label: '取消选中文字的加粗',
        disabled: !(picked && bubble.emphasis.some(([a, b]) => a < picked[1] && b > picked[0])),
        onSelect: () => editSpans('remove'),
      },
      { label: '整句取消局部强调', disabled: !(count || bubble.emphasisSource !== 'manual'), onSelect: () => save([]) },
      'sep',
      { label: '下次翻译允许模型选择强调词', disabled: bubble.emphasisSource !== 'manual', onSelect: () => save(null) },
    ];
  };
  return (
    <MenuButton
      label="句内强调"
      className="link"
      entries={entries}
      disabled={!text.trim() || text !== bubble.translation}
      title="在译文中选中文字，可加粗或取消所选部分。下划线标出当前强调词。"
    >
      句内强调{count ? ` · ${count}` : ''}
      <Icon name="chevronDown" size={11} />
    </MenuButton>
  );
}

let fontCache: Promise<FontMenu> | null = null;
function useFonts() {
  const [fonts, setFonts] = useState<FontMenu | null>(null);
  useEffect(() => {
    fontCache ??= api<FontMenu>('GET', '/api/fonts');
    let alive = true;
    fontCache.then((f) => alive && setFonts(f)).catch(() => (fontCache = null));
    return () => {
      alive = false;
    };
  }, []);
  return fonts;
}

function fitMessage(bubble: BubbleData) {
  let message = '';
  if (bubble.gen.mode === 'generated') message = '生成字层';
  else if (bubble.translation.trim()) {
    const fit = bubble.fit;
    if (!fit || !fit.complete) message = '译文未能完整排入。可扩大排版区或缩短译文。';
    else {
      const lines = `${fit.lines} ${fit.columns ? '列' : '行'}`;
      message = fit.pixels < bubble.font.size ? `实际 ${fit.pixels} px · ${lines}（设定 ${bubble.font.size} px）` : `实际 ${fit.pixels} px · ${lines}`;
      if (bubble.writing === 'vertical' && !fit.columns) message += '\n气泡太扁，竖排每列不到三个字，暂按横排。';
    }
  }
  if (bubble.gen.mode) {
    const prefix = bubble.gen.mode === 'local' ? '第四档 · 本地嵌字' : '第四档';
    message = [prefix, message, bubble.gen.model].filter(Boolean).join(' · ');
    if (bubble.gen.note) message += `\n${bubble.gen.note}`;
  }
  return message;
}

function Lettering({ bubble, flush }: { bubble: BubbleData; flush: () => Promise<boolean> }) {
  const ed = useEditor();
  const wb = useWorkbench();
  const fonts = useFonts();
  const [size, setSize] = useState(String(bubble.font.size));
  const sizeTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  // The size step waiting for its short delay: its line and page are fixed when it is made, and it
  // leaves at once if the line, the page or the chapter is left first.
  const sizeSave = useRef<{ page: number; id: number; size: number } | null>(null);
  const edRef = useRef(ed);   // through a ref: a re-render never sends the step early
  edRef.current = ed;
  useEffect(() => setSize(String(bubble.font.size)), [bubble.font.size]);
  const sendSize = useCallback(() => {
    clearTimeout(sizeTimer.current);
    const job = sizeSave.current;
    sizeSave.current = null;
    if (!job) return Promise.resolve(true);
    return edRef.current.edit('update', { id: job.id, fields: { fontSize: job.size } }, { select: false, pageId: job.page })
      .then((response) => Boolean(response));
  }, []);
  useEffect(() => () => void sendSize(), [bubble.id, sendSize]);
  useEffect(() => registerPending({
    flush: sendSize,
    dirty: () => false,
    beacon: () => {
      const job = sizeSave.current;
      if (!job) return;
      clearTimeout(sizeTimer.current);
      sizeSave.current = null;
      void edRef.current.api('POST', `/api/session/pages/${job.page}/edit`, { op: 'update', id: job.id, fields: { fontSize: job.size } },
        { keepalive: true }).catch(() => undefined);
    },
  }), [sendSize]);
  const status = fitMessage(bubble);
  const overflow = status.includes('未能完整排入');
  const summary = overflow ? '排不下 · 缩短译文或扩大排版区' : [bubble.font.label || bubble.font.family, status.split('\n')[0] || `${bubble.font.size} px`].filter(Boolean).join(' · ');

  const save = (fields: Record<string, unknown>) =>
    void ed.edit('update', { id: bubble.id, fields }, { select: false, pageId: ed.pageId ?? undefined });
  const commitSize = (value: number) => {
    clearTimeout(sizeTimer.current);
    const n = Math.round(value);
    if (!Number.isFinite(n) || n < 1 || n > 1000) {
      sizeSave.current = null;
      setSize(String(bubble.font.size));
      return;
    }
    setSize(String(n));
    if (n === bubble.font.size || ed.pageId === null) {
      sizeSave.current = null;
      return;
    }
    sizeSave.current = { page: ed.pageId, id: bubble.id, size: n };
    sizeTimer.current = setTimeout(() => void sendSize(), 180);
  };

  return (
    <Section
      no="05"
      zh="嵌字"
      en="LETTERING"
      open={wb.prefs.foldLettering}
      onToggle={(open) => void wb.savePrefs({ foldLettering: open })}
      summary={summary}
      warn={overflow}
    >
      <span className="field-label">字体与字号（原图像素）</span>
      <div className="font-row">
        <FontPicker fonts={fonts} value={bubble.font.family} label={bubble.font.label} onPick={(family) => save({ fontFamily: family })} />
        <div className="stepper" role="group" aria-label="字号">
          <button type="button" aria-label="字号减小" onClick={() => commitSize(Number(size) - 1)}>
            −
          </button>
          <input
            className="num"
            inputMode="numeric"
            value={size}
            aria-label="字号（原图像素）"
            onChange={(event) => setSize(event.target.value.replace(/[^\d]/g, '').slice(0, 4))}
            onBlur={() => commitSize(Number(size))}
            onKeyDown={(event) => {
              if (event.key === 'Enter') commitSize(Number(size));
              else if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
                event.preventDefault();
                commitSize(Number(size) + (event.key === 'ArrowUp' ? 1 : -1));
              }
            }}
          />
          <button type="button" aria-label="字号增大" onClick={() => commitSize(Number(size) + 1)}>+</button>
        </div>
      </div>
      <div className="writing-row" role="radiogroup" aria-label="排版方向">
        <span className="field-label" title={bubble.writingManual ? '你手动定的方向；整章按原文排时不会改它。' : '跟随原文：原文竖排就竖排，横排就横排。'}>
          排版方向{bubble.writingManual ? ' · 手动' : ''}
        </span>
        <div className="writing-seg">
          <button type="button" role="radio" aria-checked={bubble.writing !== 'vertical'} onClick={() => bubble.writing === 'vertical' && save({ writing: 'horizontal' })}>
            横排
          </button>
          <button
            type="button"
            role="radio"
            aria-checked={bubble.writing === 'vertical'}
            title="从右往左、从上到下；换列尽量落在标点后。"
            onClick={() => bubble.writing !== 'vertical' && save({ writing: 'vertical' })}
          >
            竖排
          </button>
        </div>
      </div>
      <div className="switch-row">
        <InkSwitch id="f-bold" checked={bubble.font.bold} label="整句粗体" onChange={(on) => save({ fontBold: on })} />
        <label htmlFor="f-bold" title="有局部强调时，只加粗标记的文字。">整句粗体</label>
        <span className="grow" />
        <button
          type="button"
          className="link"
          disabled={bubble.font.source !== 'manual'}
          title="字体是你手动选的；允许后，下次翻译可由模型按语气选字。"
          onClick={() => void ed.edit('autoFont', { id: bubble.id }, { select: false })}
        >
          下次翻译允许自动选字
        </button>
      </div>
      {(status || bubble.translation.trim()) && (
        <div className="fit-row">
          {status && <p className={`fit ${overflow ? 'warn' : ''}`}>{status}</p>}
          <button
            type="button"
            className="btn btn-sm btn-quiet"
            disabled={!bubble.translation.trim() || wb.translate.running}
            title="完整译文与精简译文排在同一个气泡里比较。"
            onClick={() => void flush().then(() => ed.openVariants(bubble.id))}
          >
            长短译文试排…
          </button>
        </div>
      )}
    </Section>
  );
}

/** Bundled lettering fonts by language, then every system font; each name set in its own face. */
function FontPicker({
  fonts,
  value,
  label,
  onPick,
}: {
  fonts: FontMenu | null;
  value: string;
  label: string;
  onPick: (family: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!panel.current?.contains(target) && !button.current?.contains(target)) setOpen(false);
    };
    window.addEventListener('pointerdown', away, true);
    panel.current?.querySelector<HTMLInputElement>('input')?.focus();
    panel.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'center' });
    return () => window.removeEventListener('pointerdown', away, true);
  }, [open]);
  const q = query.trim().toLowerCase();
  const match = (text: string) => !q || text.toLowerCase().includes(q);
  const pick = (family: string) => {
    setOpen(false);
    setQuery('');
    if (family !== value) onPick(family);
    button.current?.focus();
  };
  return (
    <div className="font-picker">
      <button
        ref={button}
        type="button"
        className="field font-current"
        aria-haspopup="listbox"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        style={{ fontFamily: `"${value}", var(--font-sans)` }}
        title={value}
      >
        <span>{label || value}</span>
        <Icon name="chevronDown" size={11} />
      </button>
      {open && fonts && (
        <div
          ref={panel}
          className="font-panel"
          role="listbox"
          aria-label="字体"
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.stopPropagation();
              setOpen(false);
              button.current?.focus();
            }
          }}
        >
          <input className="font-search" placeholder="筛选字体" value={query} onChange={(e) => setQuery(e.target.value)} />
          <div className="font-scroll">
            {fonts.menu.map((group) => {
              const items = group.items.filter((i) => match(i.label) || match(i.family));
              if (!items.length) return null;
              return (
                <div key={group.group} className="font-group">
                  <p className="font-group-name">内置 · {group.group}</p>
                  {items.map((item) => (
                    <button
                      key={item.family + item.label}
                      type="button"
                      role="option"
                      aria-selected={item.family === value}
                      disabled={!item.available}
                      title={item.available ? item.family : `${item.family}（未安装）`}
                      style={{ fontFamily: `"${item.family}", var(--font-sans)` }}
                      onClick={() => pick(item.family)}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              );
            })}
            <div className="font-group">
              <p className="font-group-name">系统字体</p>
              {fonts.system.filter(match).map((family) => (
                <button
                  key={family}
                  type="button"
                  role="option"
                  aria-selected={family === value}
                  style={{ fontFamily: `"${family}", var(--font-sans)` }}
                  onClick={() => pick(family)}
                >
                  {family}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

/** 编辑区域: the shape tools of the selected line. */
function RegionMenu({ bubble }: { bubble: BubbleData }) {
  const ed = useEditor();
  const entries = (): MenuEntry[] => [
    { label: '重画气泡轮廓', onSelect: () => ed.drawShape('points', bubble.id) },
    { label: '画原文擦除区', onSelect: () => ed.drawShape('erase_points', bubble.id) },
    { label: '画译文排版区', onSelect: () => ed.drawShape('layout_points', bubble.id) },
    { label: '擦除与排版恢复为气泡轮廓', disabled: !bubble.erase && !bubble.layout, onSelect: ed.resetMasks },
    'sep',
    { label: '切掉多余部分（圈出要去掉的）', onSelect: () => ed.drawShape('cut', bubble.id) },
    { label: '补上一块（圈出要加进来的）', onSelect: () => ed.drawShape('add', bubble.id) },
    'sep',
    { label: '拆成两处对白…', onSelect: ed.startSplit },
    { label: '合并两处对白…', onSelect: ed.startMerge },
    { label: '阅读顺序提前一位', disabled: bubble.index <= 1, onSelect: () => ed.moveRegion(-1) },
    { label: '阅读顺序延后一位', disabled: bubble.index >= (ed.detail?.bubbles.length ?? 0), onSelect: () => ed.moveRegion(1) },
  ];
  return (
    <MenuButton label="编辑区域" entries={entries} className="btn btn-sm btn-quiet">
      <Icon name="pen" size={13} />
      编辑区域
      <Icon name="chevronDown" size={11} />
    </MenuButton>
  );
}

function DeleteButton({ bubble }: { bubble: BubbleData }) {
  const ed = useEditor();
  const [asking, setAsking] = useState(false);
  useEffect(() => setAsking(false), [bubble.id]);
  if (asking) {
    return (
      <span className="confirm-inline" role="alertdialog" aria-label="删除对白">
        删除这处对白？
        <button type="button" className="btn btn-sm btn-quiet" onClick={() => setAsking(false)}>取消</button>
        <button type="button" className="btn btn-sm btn-danger" autoFocus onClick={() => void ed.deleteSelected(bubble.id)}>删除</button>
      </span>
    );
  }
  return (
    <button type="button" className="btn btn-sm btn-quiet danger-text" title="删除这处对白（Delete 键直接删除，Ctrl+Z 撤回）" onClick={() => setAsking(true)}>
      <Icon name="trash" size={13} />
      删除选中区域
    </button>
  );
}
