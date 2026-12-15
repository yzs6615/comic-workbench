// 看图校对说话人与听话人 (role_dialog.RoleDialog) as a room over the editor: the page with its
// numbered dialogue on the left, line by line on the right. The model only suggests (a vision
// API, or a WorkBuddy reply pasted back); nothing changes until 确认角色修改, and only the lines
// whose roles changed are offered for retranslation afterwards (role_changes).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AskDiscard, Eyebrow, Sheet, useHold } from '../components/Chrome';
import { CopyMorph } from '../components/CopyMorph';
import { Icon } from '../components/Icon';
import { PaperFold } from '../components/PaperFold';
import { ApiError, assetUrl, sleep } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import { shell } from '../lib/shell';
import type { Point, RoleAnswer, RoleChoice, RoleConfirmed, RoleView } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { bounds, contains, pathData } from './geometry';

type Pair = [string, string];
type View = { scale: number; x: number; y: number };
const SIDES = ['说话人', '听话人'] as const;
const READY = '建议已到。请分别核对说话人、听话人；可以保留原标注或手动选择。';

function excerpt(text: string) {
  return text.replace(/\s+/g, ' ').trim();
}

export function RoleRoom() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const hold = useHold();
  const request = ed.roleRoom!;
  const [view, setView] = useState<RoleView | null>(null);
  const [drafts, setDrafts] = useState<Record<number, Pair>>({});
  const [touched, setTouched] = useState<Set<string>>(() => new Set());
  const [current, setCurrent] = useState<number | null>(null);
  const [status, setStatus] = useState<{ text: string; warn?: boolean } | null>(null);
  const [marking, setMarking] = useState(false);
  const [asking, setAsking] = useState(false);
  const [sheet, setSheet] = useState<'vision' | 'workbuddy' | 'leave' | null>(null);
  const [saving, setSaving] = useState(false);
  const closed = useRef(false);
  const listRef = useRef<HTMLDivElement>(null);
  const detailRef = useRef<HTMLDivElement>(null);

  const leave = useCallback(
    (confirmed?: RoleConfirmed) => {
      closed.current = true;
      if (!confirmed) void api('POST', '/api/roles/close').catch(() => undefined);
      ed.closeRoles(confirmed);
    },
    [ed],
  );

  // RoleDialog.__init__: the numbered page, and each line's roles as drafts.
  useEffect(() => {
    let alive = true;
    api<RoleView>('POST', '/api/roles/open', { pageId: request.pageId })
      .then((opened) => {
        if (!alive) return;
        setView(opened);
        setDrafts(Object.fromEntries(opened.bubbles.map((b) => [b.id, [b.speaker, b.listener] as Pair])));
        setCurrent(opened.bubbles[0]?.id ?? null);
      })
      .catch((error) => {
        if (!alive) return;
        wb.fail(error);
        closed.current = true;
        ed.closeRoles();
      });
    return () => {
      alive = false;
      if (!closed.current) void api('POST', '/api/roles/close').catch(() => undefined);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request.stamp]);

  const originals = useMemo(() => new Map(view?.bubbles.map((b) => [b.id, b]) ?? []), [view]);
  const changes = useMemo(() => {
    const out: Record<string, Pair> = {};
    for (const [id, pair] of Object.entries(drafts)) {
      const b = originals.get(Number(id));
      const trimmed: Pair = [pair[0].trim(), pair[1].trim()];
      if (b && (trimmed[0] !== b.speaker || trimmed[1] !== b.listener)) out[id] = trimmed;
    }
    return out;
  }, [drafts, originals]);
  const changed = Object.keys(changes).length;

  const names = useMemo(() => {
    const all = new Set(view?.names ?? []);
    for (const pair of Object.values(drafts)) pair.forEach((n) => n.trim() && all.add(n.trim()));
    return [...all].sort((a, b) => a.localeCompare(b, 'zh-Hans-CN'));
  }, [drafts, view]);

  // confident_blanks: a high-confidence name for a side still empty and not touched by hand.
  const blanks = useMemo(() => {
    const out: { id: number; side: 0 | 1; name: string }[] = [];
    for (const [key, answer] of Object.entries(view?.answers ?? {})) {
      const id = Number(key);
      ([answer.speaker, answer.listener] as RoleChoice[]).forEach((role, side) => {
        if (role.confidence === 'high' && role.name && !drafts[id]?.[side]?.trim() && !touched.has(`${id}:${side}`)) {
          out.push({ id, side: side as 0 | 1, name: role.name });
        }
      });
    }
    return out;
  }, [drafts, touched, view]);

  const setSide = (id: number, side: 0 | 1, value: string) => {
    setDrafts((all) => {
      const pair: Pair = [...(all[id] ?? ['', ''])] as Pair;
      pair[side] = value;
      return { ...all, [id]: pair };
    });
    setTouched((all) => new Set(all).add(`${id}:${side}`));
  };

  const resetLine = (id: number) => {
    const b = originals.get(id);
    if (!b) return;
    setDrafts((all) => ({ ...all, [id]: [b.speaker, b.listener] }));
    setTouched((all) => new Set(all).add(`${id}:0`).add(`${id}:1`));
  };

  const fillConfident = () => {
    setDrafts((all) => {
      const next = { ...all };
      for (const { id, side, name } of blanks) {
        const pair: Pair = [...(next[id] ?? ['', ''])] as Pair;
        pair[side] = name;
        next[id] = pair;
      }
      return next;
    });
  };

  /** The model's answers arrive: the server checked them against the page as it now is. */
  const receive = useCallback((next: RoleView) => {
    if (next.dropped || closed.current) return;
    setView(next);
    if (next.error) setStatus({ text: next.error, warn: true });
    else if (next.message) setStatus({ text: next.message });
  }, []);

  const confirm = async (): Promise<boolean> => {
    if (!changed || saving) return false;
    setSaving(true);
    try {
      const done = await api<RoleConfirmed>('POST', '/api/roles/confirm', { choices: changes });
      leave(done);
      return true;
    } catch (error) {
      setStatus({ text: error instanceof Error ? error.message : String(error), warn: true });
      setSaving(false);
      return false;
    }
  };

  const tryLeave = useCallback(() => {
    if (changed) setSheet('leave');
    else leave();
  }, [changed, leave]);

  // Role edits not yet confirmed: leaving the work asks about them like any other unsaved change.
  useUnsaved(changed > 0, {
    save: confirm,
    discard: () => leave(),
    focus: () => {
      if (sheet === 'leave') setSheet(null);
      if (sheet === null || sheet === 'leave') (detailRef.current?.querySelector('input') ?? listRef.current)?.focus();
    },
    describe: '看图校对里改过的说话人和听话人还没有保存。',
  });

  // Esc leaves (asking first when something changed); Ctrl+Enter confirms; ↑/↓ in the list moves 0ms.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (sheet || event.defaultPrevented) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        if (marking) setMarking(false);
        else tryLeave();
      } else if (event.key === 'Enter' && event.ctrlKey) {
        event.preventDefault();
        void confirm();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const lines = view?.bubbles ?? [];
  const step = (delta: number) => {
    const at = lines.findIndex((b) => b.id === current);
    const next = lines[Math.min(lines.length - 1, Math.max(0, at + delta))];
    if (next) setCurrent(next.id);
  };
  useEffect(() => {
    listRef.current?.querySelector(`[data-line="${current}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [current]);

  const setMarks = async (anchors: RoleView['anchors']) => {
    try {
      const next = await api<RoleView>('POST', '/api/roles/anchors', { anchors });
      setView(next);
      setStatus(next.message ? { text: next.message } : null);
    } catch (error) {
      setStatus({ text: error instanceof Error ? error.message : String(error), warn: true });
    }
  };

  const ask = async (service: { endpoint: string; model: string; key: string }): Promise<string | null> => {
    setAsking(true);
    const call = api<RoleView>('POST', '/api/roles/ask', service).then(
      (r) => ({ r }),
      (e: unknown) => ({ e }),
    );
    // A refused service answers at once: the sheet stays open and says why.
    const early = await Promise.race([call, sleep(400).then(() => null)]);
    if (early && 'e' in early) {
      setAsking(false);
      return early.e instanceof Error ? early.e.message : String(early.e);
    }
    setSheet(null);
    setStatus({ text: '视觉模型正在判断。仍可手动校对。' });
    const outcome = early ?? (await call);
    if (closed.current) return null;
    setAsking(false);
    if ('e' in outcome) setStatus({ text: outcome.e instanceof Error ? outcome.e.message : String(outcome.e), warn: true });
    else receive(outcome.r);
    return null;
  };

  const line = lines.find((b) => b.id === current) ?? null;
  const answer: RoleAnswer | undefined = line ? view?.answers[String(line.id)] : undefined;
  const pair = line ? drafts[line.id] ?? ['', ''] : ['', ''];
  const tagsOf = (id: number) => {
    const out: { text: string; tone: string }[] = [];
    const a = view?.answers[String(id)];
    if (a) {
      const sure = a.speaker.confidence === 'high' && a.listener.confidence === 'high';
      out.push(sure ? { text: '较确定', tone: 'done' } : { text: '待判断', tone: 'doubt' });
    }
    if (changes[String(id)]) out.push({ text: '已修改', tone: 'machine' });
    return out;
  };
  const tools = asking || saving;

  return (
    <section ref={hold} className="rv ro" role="dialog" aria-modal="true" aria-labelledby="ro-title">
      <header className="rv-head">
        <div className="rv-title">
          <Eyebrow no="04" zh="角色" en="ROLES" />
          <h2 id="ro-title">看图校对说话人与听话人</h2>
        </div>
        {view && (
          <p className="rv-summary">
            第<span className="num">{view.pageNo}</span>页<i>/</i>
            <span className="num">{view.bubbles.length}</span>句<i>/</i>
            已改<span className="num">{changed}</span>处
          </p>
        )}
        <button type="button" className="icon-btn" aria-label="关闭看图校对" title="关闭（Esc）" onClick={tryLeave}>
          <Icon name="close" size={14} />
        </button>
      </header>

      <div className="ro-body">
        <div className="ro-stage">
          {view ? (
            <PageView
              view={view}
              current={current}
              marking={marking}
              onPick={(id) => setCurrent(id)}
              onMark={(name, at) => {
                setMarking(false);
                void setMarks([...view.anchors, { name, x: Math.round(at[0]), y: Math.round(at[1]) }]);
              }}
              onCancelMark={() => setMarking(false)}
            />
          ) : (
            <span className="pf-wait"><PaperFold size={24} label="正在准备编号页图" /></span>
          )}
          <div className="ro-tools">
            <button
              type="button"
              className="btn btn-sm"
              aria-pressed={marking}
              data-on={marking || undefined}
              disabled={!view || tools}
              title="点击画面中的人物，再选择或输入名字；下次看图时一起发送。"
              onClick={() => setMarking((on) => !on)}
            >
              <Icon name="person" size={13} />
              {marking ? '点击画面中的人物…' : '在图上标记人物'}
            </button>
            <button type="button" className="btn btn-quiet btn-sm" disabled={!view?.anchors.length || tools}
              onClick={() => view && void setMarks(view.anchors.slice(0, -1))}>
              <Icon name="undo" size={13} />
              撤销人物标记
            </button>
            {view && view.anchors.length > 0 && (
              <span className="ro-marks" aria-label="人物标记">
                {view.anchors.map((a, i) => (
                  <span key={`${a.name}-${i}`} className="ro-mark"><b className="num">P{i + 1}</b>{a.name}</span>
                ))}
              </span>
            )}
            <span className="ro-hint">点击气泡定位对白 · 滚轮缩放 · 拖动平移 · 双击适合整页</span>
          </div>
        </div>

        <aside className="ro-panel" aria-label="逐句校对">
          <div
            ref={listRef}
            className="ro-list"
            role="listbox"
            aria-label="本页对白"
            tabIndex={0}
            onKeyDown={(event) => {
              if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                event.preventDefault();
                step(event.key === 'ArrowDown' ? 1 : -1);
              }
            }}
          >
            {lines.map((b) => (
              <div
                key={b.id}
                role="option"
                data-line={b.id}
                aria-selected={b.id === current}
                className="ro-line"
                onClick={() => setCurrent(b.id)}
              >
                <span className="ro-b num">B{b.id}</span>
                <span className="ro-src">{excerpt(b.source || b.translation) || '（空）'}</span>
                <span className="ro-tags">
                  {tagsOf(b.id).map((t) => (
                    <span key={t.text} className="ro-tag" data-tone={t.tone}>{t.text}</span>
                  ))}
                </span>
              </div>
            ))}
          </div>

          {line && (
            <div ref={detailRef} className="ro-detail">
              <div className="ro-said">
                <span className="ro-b num">B{line.id}</span>
                <span className="ro-order">第 {line.order} 句</span>
                {changes[String(line.id)] && (
                  <button type="button" className="link ro-reset" onClick={() => resetLine(line.id)}>
                    这句恢复原标注
                  </button>
                )}
              </div>
              <p className="ro-source">{line.source || line.translation || '（空）'}</p>
              {line.source && line.translation && <p className="ro-translation">{line.translation}</p>}

              {SIDES.map((title, index) => {
                const side = index as 0 | 1;
                const role = answer ? (side === 0 ? answer.speaker : answer.listener) : null;
                const original = side === 0 ? originals.get(line.id)?.speaker : originals.get(line.id)?.listener;
                return (
                  <div key={title} className="ro-side">
                    <label className="ro-field">
                      <span className="field-label">{title}</span>
                      <input
                        className="field"
                        list="ro-names"
                        aria-label={title}
                        value={pair[side]}
                        placeholder="未知，可选择或输入人物名"
                        data-changed={pair[side].trim() !== original || undefined}
                        onChange={(e) => setSide(line.id, side, e.target.value)}
                      />
                    </label>
                    {role && (
                      <div className="ro-proposal" data-level={role.confidence}>
                        <span className="ro-level">{role.level}</span>
                        <span className="ro-who">{role.name || '人物未定'}</span>
                        <span className="ro-evidence">{role.evidence}</span>
                        {role.name && (
                          <button
                            type="button"
                            className="link ro-use"
                            disabled={pair[side].trim() === role.name}
                            onClick={() => setSide(line.id, side, role.name)}
                          >
                            采用{title}建议
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
              {answer?.offscreen && <p className="ro-voice">画外音 · 请结合相邻分镜确认发声者。</p>}
            </div>
          )}
        </aside>
      </div>

      <footer className="rv-foot">
        <button type="button" className="btn btn-sm" disabled={!view || tools} onClick={() => setSheet('vision')}>
          <Icon name="send" size={13} />
          {asking ? '视觉模型正在判断…' : '发送页图给视觉模型…'}
        </button>
        <button type="button" className="btn btn-sm" disabled={!view || tools} onClick={() => setSheet('workbuddy')}>
          <Icon name="copy" size={13} />
          用 WorkBuddy 看图…
        </button>
        <p className={`ro-status ${status?.warn ? 'warn' : ''}`} aria-live="polite">{status?.text ?? ''}</p>
        <span className="grow" />
        <button type="button" className="btn btn-sm" disabled={!blanks.length} title="只填入模型较确定、而你还没填写也没动过的空位。"
          onClick={fillConfident}>
          填入明确的空缺
        </button>
        <button type="button" className="btn btn-quiet" onClick={tryLeave}>取消</button>
        <button type="button" className="btn btn-primary rv-save" disabled={!changed || saving} onClick={() => void confirm()}>
          {saving ? '正在保存…' : changed ? `确认 ${changed} 处角色修改` : '确认角色修改'}
          <span className="kbd">Ctrl Enter</span>
        </button>
      </footer>

      <datalist id="ro-names">
        {names.map((name) => <option key={name} value={name} />)}
      </datalist>

      {sheet === 'vision' && view && (
        <VisionSheet service={view.service} asking={asking} onSend={ask} onClose={() => setSheet(null)} />
      )}
      {sheet === 'workbuddy' && view && (
        <WorkBuddySheet
          view={view}
          onAnswered={(next) => {
            setSheet(null);
            receive({ ...next, message: next.message ?? READY });
          }}
          onClose={() => setSheet(null)}
        />
      )}
      {sheet === 'leave' && (
        <Sheet
          eyebrow={<Eyebrow no="04" zh="角色" en="ROLES" />}
          title="放弃角色修改？"
          detail={`还有 ${changed} 处角色修改没有确认。关闭后这些改动不会保存。`}
          onClose={() => setSheet(null)}
          footer={
            <>
              <button type="button" className="btn btn-quiet" autoFocus onClick={() => setSheet(null)}>继续校对</button>
              <button type="button" className="btn btn-danger" onClick={() => leave()}>放弃修改</button>
            </>
          }
        />
      )}
    </section>
  );
}

/** _PageView: the numbered page fitted to the room; a click finds the line, or places a person mark. */
function PageView({
  view, current, marking, onPick, onMark, onCancelMark,
}: {
  view: RoleView;
  current: number | null;
  marking: boolean;
  onPick: (id: number) => void;
  onMark: (name: string, at: Point) => void;
  onCancelMark: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  const [zoom, setZoom] = useState<View | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [asking, setAsking] = useState<{ at: Point; x: number; y: number } | null>(null);
  const [name, setName] = useState('');
  const drag = useRef<{ x: number; y: number; view: View; moved: boolean } | null>(null);
  const { width, height } = view.image;
  const k = width / view.size[0]; // source pixels → numbered-image pixels

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setSize({ w: el.clientWidth, h: el.clientHeight }));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const fitted: View | null = size.w > 0 ? (() => {
    const pad = 24;
    const scale = Math.min((size.w - pad * 2) / width, (size.h - pad * 2) / height);
    return { scale, x: (size.w - width * scale) / 2, y: (size.h - height * scale) / 2 };
  })() : null;
  const shown = zoom ?? fitted;

  useEffect(() => {
    if (!marking) setAsking(null);
  }, [marking]);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const onWheel = (event: WheelEvent) => {
      if (!shown) return;
      event.preventDefault();
      const rect = el.getBoundingClientRect();
      const cx = event.clientX - rect.left;
      const cy = event.clientY - rect.top;
      const factor = event.deltaY < 0 ? 1.2 : 1 / 1.2;
      const scale = Math.min(12, Math.max(0.05, shown.scale * factor));
      const r = scale / shown.scale;
      setZoom({ scale, x: cx - (cx - shown.x) * r, y: cy - (cy - shown.y) * r });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [shown]);

  // Bring the chosen line into view when zoomed in and it is off screen.
  useEffect(() => {
    const b = view.bubbles.find((x) => x.id === current);
    if (!b || !zoom || !size.w) return;
    const box2 = bounds(b.points);
    const left = box2.left * k * zoom.scale + zoom.x;
    const right = box2.right * k * zoom.scale + zoom.x;
    const top = box2.top * k * zoom.scale + zoom.y;
    const bottom = box2.bottom * k * zoom.scale + zoom.y;
    if (left >= 0 && right <= size.w && top >= 0 && bottom <= size.h) return;
    const cx = ((box2.left + box2.right) / 2) * k * zoom.scale;
    const cy = ((box2.top + box2.bottom) / 2) * k * zoom.scale;
    setZoom({ ...zoom, x: size.w / 2 - cx, y: size.h / 2 - cy });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current]);

  const toPage = (clientX: number, clientY: number): Point | null => {
    const el = box.current;
    if (!el || !shown) return null;
    const rect = el.getBoundingClientRect();
    const x = (clientX - rect.left - shown.x) / shown.scale / k;
    const y = (clientY - rect.top - shown.y) / shown.scale / k;
    return x >= 0 && y >= 0 && x < view.size[0] && y < view.size[1] ? [x, y] : null;
  };
  const hit = (p: Point | null) => {
    if (!p) return null;
    for (let i = view.bubbles.length - 1; i >= 0; i -= 1) {
      if (contains(view.bubbles[i].points, p[0], p[1])) return view.bubbles[i].id;
    }
    return null;
  };

  const onPointerDown = (event: React.PointerEvent) => {
    if (event.button !== 0 || !shown || asking) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { x: event.clientX, y: event.clientY, view: shown, moved: false };
  };
  const onPointerMove = (event: React.PointerEvent) => {
    const d = drag.current;
    if (!d) {
      if (!marking) setHover(hit(toPage(event.clientX, event.clientY)));
      return;
    }
    const dx = event.clientX - d.x;
    const dy = event.clientY - d.y;
    if (!d.moved && Math.abs(dx) + Math.abs(dy) < 6) return;
    d.moved = true;
    setZoom({ ...d.view, x: d.view.x + dx, y: d.view.y + dy });
  };
  const onPointerUp = (event: React.PointerEvent) => {
    const d = drag.current;
    drag.current = null;
    if (!d || d.moved) return;
    const at = toPage(event.clientX, event.clientY);
    if (!at) return;
    if (marking) {
      const rect = box.current!.getBoundingClientRect();
      setName('');
      setAsking({ at, x: event.clientX - rect.left, y: event.clientY - rect.top });
      return;
    }
    const id = hit(at);
    if (id !== null) onPick(id);
  };

  const chosen = view.bubbles.find((b) => b.id === current);
  const scaled = (p: Point): Point => [p[0] * k, p[1] * k];
  const submit = () => {
    const value = name.trim();
    if (!asking || !value) return;
    onMark(value, asking.at);
    setAsking(null);
  };

  return (
    <div
      ref={box}
      className="ro-view"
      data-marking={marking || undefined}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={() => (drag.current = null)}
      onPointerLeave={() => setHover(null)}
      onDoubleClick={() => !marking && setZoom(null)}
    >
      {shown && (
        <div className="cv-stage" style={{ width, height, transform: `translate(${shown.x}px, ${shown.y}px) scale(${shown.scale})` }}>
          <img
            className="cv-page"
            src={assetUrl('/api/roles/page.png', { k: view.image.key })}
            alt={`第 ${view.pageNo} 页 · 带对白编号`}
            draggable={false}
            width={width}
            height={height}
          />
          <svg className="ro-marks-layer" width={width} height={height} aria-hidden="true">
            {hover !== null && hover !== current && (() => {
              const b = view.bubbles.find((x) => x.id === hover);
              return b ? <path className="ro-hover" d={pathData(b.points, scaled)} /> : null;
            })()}
            {chosen && <path className="ro-current" d={pathData(chosen.points, scaled)} />}
          </svg>
        </div>
      )}
      {asking && (
        <form
          className="ro-ask"
          style={{ left: asking.x, top: asking.y }}
          onPointerDown={(e) => e.stopPropagation()}
          onPointerUp={(e) => e.stopPropagation()}
          onDoubleClick={(e) => e.stopPropagation()}
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault();
              e.stopPropagation();
              e.nativeEvent.stopImmediatePropagation();
              setAsking(null);
              onCancelMark();
            }
          }}
        >
          <span className="field-label">标记人物</span>
          <input
            className="field"
            autoFocus
            list="ro-names"
            value={name}
            placeholder="人物名称"
            aria-label="人物名称"
            onChange={(e) => setName(e.target.value)}
          />
          <div className="ro-ask-actions">
            <button type="button" className="btn btn-quiet btn-sm" onClick={() => { setAsking(null); onCancelMark(); }}>取消</button>
            <button type="submit" className="btn btn-primary btn-sm" disabled={!name.trim()}>标记</button>
          </div>
        </form>
      )}
    </div>
  );
}

/** _api_config(title="看图判断对白角色"): a vision-capable chat-completions service for this window. */
function VisionSheet({
  service, asking, onSend, onClose,
}: {
  service: RoleView['service'];
  asking: boolean;
  onSend: (service: { endpoint: string; model: string; key: string }) => Promise<string | null>;
  onClose: () => void;
}) {
  const [endpoint, setEndpoint] = useState(service.endpoint);
  const [model, setModel] = useState(service.model);
  const [key, setKey] = useState('');
  const [error, setError] = useState('');
  const keep = service.hasKey && endpoint.trim() === service.endpoint;
  let host = '';
  try {
    host = endpoint.trim() ? new URL(endpoint.trim()).host : '';
  } catch {
    host = '';
  }
  const send = async () => {
    setError('');
    const refused = await onSend({ endpoint, model, key });
    if (refused) setError(refused);
  };
  return (
    <Sheet
      eyebrow={<Eyebrow no="04" zh="角色" en="VISION" />}
      title="看图判断对白角色"
      detail="需要支持看图的兼容 Chat Completions 服务。模型只给建议，是否采用由你逐句决定。"
      onClose={onClose}
      footer={
        <>
          <p className={`ro-sheet-note ${error ? 'warn' : ''}`}>
            {error || (host ? `带编号的本页原图、对白与章节资料将发给 ${host}。` : '')}
          </p>
          <button type="button" className="btn btn-quiet" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={asking} onClick={() => void send()}>
            {asking ? '正在发送…' : '发送编号页图和对白'}
          </button>
        </>
      }
    >
      <form className="ro-service" onSubmit={(e) => { e.preventDefault(); void send(); }}>
        <label className="sheet-field">
          <span className="field-label">服务地址</span>
          <input className="field num" value={endpoint} autoFocus spellCheck={false} placeholder="兼容 Chat Completions 的服务地址"
            onChange={(e) => { setEndpoint(e.target.value); setKey(''); }} />
        </label>
        <label className="sheet-field">
          <span className="field-label">模型</span>
          <input className="field" value={model} spellCheck={false} placeholder="支持看图的模型名称" onChange={(e) => setModel(e.target.value)} />
        </label>
        <label className="sheet-field">
          <span className="field-label">API 密钥</span>
          <input className="field" type="password" value={key} autoComplete="off" spellCheck={false}
            placeholder={keep ? '沿用本次已填写的密钥' : '仅本次使用，本地服务可留空'} onChange={(e) => setKey(e.target.value)} />
        </label>
        <button type="submit" hidden />
      </form>
    </Sheet>
  );
}

/** WorkBuddyRoleExchange: the numbered page and the prompt out, the JSON reply back in. */
function WorkBuddySheet({
  view, onAnswered, onClose,
}: {
  view: RoleView;
  onAnswered: (next: RoleView) => void;
  onClose: () => void;
}) {
  const { api } = useEditor();
  const [prompt, setPrompt] = useState('');
  const [reply, setReply] = useState('');
  const [note, setNote] = useState<{ text: string; warn?: boolean } | null>(null);
  const [checking, setChecking] = useState(false);
  const [asking, setAsking] = useState(false);
  const replyRef = useRef<HTMLTextAreaElement>(null);

  // A pasted reply exists only here until it is checked: leaving the work asks about it too. Checking
  // it only brings suggestions into the room (nothing is saved), so there is no 重试保存 for it.
  useUnsaved(Boolean(reply.trim()), {
    discard: onClose,
    focus: () => {
      setAsking(false);
      requestAnimationFrame(() => replyRef.current?.focus());
    },
    describe: '粘贴的 WorkBuddy 看图回复还没有核对。',
  });
  // Closing this sheet (取消, Esc, ×) asks the same about a pasted reply; nothing closes while it is
  // being checked, so a refusal still finds the reply here.
  const tryClose = () => {
    if (checking) return;
    if (reply.trim()) setAsking(true);
    else onClose();
  };

  useEffect(() => {
    api<{ prompt: string }>('GET', '/api/roles/prompt')
      .then((r) => setPrompt(r.prompt))
      .catch((error) => setNote({ text: error instanceof Error ? error.message : String(error), warn: true }));
  }, []);

  const copyImage = async () => {
    try {
      const blob = await (await fetch(assetUrl('/api/roles/page.png', { k: view.image.key }))).blob();
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
      setNote({ text: '已复制页图，请先粘贴到 WorkBuddy 对话。' });
    } catch {
      setNote({ text: '无法复制图片，请改用「保存 PNG…」后作为附件上传。', warn: true });
    }
  };

  const saveImage = async () => {
    const chosen = await shell.pickSave(view.folder, '看图判角.png', 'effects');
    if (!chosen) return;
    try {
      const saved = await api<{ path: string; message: string }>('POST', '/api/roles/save-image', { path: chosen });
      setNote({ text: saved.message });
    } catch (error) {
      setNote({ text: error instanceof Error ? error.message : String(error), warn: true });
    }
  };

  const paste = async () => {
    const text = await shell.readClipboard();
    if (text) {
      setReply(text);
      setNote(null);
    }
  };

  const check = async () => {
    if (!reply.trim() || checking) return;
    setChecking(true);
    try {
      onAnswered(await api<RoleView>('POST', '/api/roles/reply', { text: reply }));
    } catch (error) {
      setNote({ text: error instanceof ApiError || error instanceof Error ? error.message : String(error), warn: true });
      setChecking(false);
    }
  };

  if (asking) {
    return (
      <AskDiscard eyebrow={<Eyebrow no="04" zh="角色" en="WORKBUDDY" />} title="放弃粘贴的回复？"
        detail="WorkBuddy 的看图回复还没有核对，关闭后要回 WorkBuddy 重新复制。" keep="继续核对"
        onKeep={() => {
          setAsking(false);
          requestAnimationFrame(() => replyRef.current?.focus());
        }}
        onDiscard={onClose} />
    );
  }

  return (
    <Sheet
      eyebrow={<Eyebrow no="04" zh="角色" en="WORKBUDDY" />}
      title="用 WorkBuddy 看图"
      detail="在支持看图的 WorkBuddy 新任务里，先粘贴编号页图，再粘贴提示并发送。也可以将 PNG 保存后作为附件上传。"
      onClose={tryClose}
      wide
      footer={
        <>
          <p className={`ro-sheet-note ${note?.warn ? 'warn' : ''}`} aria-live="polite">{note?.text ?? ''}</p>
          <button type="button" className="btn btn-quiet" disabled={checking} onClick={tryClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={!reply.trim() || checking} onClick={() => void check()}>
            {checking ? '正在核对…' : '核对识别建议'}
          </button>
        </>
      }
    >
      <div className="ro-exchange">
        <div className="ro-steps">
          <span className="ro-step"><b className="num">1</b>
            <button type="button" className="btn btn-sm" onClick={() => void copyImage()}>
              <Icon name="image" size={13} />
              复制编号页图
            </button>
            <button type="button" className="btn btn-quiet btn-sm" onClick={() => void saveImage()}>保存 PNG…</button>
          </span>
          <span className="ro-step"><b className="num">2</b>
            <CopyMorph text={prompt} label="复制提示" disabled={!prompt} onCopied={() => setNote({ text: '已复制文字提示。' })} />
          </span>
        </div>
        <textarea className="field ro-prompt" value={prompt} readOnly aria-label="文字提示" spellCheck={false} />
        <div className="ro-reply-head">
          <span className="ro-step"><b className="num">3</b><span className="field-label">WorkBuddy 的回复</span></span>
          <button type="button" className="link" disabled={checking} onClick={() => void paste()}>
            <Icon name="clipboard" size={12} />
            从剪贴板粘贴
          </button>
        </div>
        <textarea
          ref={replyRef}
          className="field ro-reply"
          value={reply}
          placeholder="粘贴 WorkBuddy 的完整 JSON 回复"
          aria-label="WorkBuddy 的回复"
          spellCheck={false}
          readOnly={checking}
          onChange={(e) => {
            setReply(e.target.value);
            if (note?.warn) setNote(null);
          }}
        />
      </div>
    </Sheet>
  );
}
