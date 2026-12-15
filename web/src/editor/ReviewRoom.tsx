// 整章校对与跨页回改 (chapter_review.ReviewDialog) as a proof-reading room over the editor:
// the chapter's lines as a stroke checklist, 原图 / 译图 side by side (or 铺垫 / 揭晓 for a
// foreshadowing pair), and the dialog's folded link and phrase-memory settings. Every word the
// dialog said is said here; every save goes through review_data on the server.
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Eyebrow } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { LeafTabs } from '../components/LeafTabs';
import { PaperFold } from '../components/PaperFold';
import { ApiError, assetUrl } from '../lib/api';
import { comboOf, keyedLast } from '../lib/hotkeys';
import { useUnsaved } from '../lib/pending';
import type { PageDetail, Point, ReviewData, ReviewDraft, ReviewLine } from '../lib/types';
import { Layer } from './Canvas';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { bounds, pathData } from './geometry';

const FILTERS = ['优先处理', '全部对白', '跨页关联', '前章建议', '已记住的译法'];
const SCOPES = ['仅改当前对白', '记住双方称呼', '整部作品通用'] as const;
const SINGLE = 'single';
const HIDDEN = 'hidden';

interface Form {
  choice: string; // SINGLE, HIDDEN (keep a link whose reveal is gone) or the partner's id
  main: string; // the line's translation (right pane alone, left pane in a pair)
  other: string; // the partner's translation
  secret: string;
  scope: 0 | 1 | 2;
  phrase: string;
  wording: string;
}

interface View {
  scale: number;
  x: number;
  y: number;
}

const same = (a: Form, b: Form) => JSON.stringify(a) === JSON.stringify(b);
/** 优先处理 puts the gravest checks first; the order then holds while the room is open, so a line
 *  finished here stays in its place, struck through, instead of jumping to the end. */
const ranked = (data: ReviewData, filter: number) =>
  (filter === 0 ? [...data.lines].sort((a, b) => a.rank - b.rank) : data.lines).map((l) => l.id);
const excerpt = (line: ReviewLine) => (line.target.trim() || line.source).split(/\s+/).join(' ');
const partnerOf = (choice: string) => (choice === SINGLE || choice === HIDDEN ? null : Number(choice));

/** The tone of an issue, in the six status colours of the canvas. */
function tone(issue: string): string {
  if (issue.startsWith('铺垫出现谜底')) return 'doubt';
  if (issue === '漏译' || issue === '原文缺失') return 'todo';
  if (issue.startsWith('排不下') || issue.startsWith('字小')) return 'overflow';
  if (issue === '机器稿待定稿' || issue === '有前章建议') return 'machine';
  return 'check';
}

function formOf(line: ReviewLine, lines: Map<number, ReviewLine>): Form {
  const pair = line.pair;
  const partner = pair && !pair.hidden ? lines.get(pair.reveal) ?? null : null;
  const rule = line.rule;
  return {
    choice: pair?.hidden ? HIDDEN : partner ? String(partner.id) : SINGLE,
    main: line.target,
    other: partner?.target ?? '',
    secret: pair?.secret ?? '',
    scope: rule ? (rule.byRole ? 1 : 2) : 0,
    phrase: rule?.phrase ?? '',
    wording: rule?.wording ?? '',
  };
}

