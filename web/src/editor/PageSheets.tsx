// Phase 4d — the desktop window's 页面处理 menu over the editor:
// * the capsule's 页面处理 button: 自动找对白 / 重新找对白 · 本页, Windows 文字识别 · 本页（逐条确认）,
//   裁边与超分, and the page's image versions (原图 / 处理版 n).
// * 裁边与超分 (preprocess_dialog.PreparationDialog): the crop suggested from the screenshot's frame
//   or dragged on the page, an optional local 2× FSRCNN upscale with its progress, saved as a new
//   processed version; dialogue wholly inside the crop comes along.
// * 校对本页识别结果 (ocr_review.OcrReviewDialog): every line Windows OCR read, in either reading
//   order, checked, corrected and reordered before it becomes a dialogue region.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { AskDiscard, Eyebrow, Sheet, useHold } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { PaperFold } from '../components/PaperFold';
import { ApiError, assetUrl } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import type { CropMargins, CropSuggestion, EditResponse, OcrCandidate, PageOcrFound, PrepareProgress } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { Menu, type MenuEntry } from './Menu';
import { Stepper } from './TypesetSheets';

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));
export const versionLabel = (versions: number[], version: number | undefined) => {
  const n = version === undefined ? 0 : Math.max(0, versions.indexOf(version));
  return n === 0 ? '原图' : `处理版 ${n}`;
};

// ---------------------------------------------------------------- 页面处理 · the capsule's menu

export function PageToolsButton() {
  const ed = useEditor();
  const wb = useWorkbench();
  const button = useRef<HTMLButtonElement>(null);
  const [anchor, setAnchor] = useState<DOMRect | null>(null);
  const detail = ed.detail;
  const versions = detail?.page.versions ?? [];
  const active = detail?.page.version;
  const shown = versionLabel(versions, active);
  const processed = versions.length > 1 && active !== versions[0];
  const page = ed.pageId;

  const entries: MenuEntry[] = [];
  if (detail && page !== null) {
    entries.push(
      { heading: `第 ${detail.page.index} 页 · ${shown}` },
      { label: '自动找对白 · 本页', disabled: wb.scan.running, onSelect: () => void ed.startScan([page], 'find') },
      { label: '重新找对白 · 本页…', disabled: wb.scan.running, onSelect: () => void ed.refind([page]) },
      { label: 'Windows 文字识别 · 本页（逐条确认）…', onSelect: () => ed.openPageOcr(page) },
      'sep',
      { label: '裁边与超分…', onSelect: ed.openPrepare },
    );
    if (versions.length > 1) {
      entries.push({ heading: '图片版本' });
      versions.forEach((v, i) => entries.push({
        label: i === 0 ? '原图' : `处理版 ${i}`,
        checked: v === active,
        onSelect: () => void ed.switchVersion(v),
      }));
    }
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        className="cap-tool cap-page"
        aria-label={`页面处理 · ${shown}`}
        aria-haspopup="menu"
        aria-expanded={Boolean(anchor)}
        title={`页面处理 · ${shown}：找对白、文字识别、裁边与超分、图片版本`}
        disabled={!detail}
        data-processed={processed ? '' : undefined}
        onClick={() => setAnchor(anchor ? null : button.current?.getBoundingClientRect() ?? null)}
      >
        <Icon name="crop" size={15} />
      </button>
      {anchor && (
        <Menu x={0} y={0} anchor={anchor} owner={button.current} label="页面处理" entries={entries} onClose={() => setAnchor(null)} />
      )}
    </>
  );
}

// ---------------------------------------------------------------- 裁边与超分

export function PrepareSheet() {
  const ed = useEditor();
  const target = ed.preparing;
  if (!target || ed.detail?.page.id !== target.pageId) return null;
  return <PrepareBody key={target.stamp} />;
}

type Edge = keyof CropMargins;
const NONE: CropMargins = { left: 0, top: 0, right: 0, bottom: 0 };

function PrepareBody() {
  const ed = useEditor();
  const { api } = ed;
  const detail = ed.detail!;
  const { width: W, height: H, id: pageId, version } = detail.page;
  const [crop, setCrop] = useState(false);
  const [margins, setMargins] = useState<CropMargins>(NONE);
  const [upscale, setUpscale] = useState(false);
  const [suggested, setSuggested] = useState<CropSuggestion | null>(null);
  const [guessing, setGuessing] = useState(false);
  const [note, setNote] = useState<{ text: string; warn?: boolean } | null>(null);
  const [running, setRunning] = useState<PrepareProgress | null>(null);
  const alive = useRef(true);
  const plate = useRef<SVGSVGElement>(null);
  const [drag, setDrag] = useState<Edge | null>(null);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const m = crop ? margins : NONE;
  const rect = { x: m.left, y: m.top, w: W - m.left - m.right, h: H - m.top - m.bottom };
  const empty = rect.w < 1 || rect.h < 1;
  const scale = upscale ? 2 : 1;
  const changed = !empty && (m.left + m.top + m.right + m.bottom > 0 || scale === 2);
  // What store_prepared_page will carry over: regions wholly inside the crop.
  const kept = detail.bubbles.filter((b) => b.points.every(([x, y]) => x >= rect.x && x <= rect.x + rect.w && y >= rect.y && y <= rect.y + rect.h)).length;
  const left = detail.bubbles.length - kept;

  const guess = useCallback(async () => {
    setGuessing(true);
    try {
      const s = await api<CropSuggestion>('POST', `/api/session/pages/${pageId}/prepare/suggest`, { version });
      if (!alive.current) return;
      setSuggested(s);
      if (s.error) setNote({ text: s.error, warn: true });
      else {
        setMargins({ left: s.left, top: s.top, right: s.right, bottom: s.bottom });
        setNote(s.found ? null : { text: '未发现明确边框，可手动调整。' });
      }
    } catch (error) {
      if (alive.current) setNote({ text: message(error), warn: true });
    } finally {
      if (alive.current) setGuessing(false);
    }
  }, [pageId, version]);

  const toggleCrop = (on: boolean) => {
    setCrop(on);
    if (on && suggested === null) void guess();
  };

  const setEdge = (edge: Edge, value: number) => {
    const across = edge === 'left' || edge === 'right' ? W : H;
    const other = { left: 'right', right: 'left', top: 'bottom', bottom: 'top' }[edge] as Edge;
    setMargins((now) => ({ ...now, [edge]: Math.max(0, Math.min(across - 1 - now[other], Math.round(value))) }));
  };

  // Drag an edge of the crop on the page itself (image pixels under the pointer).
  const toImage = (clientX: number, clientY: number) => {
    const svg = plate.current;
    const matrix = svg?.getScreenCTM();
    if (!svg || !matrix) return null;
    const point = new DOMPoint(clientX, clientY).matrixTransform(matrix.inverse());
    return { x: point.x, y: point.y };
  };
  const onMove = (event: React.PointerEvent) => {
    if (!drag) return;
    const at = toImage(event.clientX, event.clientY);
    if (!at) return;
    if (drag === 'left') setEdge('left', at.x);
    else if (drag === 'right') setEdge('right', W - at.x);
    else if (drag === 'top') setEdge('top', at.y);
    else setEdge('bottom', H - at.y);
  };

  const close = () => ed.setPreparing(null);
  const run = useRef('');
  /** The run 取消 was pressed for: kept until the service has it (see the progress below). */
  const cancelled = useRef('');
  // Names this processing: a late 取消 never stops another one (server/runs.py).
  const sendCancel = () => void api('POST', '/api/prepare/cancel', { token: run.current }).catch(() => undefined);

  // While the model runs: its tiles counted, every 200ms. A 取消 pressed before the service had
  // this run (its request still on the way) is sent again as soon as the run shows up, so it is
  // never answered "idle" and forgotten.
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => {
      api<PrepareProgress>('GET', '/api/prepare')
        .then((p) => {
          if (!alive.current || !p.running) return;
          const mine = p.run === run.current;
          if (mine && cancelled.current === run.current && !p.cancelling) sendCancel();
          setRunning({ ...p, cancelling: p.cancelling || (mine && cancelled.current === run.current) });
        })
        .catch(() => undefined);
    }, 200);
    return () => window.clearInterval(timer);
  }, [running !== null]); // eslint-disable-line react-hooks/exhaustive-deps

  const cancel = () => {
    if (!running) {
      close();
      return;
    }
    cancelled.current = run.current;
    setRunning((r) => (r ? { ...r, cancelling: true } : r));
    setNote({ text: '正在取消…' });
    sendCancel();
  };

  const apply = async () => {
    if (!changed || running) return;
    run.current = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    setRunning({ running: true, scale, done: 0, total: 0 });
    setNote(scale === 2 ? { text: '正在本机运行两倍超分…' } : { text: '正在保存处理版…' });
    try {
      const result = await api<EditResponse>('POST', `/api/session/pages/${pageId}/prepare`,
        { version, margins: m, scale, run: run.current });
      ed.applyEdit(result);
      if (alive.current) close();
    } catch (error) {
      if (!alive.current) return;
      if (error instanceof ApiError && error.status === 409 && error.message.includes('已取消')) {
        close();
        return;
      }
      setRunning(null);
      setNote({ text: message(error), warn: true });
    }
  };

  const progress = running && running.total ? (running.done ?? 0) / running.total : 0;
  const veil = `M0 0H${W}V${H}H0Z M${rect.x} ${rect.y}V${rect.y + rect.h}H${rect.x + rect.w}V${rect.y}Z`;
  const grip = Math.max(W, H) * 0.012;

  return (
    <Sheet
      eyebrow={<Eyebrow no="01" zh="原稿" en="CROP · UPSCALE" />}
      title="裁边与超分"
      detail="裁掉截图的边框，或在本机放大到两倍。结果存为这一页的新处理版，原图保留，可随时切回。"
      onClose={cancel}
      wide
      footer={
        <>
          <p className={`ro-sheet-note ${note?.warn ? 'warn' : ''}`} aria-live="polite">{note?.text ?? ''}</p>
          <button type="button" className="btn btn-quiet" onClick={cancel}>{running ? '取消处理' : '取消'}</button>
          <button type="button" className="btn btn-primary pp-apply" disabled={!changed || Boolean(running)} onClick={() => void apply()}>
            {running ? (
              <>
                <ProgressRing value={running.scale === 2 ? progress : null} />
                {running.scale === 2 ? `超分中 ${running.done ?? 0}/${running.total || '…'}` : '正在保存…'}
              </>
            ) : '应用到当前页'}
          </button>
        </>
      }
    >
      <div className="pp" data-running={running ? '' : undefined}>
        <figure className="pp-plate" aria-label="裁边预览">
          <svg
            ref={plate}
            viewBox={`0 0 ${W} ${H}`}
            preserveAspectRatio="xMidYMid meet"
            role="img"
            onPointerMove={onMove}
            onPointerUp={() => setDrag(null)}
            onPointerCancel={() => setDrag(null)}
          >
            <image href={assetUrl(`/api/session/pages/${pageId}/image`, { v: version })} x={0} y={0} width={W} height={H} />
            {crop && !empty && (
              <>
                <path className="pp-veil" d={veil} fillRule="evenodd" />
                <rect className="pp-rect" x={rect.x} y={rect.y} width={rect.w} height={rect.h} />
                {!running && (['left', 'top', 'right', 'bottom'] as Edge[]).map((edge) => {
                  const horizontal = edge === 'top' || edge === 'bottom';
                  const cx = edge === 'left' ? rect.x : edge === 'right' ? rect.x + rect.w : rect.x + rect.w / 2;
                  const cy = edge === 'top' ? rect.y : edge === 'bottom' ? rect.y + rect.h : rect.y + rect.h / 2;
                  const long = Math.min(horizontal ? rect.w : rect.h, Math.max(W, H) * 0.08);
                  return (
                    <rect
                      key={edge}
                      className="pp-grip"
                      data-edge={edge}
                      data-active={drag === edge ? '' : undefined}
                      x={horizontal ? cx - long / 2 : cx - grip / 2}
                      y={horizontal ? cy - grip / 2 : cy - long / 2}
                      width={horizontal ? long : grip}
                      height={horizontal ? grip : long}
                      onPointerDown={(event) => {
                        event.preventDefault();
                        (event.target as Element).setPointerCapture?.(event.pointerId);
                        setDrag(edge);
                      }}
                    />
                  );
                })}
              </>
            )}
          </svg>
          {running && (
            <span className="pp-wait">
              <PaperFold size={26} label={running.scale === 2 ? '正在本机运行两倍超分' : '正在保存处理版'} />
            </span>
          )}
          <figcaption className="pp-tag num">
            {crop && !empty ? `${rect.w} × ${rect.h}` : `${W} × ${H}`}
            {upscale && !empty && <b> → {rect.w * 2} × {rect.h * 2}</b>}
          </figcaption>
        </figure>

        <div className="pp-side">
          <section className="pp-group">
            <div className="pp-row">
              <label className="tr-switch">
                <InkSwitch checked={crop} label="裁剪边框" disabled={Boolean(running)} onChange={toggleCrop} />
                <span>裁剪边框</span>
              </label>
              <button type="button" className="link" disabled={!crop || guessing || Boolean(running)} onClick={() => void guess()}>
                {guessing ? '正在查找边框…' : '重新建议'}
              </button>
            </div>
            <div className="pp-margins" data-disabled={!crop || running ? '' : undefined}>
              {(['left', 'top', 'right', 'bottom'] as Edge[]).map((edge) => (
                <label key={edge} className="pp-margin">
                  <span>{{ left: '左', top: '上', right: '右', bottom: '下' }[edge]}</span>
                  <Stepper
                    value={margins[edge]}
                    min={0}
                    max={(edge === 'left' || edge === 'right' ? W : H) - 1}
                    unit="px"
                    label={`裁掉${{ left: '左', top: '上', right: '右', bottom: '下' }[edge]}边`}
                    onChange={(v) => setEdge(edge, v)}
                  />
                </label>
              ))}
            </div>
            {suggested?.found && crop && (
              <p className="pp-hint">
                <Icon name="check" size={12} />
                已按截图边框建议裁边，可拖动画面上的边线微调。
              </p>
            )}
          </section>

          <section className="pp-group">
            <label className="tr-switch">
              <InkSwitch checked={upscale} label="本地 AI 超分 ×2（FSRCNN）" disabled={Boolean(running)} onChange={setUpscale} />
              <span>本地 AI 超分 ×2（FSRCNN）</span>
            </label>
            <p className="pp-hint muted">在本机运行，不上传图片。适合字小或模糊的截图；对白字号随之放大。</p>
          </section>

          <dl className="pp-facts">
            <div><dt>原图</dt><dd className="num">{W} × {H}</dd></div>
            <div><dt>输出</dt><dd className="num">{empty ? '—' : `${rect.w * scale} × ${rect.h * scale}`}</dd></div>
            <div>
              <dt>对白</dt>
              <dd>
                {empty ? '四边的裁剪量过大，请保留至少一个像素。'
                  : detail.bubbles.length === 0 ? '本页还没有对白'
                    : left ? `沿用 ${kept} 处 · ${left} 处被裁到，留在上一版本` : `${kept} 处全部沿用`}
              </dd>
            </div>
          </dl>
        </div>
      </div>
    </Sheet>
  );
}