export function ReviewRoom() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const opened = ed.review!;
  const [data, setData] = useState<ReviewData>(opened.data);
  const [filter, setFilterState] = useState(0);
  const [order, setOrder] = useState<number[]>(() => ranked(opened.data, 0));
  const [query, setQuery] = useState('');
  const [current, setCurrent] = useState<number | null>(null);
  const [anchor, setAnchor] = useState<ReviewLine | null>(null); // the line as loaded (its save base)
  const [partner, setPartner] = useState<ReviewLine | null>(null);
  const [form, setFormState] = useState<Form | null>(null);
  const [baseline, setBaseline] = useState<Form | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [ask, setAsk] = useState<{ go: () => void } | null>(null);
  const [saving, setSaving] = useState(false);
  const [instant, setInstant] = useState(false);
  const [folds, setFolds] = useState({ link: false, memory: false });
  const [pages, setPages] = useState<Record<number, PageDetail>>({});
  const [shared, setShared] = useState<View | null>(null);
  const [own, setOwn] = useState<[View | null, View | null]>([null, null]);
  const saved = useRef(false);
  const mainRef = useRef<HTMLTextAreaElement>(null);
  const otherRef = useRef<HTMLTextAreaElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const focusMain = useRef(true); // the translation field takes the keyboard once its line is up

  const lines = useMemo(() => new Map(data.lines.map((l) => [l.id, l])), [data]);

  // filter_list: the chosen filter and search over the held order.
  const rows = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const list = order.map((id) => lines.get(id)).filter((line): line is ReviewLine => Boolean(line));
    return list.filter((line) => {
      if (filter === 2 && !line.pair) return false;
      if (filter === 3 && !line.hints.length) return false;
      if (filter === 4 && !line.rule) return false;
      return [line.source, line.target, line.speaker, line.listener].join(' ').toLowerCase().includes(needle);
    });
  }, [filter, lines, order, query]);

  const setFilter = (next: number) => {
    setFilterState(next);
    setOrder(ranked(data, next));
  };

  const dirty = Boolean(form && baseline && !same(form, baseline));
  const second = form ? partnerOf(form.choice) : null;

  // -- loading a line (ReviewDialog.load)

  const load = useCallback(
    (ident: number, source: ReviewData = data) => {
      const map = new Map(source.lines.map((l) => [l.id, l]));
      const line = map.get(ident);
      if (!line) return;
      const next = formOf(line, map);
      const reveal = partnerOf(next.choice);
      setCurrent(ident);
      setAnchor(line);
      setPartner(reveal === null ? null : map.get(reveal) ?? null);
      setFormState(next);
      setBaseline(next);
      setNotice(null);
      setConflict(false);
      setShared(null);
      setOwn([null, null]);
      setFolds((f) => ({ link: f.link || Boolean(line.pair), memory: f.memory || Boolean(line.rule || line.hints.length) }));
    },
    [data],
  );

  /** allow_discard: unsaved changes ask before they are dropped. */
  const guarded = useCallback(
    (go: () => void) => {
      if (!dirty) go();
      else setAsk({ go });
    },
    [dirty],
  );

  const setForm = (change: Partial<Form>) => {
    setFormState((f) => (f ? { ...f, ...change } : f));
    setNotice(null);
  };

  // The first line: the one asked for, else the top of 优先处理.
  useEffect(() => {
    const start = opened.start !== null && lines.has(opened.start) ? opened.start : rows[0]?.id;
    if (start !== undefined) load(start);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // A new filter or search: keep the line in hand; an empty hand takes the first row.
  useEffect(() => {
    if (!rows.length || (current !== null && rows.some((r) => r.id === current))) return;
    if (current === null || !dirty) load(rows[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows]);

  // The pages the panes show; a save refetches the pages it touched.
  const needPages = useMemo(() => {
    const ids = new Set<number>();
    if (anchor) ids.add(anchor.pageId);
    if (partner && second !== null) ids.add(partner.pageId);
    return [...ids];
  }, [anchor, partner, second]);
  useEffect(() => {
    let alive = true;
    for (const id of needPages) {
      if (pages[id]) continue;
      api<PageDetail>('GET', `/api/session/pages/${id}`)
        .then((detail) => alive && setPages((p) => ({ ...p, [id]: detail })))
        .catch((error) => alive && setNotice(error instanceof Error ? error.message : String(error)));
    }
    return () => {
      alive = false;
    };
  }, [needPages, pages]);

  /** A saved or reloaded page: fetched again while the plate keeps showing the old one. */
  const refetch = (ids: number[]) => {
    for (const id of new Set(ids)) {
      api<PageDetail>('GET', `/api/session/pages/${id}`)
        .then((detail) => setPages((p) => ({ ...p, [id]: detail })))
        .catch(() => setPages((p) => {
          const copy = { ...p };
          delete copy[id];
          return copy;
        }));
    }
  };

  // -- the dialog's guidance line (ReviewDialog.guidance)

  const guidance = useMemo(() => {
    if (!form) return '';
    const secret = form.secret.trim();
    const partnerSecret = second !== null ? lines.get(second)?.pair?.secret ?? '' : '';
    if (second !== null && secret && form.main.includes(secret)) return '铺垫提前出现谜底，请改写左侧译文。';
    if (second !== null && partnerSecret && form.other.includes(partnerSecret)) {
      return `右侧对白是另一组关联的铺垫，提前出现谜底「${partnerSecret}」，请改写右侧译文。`;
    }
    if (second !== null) return '左侧保留悬念，右侧揭晓谜底。两句一起保存，记忆范围只针对左句。';
    if (form.scope) return '只保留要记住的原词和译法。后续章节仅提示，需手动采纳。';
    return '修改右侧译文后保存。需要改角色、原文或排版时，请回画布定位。';
  }, [form, lines, second]);

  // -- choosing lines

  const choose = (ident: number) => {
    if (ident === current) return;
    guarded(() => load(ident));
  };

  const step = (by: number) => {
    if (!rows.length) return;
    const index = rows.findIndex((r) => r.id === current);
    const next = rows[(index + by + rows.length) % rows.length];
    choose(next.id);
  };

  const changePair = (choice: string) => {
    if (!form) return;
    const apply = () => {
      const id = partnerOf(choice);
      const line = id === null ? null : lines.get(id) ?? null;
      setPartner(line);
      setFormState((f) => (f ? { ...f, choice, other: line?.target ?? '' } : f));
      setNotice(null);
      setOwn([null, null]);
      setShared(null);
    };
    // change_pair: a changed right-hand draft asks before it is dropped.
    if (second !== null && partner && form.other !== partner.target) setAsk({ go: apply });
    else apply();
  };

  const changeScope = (scope: 0 | 1 | 2) => {
    if (!form || !anchor) return;
    const change: Partial<Form> = { scope };
    if (scope && !form.phrase) {
      change.phrase = anchor.source;
      change.wording = form.main;
    }
    setForm(change);
  };

  /** 插入建议: typed into the field as the keyboard would, so the field's own Ctrl+Z takes it back. */
  const insertWording = (wording: string) => {
    const field = mainRef.current;
    if (!field || !form) return;
    const { selectionStart: a, selectionEnd: b } = field;
    field.focus();
    field.setSelectionRange(a, b);
    if (document.execCommand('insertText', false, wording)) return;   // onChange carries it to the form
    const text = form.main.slice(0, a) + wording + form.main.slice(b);
    setForm({ main: text });
    requestAnimationFrame(() => field.setSelectionRange(a + wording.length, a + wording.length));
  };

  // -- leaving

  const close = (outcome: { destination?: [number, number]; exportAfter?: boolean } = {}) =>
    guarded(() => void ed.closeReview({ saved: saved.current, ...outcome }));

  const locate = () => {
    if (anchor) close({ destination: [anchor.pageId, anchor.id] });
  };

  const exportChapter = () => {
    // ReviewDialog.export_chapter: only a saved draft leaves; the export dialog opens after.
    if (dirty) setNotice('请先保存本次修改，再导出整章。');
    else void ed.closeReview({ saved: saved.current, exportAfter: true });
  };

  // -- saving (ReviewDialog.save) and reloading (reload_current)

  const save = async (): Promise<boolean> => {
    if (!form || !anchor || saving) return false;
    const keyed = keyedLast();
    const index = rows.findIndex((r) => r.id === current);
    const following = rows[index + 1]?.id ?? null;
    setSaving(true);
    try {
      const pair = anchor.pair;
      const result = await api<ReviewData>('POST', '/api/review/save', {
        id: anchor.id,
        base: anchor.base,
        text: form.main,
        partner: second,
        partnerBase: second !== null ? partner?.base ?? '' : '',
        otherText: form.other,
        secret: form.secret,
        preserveLink: form.choice === HIDDEN,
        scope: form.scope,
        phrase: form.phrase,
        wording: form.wording,
        expectedRule: anchor.rule,
        expectedPair: pair ? { reveal: pair.reveal, secret: pair.secret } : null,
      });
      saved.current = true;
      setInstant(keyed);
      setData(result);
      refetch([anchor.pageId, ...(second !== null && partner ? [partner.pageId] : [])]);
      load(following ?? anchor.id, result);
      setNotice(following ? '已保存，继续核对下一句。' : '已保存，已到列表末尾。');
      focusMain.current = true;
      return true;
    } catch (error) {
      const text = error instanceof Error ? error.message : String(error);
      setNotice(text);
      setConflict(/变化|变更|刷新|重新载入/.test(text));
      return false;
    } finally {
      setSaving(false);
    }
  };

  const reload = async (keepDraft: boolean) => {
    if (!form || !anchor || !baseline) return;
    const kept = form;
    const mainChanged = kept.main !== anchor.target;
    const rightChanged = second !== null && partner !== null && kept.other !== partner.target;
    const pairChanged = kept.choice !== baseline.choice || kept.secret !== baseline.secret;
    const ruleChanged = kept.scope !== baseline.scope || kept.phrase !== baseline.phrase || kept.wording !== baseline.wording;
    let result: ReviewData;
    try {
      result = await api<ReviewData>('POST', '/api/review/reload', { id: anchor.id, partner: second });
    } catch (error) {
      setNotice(error instanceof ApiError || error instanceof Error ? error.message : String(error));
      return;
    }
    const remote = result.lines.find((l) => l.id === anchor.id)!;
    const pairConflict = JSON.stringify(remote.pair) !== JSON.stringify(anchor.pair);
    const ruleConflict = JSON.stringify(remote.rule) !== JSON.stringify(anchor.rule);
    if (keepDraft && rightChanged && pairConflict && (!remote.pair || remote.pair.reveal !== second)) {
      setNotice('关联对象已变更。请先复制右侧草稿，再重新载入，避免写入另一句。');
      return;
    }
    setData(result);
    refetch(Object.keys(pages).map(Number));
    const map = new Map(result.lines.map((l) => [l.id, l]));
    const fresh = formOf(remote, map);
    load(anchor.id, result);
    if (!keepDraft) {
      setNotice('已载入最新内容。');
      return;
    }
    const restored = { ...fresh };
    if (pairChanged && !pairConflict) {
      restored.choice = kept.choice;
      restored.secret = kept.secret;
      const id = partnerOf(kept.choice);
      const line = id === null ? null : map.get(id) ?? null;
      setPartner(line);
      restored.other = line?.target ?? '';
    }
    if (mainChanged) restored.main = kept.main;
    if (rightChanged && partnerOf(restored.choice) === second) restored.other = kept.other;
    if (ruleChanged && !ruleConflict) Object.assign(restored, { scope: kept.scope, phrase: kept.phrase, wording: kept.wording });
    setFormState(restored);
    setNotice(
      pairConflict || ruleConflict
        ? '已保留修改过的译文。关联和记忆规则有变更，已采用最新设置，请核对后保存。'
        : '已同步最新基准并保留当前草稿，核对无误后可重新保存。',
    );
  };

  // Leaving the work some other way (closing the window, the tab going away) asks about this draft
  // like any other unsaved change: 继续修改, 重试保存 (this room's 保存), 放弃修改并离开.
  useUnsaved(dirty, {
    save,
    discard: () => setFormState(baseline),
    focus: () => mainRef.current?.focus(),
    describe: '整章校对里改过的内容还没有保存。',
  });

  // -- keys: Ctrl+Enter saves, Alt+↓/↑ changes line, Esc leaves (or answers the question)

  // The index and the breadcrumb leave through here: unsaved changes ask first.
  const leave = useRef<(then?: () => void) => void>(() => undefined);
  leave.current = (then) =>
    guarded(() => {
      void ed.closeReview({ saved: saved.current });
      then?.();
    });

  const keys = useRef<(event: KeyboardEvent) => void>(() => undefined);
  keys.current = (event: KeyboardEvent) => {
    const combo = comboOf(event);
    if (ask) {
      if (combo === 'Escape') {
        event.preventDefault();
        setAsk(null);
      }
      return;
    }
    if (combo === 'Ctrl+Enter') {
      event.preventDefault();
      void save();
    } else if (combo === 'Alt+ArrowDown' || combo === 'Alt+ArrowUp') {
      event.preventDefault();
      step(combo === 'Alt+ArrowDown' ? 1 : -1);
    } else if (combo === 'Escape') {
      event.preventDefault();
      close();
    }
  };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => keys.current(event);
    window.addEventListener('keydown', onKey);
    const onLeave = (event: Event) => leave.current((event as CustomEvent<{ then?: () => void }>).detail?.then);
    window.addEventListener('cw:review-close', onLeave);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('cw:review-close', onLeave);
      wb.setReviewing(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!focusMain.current || !mainRef.current) return;
    focusMain.current = false;
    mainRef.current.focus();
  }, [form]);

  // The list follows the line in hand.
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-line="${current}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [current, rows]);

  const onListKey = (event: React.KeyboardEvent) => {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    if (event.altKey || event.ctrlKey) return;
    event.preventDefault();
    step(event.key === 'ArrowDown' ? 1 : -1);
  };

  // -- what the room shows

  const summary = rows.length
    ? (
      <>
        <span className="num">{data.lines.length}</span> 句<i>·</i>
        <span className="num">{data.pending}</span> 句待核对<i>·</i>当前列表 <span className="num">{rows.length}</span> 句
      </>
    )
    : '没有符合条件的对白，请更换筛选或清空搜索。右侧仍保留当前草稿。';

  const reason = anchor ? anchor.issues : [];
  const hints = anchor?.hints ?? [];
  const partnerOptions = data.lines.filter((l) => l.id !== anchor?.id);
  const confirmLabel = anchor?.state === 'machine' ? '定稿并继续' : '保存并继续';
  const message = notice ?? guidance;
  const pair = second !== null && partner !== null;
  const linkSummary = !form
    ? ''
    : form.choice === HIDDEN
      ? '保留关联 · 揭晓句已删除或在其他版本'
      : pair
        ? `揭晓 ${partner!.location}${form.secret.trim() ? ` · 谜底「${form.secret.trim()}」` : ''}`
        : '单句校对';
  const memorySummary = !form
    ? ''
    : form.scope
      ? `${SCOPES[form.scope]} · ${form.phrase || '原词'} → ${form.wording || '译法'}`
      : SCOPES[0];

  const pane = (side: 0 | 1): PaneSpec | null => {
    if (!anchor || !form) return null;
    if (pair) {
      return side === 0
        ? { title: '铺垫', line: anchor, lettered: true, text: form.main, onText: (main) => setForm({ main }), field: mainRef }
        : { title: '揭晓', line: partner!, lettered: true, text: form.other, onText: (other) => setForm({ other }), field: otherRef };
    }
    return side === 0
      ? { title: '原图', line: anchor, lettered: false, text: anchor.source }
      : { title: '译图', line: anchor, lettered: true, text: form.main, onText: (main) => setForm({ main }), field: mainRef };
  };

  return (
    <section className="rv" role="dialog" aria-modal="true" aria-labelledby="rv-title">
      <header className="rv-head">
        <div className="rv-title">
          <Eyebrow no="04" zh="檢査" en="PROOF" />
          <h2 id="rv-title">整章校对</h2>
        </div>
        <p className="rv-summary">{summary}</p>
        <button type="button" className="icon-btn" aria-label="关闭整章校对" title="关闭（Esc）" onClick={() => close()}>
          <Icon name="close" size={14} />
        </button>
      </header>

      <div className="rv-body">
        <aside className="rv-side" aria-label="对白清单">
          <select className="field rv-filter" aria-label="筛选" value={filter} onChange={(e) => setFilter(Number(e.target.value))}>
            {FILTERS.map((label, i) => (
              <option key={label} value={i}>{label}</option>
            ))}
          </select>
          <label className="rv-search">
            <Icon name="search" size={13} />
            <input className="field" value={query} placeholder="查原文、译文或角色" aria-label="搜索对白" onChange={(e) => setQuery(e.target.value)} />
          </label>
          <div
            ref={listRef}
            className="proof-list"
            role="listbox"
            aria-label="待校对的对白"
            tabIndex={0}
            data-instant={instant || undefined}
            onKeyDown={onListKey}
            onPointerDown={() => setInstant(false)}
          >
            {rows.map((line) => {
              const done = line.issues.length === 0;
              return (
                <div
                  key={line.id}
                  data-line={line.id}
                  role="option"
                  aria-selected={line.id === current}
                  aria-label={`${line.location}，${line.issues.join('、') || '已检查'}`}
                  className="pl-item"
                  data-done={done || undefined}
                  onClick={() => choose(line.id)}
                >
                  <span className="pl-box" aria-hidden="true">
                    <svg viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" /></svg>
                  </span>
                  <span className="pl-main">
                    <span className="pl-row">
                      <span className="pl-loc num">{line.page}·{line.order}</span>
                      <span className="pl-desc" data-tone={done ? 'done' : tone(line.issues[0])}>{line.issues[0] ?? '已检查'}</span>
                      {line.issues.length > 1 && <span className="pl-more num">+{line.issues.length - 1}</span>}
                    </span>
                    <span className="pl-text">{excerpt(line) || '（空）'}</span>
                  </span>
                </div>
              );
            })}
          </div>
          <p className="rv-note" title={data.note}>{data.note}</p>
        </aside>

        <div className="rv-desk">
          <div className="rv-reason" aria-live="polite">
            {reason.length ? (
              reason.map((issue) => (
                <span key={issue} className="rv-issue" data-tone={tone(issue)}>{issue}</span>
              ))
            ) : (
              <span className="rv-clear">未发现明显问题，可核对原图并润色译文。</span>
            )}
          </div>

          <div className={`rv-panes ${pair ? 'paired' : ''}`}>
            {([0, 1] as const).map((side) => {
              const spec = pane(side);
              if (!spec) return <div key={side} className="pf" />;
              const view = pair ? own[side] : shared;
              const setView = (v: View | null) => (pair ? setOwn((o) => (side === 0 ? [v, o[1]] : [o[0], v])) : setShared(v));
              return <ProofPane key={side} spec={spec} detail={pages[spec.line.pageId] ?? null} view={view} setView={setView} />;
            })}
          </div>

          <Fold
            no="05"
            zh="伏筆"
            en="LINK"
            title="跨页伏笔"
            summary={linkSummary}
            open={folds.link}
            onToggle={() => setFolds((f) => ({ ...f, link: !f.link }))}
          >
            <label className="rv-field grow2">
              <span>关联揭晓句</span>
              <select className="field" value={form?.choice ?? SINGLE} onChange={(e) => changePair(e.target.value)} disabled={!form}>
                {anchor?.pair?.hidden && <option value={HIDDEN}>保留关联 · 揭晓句已删除或在其他版本</option>}
                <option value={SINGLE}>单句校对 · 选择另一句并排回改</option>
                {partnerOptions.map((l) => (
                  <option key={l.id} value={l.id}>{`${l.location}   ${excerpt(l).slice(0, 24)}`}</option>
                ))}
              </select>
            </label>
            <label className="rv-field">
              <span>谜底</span>
              <input
                className="field"
                value={form?.secret ?? ''}
                placeholder="谜底词，避免在铺垫中出现"
                disabled={!pair}
                onChange={(e) => setForm({ secret: e.target.value })}
              />
            </label>
          </Fold>

          <Fold
            no="06"
            zh="記憶"
            en="MEMORY"
            title="跨章记忆"
            summary={memorySummary}
            badge={hints.length ? `前章建议 ${hints.length} 条` : undefined}
            open={folds.memory}
            onToggle={() => setFolds((f) => ({ ...f, memory: !f.memory }))}
          >
            <div className="rv-scope">
              <LeafTabs
                label="记忆范围"
                options={SCOPES.map((label, i) => ({ value: String(i), label }))}
                value={String(form?.scope ?? 0)}
                onChange={(v) => changeScope(Number(v) as 0 | 1 | 2)}
              />
            </div>
            <label className="rv-field">
              <span>原词</span>
              <input className="field" value={form?.phrase ?? ''} placeholder="原文中的词句" disabled={!form?.scope}
                onChange={(e) => setForm({ phrase: e.target.value })} />
            </label>
            <label className="rv-field">
              <span>译法</span>
              <input className="field" value={form?.wording ?? ''} placeholder="对应译法" disabled={!form?.scope}
                onChange={(e) => setForm({ wording: e.target.value })} />
            </label>
            {hints.length > 0 && <Hints hints={hints} onInsert={insertWording} />}
          </Fold>

          <div className="rv-message" role="status">
            <span className={notice && notice !== guidance ? 'said' : ''}>{message}</span>
            {conflict && (
              <span className="rv-reload">
                <button type="button" className="btn btn-sm btn-quiet" onClick={() => void reload(false)}>重新载入最新</button>
                <button type="button" className="btn btn-sm btn-quiet" onClick={() => void reload(true)}>保留当前草稿</button>
              </span>
            )}
          </div>
        </div>
      </div>

      <footer className="rv-foot">
        {ask ? (
          <span className="confirm-inline" role="alertdialog" aria-label="未保存的修改">
            放弃未保存的修改并继续？
            <button type="button" className="btn btn-sm btn-quiet" autoFocus onClick={() => setAsk(null)}>留下</button>
            <button
              type="button"
              className="btn btn-sm btn-danger"
              onClick={() => {
                const go = ask.go;
                setAsk(null);
                go();
              }}
            >
              放弃修改
            </button>
          </span>
        ) : (
          <>
            <button type="button" className="btn btn-quiet" onClick={() => close()}>关闭</button>
            <button type="button" className="btn btn-quiet" onClick={locate} disabled={!anchor}>
              <Icon name="cursor" size={13} />
              回画布定位
            </button>
            <button type="button" className="btn btn-quiet" onClick={exportChapter} title="关闭整章校对，选择导出格式（有未保存的修改时先保存）">
              导出整章…
            </button>
          </>
        )}
        <span className="grow" />
        <button type="button" className="btn btn-quiet" onClick={() => step(1)} disabled={!rows.length} title="下一句（Alt+↓）">
          下一句
          <span className="kbd">Alt ↓</span>
        </button>
        <button type="button" className="btn btn-primary rv-save" onClick={() => void save()} disabled={!form || saving} title="保存修改并跳到下一句  Ctrl+Enter">
          {confirmLabel}
          <span className="kbd">Ctrl Enter</span>
        </button>
      </footer>
    </section>
  );
}

// -- a folded settings row (伏笔, 记忆)

function Fold({
  no, zh, en, title, summary, badge, open, onToggle, children,
}: {
  no: string; zh: string; en: string; title: string; summary: string; badge?: string; open: boolean;
  onToggle: () => void; children: ReactNode;
}) {
  return (
    <section className={`rv-fold ${open ? 'open' : ''}`}>
      <button type="button" className="rv-fold-head" aria-expanded={open} onClick={onToggle}>
        <Eyebrow no={no} zh={zh} en={en} />
        <span className="rv-fold-title">{title}</span>
        {!open && <span className="rv-fold-sum">{summary}</span>}
        {badge && <span className="rv-badge">{badge}</span>}
        <Icon name={open ? 'chevronDown' : 'chevronRight'} size={12} className="sec-caret" />
      </button>
      {open && <div className="rv-fold-body">{children}</div>}
    </section>
  );
}

function Hints({ hints, onInsert }: { hints: ReviewLine['hints']; onInsert: (wording: string) => void }) {
  const [index, setIndex] = useState(0);
  const hint = hints[Math.min(index, hints.length - 1)];
  return (
    <div className="rv-hints">
      <select className="field" value={index} onChange={(e) => setIndex(Number(e.target.value))} aria-label="前章建议" title={hint.text}>
        {hints.map((h, i) => (
          <option key={i} value={i} title={h.text}>{h.text}</option>
        ))}
      </select>
      <button type="button" className="btn btn-sm" onClick={() => onInsert(hint.wording)} title="在译文光标处插入建议，或替换选中内容；在译文框里按 Ctrl+Z 可撤销。">
        插入建议
      </button>
    </div>
  );
}

// -- one pane: the page around the line, its text under it

interface PaneSpec {
  title: string;
  line: ReviewLine;
  lettered: boolean;
  text: string;
  onText?: (text: string) => void;
  field?: React.RefObject<HTMLTextAreaElement | null>;
}

function fitView(points: Point[], page: { width: number; height: number }, size: { w: number; h: number }): View {
  const b = bounds(points);
  const w = b.right - b.left;
  const h = b.bottom - b.top;
  const fx = Math.max(18, w * 0.2);
  const fy = Math.max(24, h * 0.65);
  const x0 = Math.max(0, b.left - fx);
  const y0 = Math.max(0, b.top - fy);
  const x1 = Math.min(page.width, b.right + fx);
  const y1 = Math.min(page.height, b.bottom + fy);
  const scale = Math.min(size.w / Math.max(1, x1 - x0), size.h / Math.max(1, y1 - y0));
  return { scale, x: size.w / 2 - ((x0 + x1) / 2) * scale, y: size.h / 2 - ((y0 + y1) / 2) * scale };
}

function ProofPane({
  spec, detail, view, setView,
}: {
  spec: PaneSpec; detail: PageDetail | null; view: View | null; setView: (v: View | null) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const drag = useRef<{ x: number; y: number; view: View } | null>(null);
  const draft = useDraft(spec.lettered && spec.onText ? spec.line : null, spec.text);
  const bubble = detail?.bubbles.find((b) => b.id === spec.line.id) ?? null;

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const fitted = bubble && detail && size.w > 0 ? fitView(bubble.points, detail.page, size) : null;
  const shown = view ?? fitted;

  // 滚轮缩放（以指针为中心），拖动查看，双击回到对白
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onWheel = (event: WheelEvent) => {
      if (!shown) return;
      event.preventDefault();
      const rect = el.getBoundingClientRect();
      const cx = event.clientX - rect.left;
      const cy = event.clientY - rect.top;
      const factor = Math.exp(-event.deltaY * (event.deltaMode === 1 ? 0.05 : 0.0015));
      const scale = Math.min(8, Math.max(0.05, shown.scale * factor));
      const k = scale / shown.scale;
      setView({ scale, x: cx - (cx - shown.x) * k, y: cy - (cy - shown.y) * k });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [shown, setView]);

  const onPointerDown = (event: React.PointerEvent) => {
    if (event.button !== 0 || !shown) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { x: event.clientX, y: event.clientY, view: shown };
  };
  const onPointerMove = (event: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    setView({ ...d.view, x: d.view.x + event.clientX - d.x, y: d.view.y + event.clientY - d.y });
  };
  const onPointerUp = () => {
    drag.current = null;
  };

  const pageId = spec.line.pageId;
  const roles = `${spec.line.speaker || '说话人待定'}   ${spec.line.source}`;
  const fitText = !spec.lettered ? '原图 · 滚轮缩放，拖动查看' : spec.onText ? draft?.info ?? '' : '';

  return (
    <div className="pf" data-kind={spec.lettered ? 'lettered' : 'original'}>
      <div className="pf-head">
        <span className="pf-title">{spec.title}</span>
        <span className="pf-loc">{spec.line.location}</span>
      </div>
      <div
        ref={box}
        className="pf-view"
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onDoubleClick={() => setView(null)}
        title="滚轮缩放，拖动查看，双击回到这句"
      >
        {detail && shown ? (
          <div
            className="cv-stage"
            style={{ width: detail.page.width, height: detail.page.height, transform: `translate(${shown.x}px, ${shown.y}px) scale(${shown.scale})` }}
          >
            <img
              className="cv-page"
              src={assetUrl(`/api/session/pages/${pageId}/image`, { v: detail.page.version })}
              alt={`${spec.title} · ${spec.line.location}`}
              draggable={false}
              width={detail.page.width}
              height={detail.page.height}
            />
            {spec.lettered &&
              detail.bubbles.map((b) => {
                const own = b.id === spec.line.id && draft;
                const ink = own ? draft.ink : b.ink;
                if (!ink) return null;
                const src = own
                  ? assetUrl(`/api/session/pages/${pageId}/bubbles/${b.id}/draft.png`, { k: ink.key })
                  : assetUrl(`/api/session/pages/${pageId}/bubbles/${b.id}/ink.png`, { k: ink.key });
                return <Layer key={b.id} src={src} x={ink.x} y={ink.y} w={ink.w} h={ink.h} />;
              })}
            {spec.lettered && detail.effects.layer && (
              <Layer
                src={assetUrl(`/api/session/pages/${pageId}/effects.png`, { k: detail.effects.layer.key })}
                x={detail.effects.layer.x}
                y={detail.effects.layer.y}
                w={detail.effects.layer.w}
                h={detail.effects.layer.h}
              />
            )}
            {!spec.lettered && bubble && (
              <svg className="pf-mark" width={detail.page.width} height={detail.page.height} aria-hidden="true">
                <path d={pathData(bubble.points, (p) => p)} />
              </svg>
            )}
          </div>
        ) : (
          <span className="pf-wait"><PaperFold size={22} label="正在载入页面" /></span>
        )}
      </div>
      <p className="pf-source" title={spec.line.source}>{spec.lettered ? roles : '原文'}</p>
      {spec.onText ? (
        <textarea
          ref={spec.field}
          className="field pf-text"
          value={spec.text}
          placeholder="在这里补上译文，预览会同步更新"
          aria-label={`${spec.title}译文`}
          spellCheck={false}
          onChange={(e) => spec.onText!(e.target.value)}
        />
      ) : (
        <textarea className="field pf-text" value={spec.text} readOnly aria-label="原文" />
      )}
      <p className={`pf-fit ${draft?.overflow ? 'warn' : ''}`}>{fitText}</p>
    </div>
  );
}

/** Pane.preview / render: the draft's lettering and fit, 130ms after the last keystroke. */
function useDraft(line: ReviewLine | null, text: string): ReviewDraft | null {
  const { api } = useEditor();
  const [draft, setDraft] = useState<{ id: number; value: ReviewDraft } | null>(null);
  const first = useRef(true);
  const id = line?.id ?? null;
  const pageId = line?.pageId ?? null;
  useEffect(() => {
    first.current = true;
  }, [id]);
  useEffect(() => {
    if (id === null || pageId === null) return;
    let alive = true;
    const delay = first.current ? 0 : 130;
    first.current = false;
    const timer = setTimeout(() => {
      api<ReviewDraft>('POST', '/api/review/draft', { pageId, bubbleId: id, text })
        .then((value) => alive && setDraft({ id, value }))
        .catch(() => undefined);
    }, delay);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [id, pageId, text]);
  return draft && draft.id === id ? draft.value : null;
}