function ProgressRing({ value }: { value: number | null }) {
  const arc = 2 * Math.PI * 6;
  return (
    <svg className="pp-ring" width={16} height={16} viewBox="0 0 16 16" aria-hidden="true" data-indeterminate={value === null ? '' : undefined}>
      <circle cx={8} cy={8} r={6} className="pp-ring-track" />
      <circle cx={8} cy={8} r={6} className="pp-ring-arc" strokeDasharray={arc}
        strokeDashoffset={value === null ? arc * 0.7 : arc * (1 - value)} />
    </svg>
  );
}

// ---------------------------------------------------------------- 校对本页识别结果

export function OcrRoom() {
  const ed = useEditor();
  const found = ed.pageOcr;
  if (!found || ed.detail?.page.id !== found.pageId) return null;
  return <OcrBody key={found.stamp} found={found} />;
}

function OcrBody({ found }: { found: PageOcrFound }) {
  const ed = useEditor();
  const detail = ed.detail!;
  const { width: W, height: H } = detail.page;
  const [rtl, setRtl] = useState(false);
  const [order, setOrder] = useState<number[]>(found.ltr);
  const [items, setItems] = useState<Record<number, OcrCandidate>>(() =>
    Object.fromEntries(found.candidates.map((c) => [c.id, { ...c }])));
  const [current, setCurrent] = useState<number | null>(found.ltr[0] ?? null);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);
  const list = useRef<HTMLOListElement>(null);
  const hold = useHold();

  const close = useCallback(() => ed.setPageOcr(null), [ed]);

  // OcrReviewDialog.reorder: a new reading order rebuilds the list, keeping the current line.
  const direction = (next: boolean) => {
    setRtl(next);
    setOrder(next ? found.rtl : found.ltr);
  };

  const chosen = order.map((id) => items[id]).filter((c) => c.checked && !c.blocked && c.text.trim());
  const blocked = found.candidates.filter((c) => c.blocked).length;
  // Recognised lines live only here until they are added: closing with some chosen asks first.
  const tryClose = () => (chosen.length && !saving ? setAsking(true) : close());
  const index = current === null ? -1 : order.indexOf(current);
  const line = current === null ? null : items[current];

  const move = (offset: number) => {
    if (index < 0) return;
    const dest = index + offset;
    if (dest < 0 || dest >= order.length) return;
    const next = [...order];
    next.splice(index, 1);
    next.splice(dest, 0, current!);
    setOrder(next);
  };
  const toggle = (id: number) => {
    const c = items[id];
    if (!c || c.blocked) return;
    setItems((all) => ({ ...all, [id]: { ...c, checked: !c.checked } }));
  };

  const add = async (): Promise<boolean> => {
    if (!chosen.length || saving) return false;
    setSaving(true);
    const ok = await ed.addOcrLines(found, chosen.map((c) => ({ points: c.points, text: c.text.trim() })));
    if (!ok) setSaving(false);
    return ok;
  };

  // The chosen lines (with their corrections, ticks and order) are work: leaving asks about them too.
  useUnsaved(chosen.length > 0, {
    save: add,
    discard: close,
    focus: () => {
      setAsking(false);
      list.current?.focus();
    },
    describe: `本页识别出的 ${chosen.length} 条对白还没有加入。`,
  });

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (asking) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        tryClose();
      } else if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        void add();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [current]);

  const onListKey = (event: ReactKeyboardEvent) => {
    if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && event.altKey) {
      event.preventDefault();
      move(event.key === 'ArrowDown' ? 1 : -1);
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const next = order[Math.max(0, Math.min(order.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1)))];
      if (next !== undefined) setCurrent(next);
    } else if (event.key === ' ' && current !== null) {
      event.preventDefault();
      toggle(current);
    }
  };

  const numbers = useMemo(() => Object.fromEntries(order.map((id, i) => [id, i + 1])), [order]);
  const badge = Math.max(W, H) * 0.016;

  return (
    <section ref={hold} className="rv oc" role="dialog" aria-modal="true" aria-labelledby="oc-title">
      {asking && (
        <AskDiscard
          eyebrow={<Eyebrow no="02" zh="識別" en="WINDOWS OCR" />}
          title={`放弃 ${chosen.length} 条识别结果？`}
          detail="这些对白还没有加入本页，关闭后要重新识别。"
          keep="继续校对"
          onKeep={() => setAsking(false)}
          onDiscard={close}
        />
      )}
      <header className="rv-head">
        <div className="rv-title">
          <Eyebrow no="02" zh="識別" en="WINDOWS OCR" />
          <h2 id="oc-title">校对本页识别结果</h2>
        </div>
        <p className="rv-summary">
          第<span className="num">{detail.page.index}</span>页<i>/</i>
          识别<span className="num">{found.candidates.length}</span>条<i>/</i>
          已有区域<span className="num">{blocked}</span>条
        </p>
        <button type="button" className="icon-btn" aria-label="关闭识别结果" title="关闭（Esc）" onClick={tryClose}>
          <Icon name="close" size={14} />
        </button>
      </header>

      <div className="oc-body">
        <div className="oc-view">
          <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" role="img" aria-label="本页与识别出的文字行">
            <defs>
              <pattern id="oc-hatch" width={badge * 0.7} height={badge * 0.7} patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                <line x1={0} y1={0} x2={0} y2={badge * 0.7} className="oc-hatch" />
              </pattern>
            </defs>
            <image href={assetUrl(`/api/session/pages/${detail.page.id}/image`, { v: detail.page.version })} x={0} y={0} width={W} height={H} />
            {detail.bubbles.map((b) => (
              <polygon key={`b${b.id}`} className="oc-existing" points={b.points.map((p) => p.join(',')).join(' ')} />
            ))}
            {order.map((id) => {
              const c = items[id];
              const xs = c.points.map((p) => p[0]);
              const ys = c.points.map((p) => p[1]);
              const x = Math.min(...xs);
              const y = Math.min(...ys);
              return (
                <g
                  key={id}
                  className="oc-line"
                  data-state={c.blocked ? 'blocked' : c.checked ? 'checked' : 'off'}
                  data-current={id === current ? '' : undefined}
                  onClick={() => setCurrent(id)}
                >
                  <polygon points={c.points.map((p) => p.join(',')).join(' ')} fill={c.blocked ? 'url(#oc-hatch)' : undefined} />
                  {!c.blocked && (
                    <g transform={`translate(${x - badge * 0.2}, ${y - badge * 1.15})`}>
                      <rect className="oc-badge" width={badge * (numbers[id] >= 10 ? 1.7 : 1.15)} height={badge} rx={badge * 0.12} />
                      <text className="oc-badge-no" x={badge * (numbers[id] >= 10 ? 0.85 : 0.575)} y={badge * 0.74} fontSize={badge * 0.66}>
                        {numbers[id]}
                      </text>
                    </g>
                  )}
                </g>
              );
            })}
          </svg>
        </div>

        <aside className="oc-side">
          <div className="oc-order" role="radiogroup" aria-label="阅读顺序">
            <span className="field-label">阅读顺序</span>
            <div className="oc-seg">
              <button type="button" role="radio" aria-checked={!rtl} onClick={() => direction(false)}>同排从左到右</button>
              <button type="button" role="radio" aria-checked={rtl} onClick={() => direction(true)}>同排从右到左</button>
            </div>
          </div>
          <ol ref={list} className="oc-list" role="listbox" aria-label="识别出的文字行，空格勾选，Alt+上下移动" tabIndex={0} onKeyDown={onListKey}>
            {order.map((id) => {
              const c = items[id];
              const text = c.text.split(/\s+/).join(' ').trim() || '（空白原文）';
              return (
                <li
                  key={id}
                  role="option"
                  aria-selected={id === current}
                  aria-disabled={c.blocked || undefined}
                  className="oc-row"
                  data-state={c.blocked ? 'blocked' : c.checked ? 'checked' : 'off'}
                  title={c.blocked ? '与工程中已有的对白区域重合，本次跳过。' : undefined}
                  onClick={() => setCurrent(id)}
                >
                  <button
                    type="button"
                    className="oc-check"
                    role="checkbox"
                    aria-checked={c.checked && !c.blocked}
                    aria-label={`添加「${text}」`}
                    disabled={c.blocked}
                    tabIndex={-1}
                    onClick={(e) => {
                      e.stopPropagation();
                      setCurrent(id);
                      toggle(id);
                    }}
                  >
                    {c.checked && !c.blocked && <Icon name="check" size={11} />}
                  </button>
                  <span className="oc-no num">{c.blocked ? '—' : numbers[id]}</span>
                  <span className="oc-text">{c.blocked ? `已有区域 · ${text}` : text}</span>
                </li>
              );
            })}
          </ol>
          <div className="oc-move">
            <button type="button" className="btn btn-sm btn-quiet" disabled={index <= 0} onClick={() => move(-1)}>
              <Icon name="arrowUp" size={12} />
              上移
            </button>
            <button type="button" className="btn btn-sm btn-quiet" disabled={index < 0 || index >= order.length - 1} onClick={() => move(1)}>
              <Icon name="arrowDown" size={12} />
              下移
            </button>
            <span className="oc-keys"><kbd>Space</kbd> 勾选 · <kbd>Alt ↑↓</kbd> 移动</span>
          </div>
          <label className="sheet-field">
            <span className="field-label">原文</span>
            <textarea
              className="field oc-source"
              value={line?.text ?? ''}
              disabled={!line || line.blocked}
              aria-label="这一行的原文"
              spellCheck={false}
              onChange={(e) => current !== null && setItems((all) => ({ ...all, [current]: { ...all[current], text: e.target.value } }))}
            />
          </label>
          <p className="oc-note">遇到两个气泡被识别为一条，可取消勾选，回到页面分别圈选识别。</p>
        </aside>
      </div>

      <footer className="rv-foot">
        <p className="ro-status" aria-live="polite">
          将添加 <b className="num">{chosen.length}</b> 条对白{blocked ? `　跳过 ${blocked} 条已有区域` : ''}
        </p>
        <span className="grow" />
        <button type="button" className="btn btn-quiet" onClick={tryClose}>取消</button>
        <button type="button" className="btn btn-primary rv-save" disabled={!chosen.length || saving} onClick={() => void add()}>
          {saving ? '正在添加…' : '添加所选对白'}
          <span className="kbd">Ctrl Enter</span>
        </button>
      </footer>
    </section>
  );
}
