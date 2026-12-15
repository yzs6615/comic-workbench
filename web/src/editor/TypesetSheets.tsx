// Phase 4c — lettering detail work over the editor:
// * 长短译文试排 (variant_dialog.VariantDialog): the full and the short translation lettered in
//   the same bubble on its page; a short candidate from a model or from a WorkBuddy reply; saved
//   or adopted only on purpose. Generating never changes the chapter.
// * 字太小 · 章节校对 (size_review.SizeReviewDialog): every lettered line measured as exported, the
//   ones that read too small listed; a row opens 试排 on its bubble, then that page is measured again.
// * 拟声词图层 (sound_effect_dialog): the capsule's menu, and the edit dialog docked at the right so
//   the effect is previewed in place on the page.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { AskDiscard, Eyebrow, Sheet } from '../components/Chrome';
import { CopyMorph } from '../components/CopyMorph';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { PaperFold } from '../components/PaperFold';
import { assetUrl } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import { shell } from '../lib/shell';
import type {
  EffectItem, EffectsView, InkLayer, OriginalSizeChange, OriginalSizePage, SizeRow, VariantDraft, VariantView,
} from '../lib/types';
import { useWorkbench } from '../store';
import { Menu, type MenuEntry } from './Menu';
import { useEditor, type EffectEdit } from './EditorContext';

const message = (error: unknown) => (error instanceof Error ? error.message : String(error));

// ---------------------------------------------------------------- 长短译文试排

export function VariantSheet() {
  const ed = useEditor();
  const target = ed.variantFor;
  if (!target) return null;
  return <VariantBody key={target.stamp} pageId={target.pageId} bubbleId={target.id} />;
}

type Note = { text: string; warn?: boolean } | null;
type Sub = null | 'api' | 'workbuddy' | 'leave';

function VariantBody({ pageId, bubbleId }: { pageId: number; bubbleId: number }) {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const [view, setView] = useState<VariantView | null>(null);
  const [short, setShort] = useState('');
  const [manual, setManual] = useState(false);
  const [which, setWhich] = useState<'full' | 'short'>('full');
  const [draft, setDraft] = useState<VariantDraft | null>(null);
  const [note, setNote] = useState<Note>(null);
  const [sub, setSub] = useState<Sub>(null);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const revision = useRef(0);
  const alive = useRef(true);
  const drafted = useRef(0);
  const shortField = useRef<HTMLTextAreaElement>(null);

  const close = useCallback(() => ed.setVariantFor(null), [ed]);

  useEffect(() => {
    alive.current = true;
    api<VariantView>('GET', `/api/session/pages/${pageId}/bubbles/${bubbleId}/variants`)
      .then((v) => {
        if (!alive.current) return;
        setView(v);
        setShort(v.short);
        setManual(v.shortManual);
        setWhich(v.active);
      })
      .catch((error) => {
        if (!alive.current) return;
        wb.fail(error);
        close();
      });
    return () => {
      alive.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageId, bubbleId]);

  // VariantDialog.refresh, 90ms after the last keystroke: both versions lettered in the bubble.
  useEffect(() => {
    if (!view) return;
    const ticket = ++drafted.current;
    const timer = window.setTimeout(() => {
      api<VariantDraft>('POST', `/api/session/pages/${pageId}/bubbles/${bubbleId}/variants/draft`, { short, manual })
        .then((d) => {
          if (alive.current && ticket === drafted.current) setDraft(d);
        })
        .catch((error) => {
          if (alive.current && ticket === drafted.current) setNote({ text: message(error), warn: true });
        });
    }, draft ? 90 : 0);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view?.base, short, manual]);

  const changed = Boolean(view && short.trim() && short !== view.short);
  const dirty = Boolean(view && short !== view.short && short.trim());
  const protectedShort = Boolean(view && (view.shortManual || (changed && manual)));
  const activeText = view ? (which === 'short' ? short : view.full) : '';
  const adoptable = Boolean(view && activeText.trim() && (view.active !== which || view.translation !== activeText));

  const edited = (text: string) => {
    revision.current += 1;
    setShort(text);
    setManual(true);
    setWhich('short');
    if (note?.warn) setNote(null);
  };

  const leave = () => {
    if (dirty) setSub('leave');
    else close();
  };

  const save = async (): Promise<boolean> => {
    if (!view || !changed || busy) return false;
    setBusy(true);
    try {
      const saved = await api<VariantView>('POST', `/api/session/pages/${pageId}/bubbles/${bubbleId}/variants/short`, {
        text: short, manual, base: view.base,
      });
      setView(saved);
      setShort(saved.short);
      setNote({ text: saved.message ?? '精简候选已保存。' });
      return true;
    } catch (error) {
      setNote({ text: message(error), warn: true });
      return false;
    } finally {
      setBusy(false);
    }
  };

  // Leaving the work asks about the unsaved short version like any other unsaved change.
  useUnsaved(dirty, { save, discard: close, describe: '精简稿还没有保存或采用。' });

  const adopt = async () => {
    if (!view || !adoptable || busy) return;
    setBusy(true);
    const result = await ed.post(`/api/session/pages/${pageId}/bubbles/${bubbleId}/variants/adopt`, {
      which, text: short, manual, base: view.base,
    });
    if (!alive.current) return;
    setBusy(false);
    if (result) close();
  };

  /** receive_candidate: kept only if nothing was typed while the model answered. */
  const receive = (asked: number, reply: { short: string; same: boolean }) => {
    if (!alive.current || !view) return;
    if (revision.current !== asked || view.shortManual) {
      setNote({ text: '请求期间精简稿已修改，保留了你的文字。' });
      return;
    }
    setShort(reply.short);
    setManual(false);
    setWhich('short');
    setNote({
      text: reply.same ? '模型保留了完整译文，请核对是否需要精简。' : '候选已就绪。请核对称呼、语气和前后文线索，再决定是否采用。',
    });
  };

  const askModel = async (service: { endpoint: string; model: string; key: string }): Promise<string | null> => {
    if (!view) return null;
    const asked = revision.current;
    setAsking(true);
    const request = api<{ short: string; same: boolean }>('POST', `/api/session/pages/${pageId}/bubbles/${bubbleId}/variants/ask`, {
      ...service, base: view.base,
    });
    // A refusal of the service itself comes back at once and is shown in the sheet that asked.
    const early = await Promise.race([
      request.then(() => null, (error) => message(error)),
      new Promise<'waiting'>((resolve) => window.setTimeout(() => resolve('waiting'), 400)),
    ]);
    if (typeof early === 'string') {
      setAsking(false);
      return early;
    }
    setSub(null);
    setNote({ text: '正在生成精简候选…' });
    try {
      receive(asked, await request);
    } catch (error) {
      if (alive.current) setNote({ text: message(error), warn: true });
    } finally {
      if (alive.current) setAsking(false);
    }
    return null;
  };

  const onKeyDown = (event: ReactKeyboardEvent) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !sub) {
      event.preventDefault();
      void adopt();
    }
  };

  const labels = view
    ? [
        `当前采用：${view.active === 'full' ? '完整稿' : '精简稿'}`,
        view.state,
        view.shortManual ? '人工精简稿受保护' : '',
        view.shortStale ? '原文、完整稿或角色有变化，请复核短稿' : '',
        view.active === 'short' && view.short !== view.translation ? '新候选尚未采用' : '',
        view.generated ? '以下字号和行数来自本地试排' : '',
      ].filter(Boolean)
    : [];

  if (sub === 'api' && view) {
    return <ShortService service={view.service} asking={asking} onSend={askModel} onClose={() => setSub(null)} />;
  }
  if (sub === 'workbuddy' && view) {
    return (
      <ShortWorkBuddy
        pageId={pageId}
        bubbleId={bubbleId}
        base={view.base}
        onReply={(reply) => {
          setSub(null);
          receive(revision.current, reply);
        }}
        onRefused={(text) => {
          setSub(null);
          setNote({ text, warn: true });
        }}
        onClose={() => setSub(null)}
      />
    );
  }
  if (sub === 'leave') {
    return (
      <Sheet
        eyebrow={<Eyebrow no="05" zh="嵌字" en="VARIANTS" />}
        title="放弃精简稿修改？"
        detail="精简稿还没有保存或采用。关闭后这次的修改不会保留。"
        onClose={() => setSub(null)}
        footer={
          <>
            <button type="button" className="btn btn-quiet" autoFocus onClick={() => setSub(null)}>继续试排</button>
            <button type="button" className="btn btn-danger" onClick={close}>放弃修改</button>
          </>
        }
      />
    );
  }

  return (
    <Sheet
      eyebrow={<Eyebrow no="05" zh="嵌字" en="VARIANTS" />}
      title="长短译文试排"
      detail="两版译文排在同一个气泡里比较。生成的候选只在这里试排，保存或采用前不会改动对白。"
      onClose={leave}
      wide
      footer={
        <>
          <div className="va-gen">
            <button
              type="button"
              className="btn btn-sm"
              disabled={!view || asking || protectedShort}
              title={protectedShort ? '已保护人工精简稿，可继续手动校改。' : '生成后仅在本窗口试排。'}
              onClick={() => setSub('api')}
            >
              <Icon name="send" size={13} />
              {asking ? '正在生成…' : '用模型生成…'}
            </button>
            <button
              type="button"
              className="btn btn-quiet btn-sm"
              disabled={!view || asking || protectedShort}
              title={protectedShort ? '已保护人工精简稿，可继续手动校改。' : '复制提示到 WorkBuddy，再粘贴它的回复。'}
              onClick={() => setSub('workbuddy')}
            >
              用 WorkBuddy 生成…
            </button>
          </div>
          <button type="button" className="btn btn-quiet" disabled={!changed || busy} onClick={() => void save()}>仅保存精简候选</button>
          <button type="button" className="btn btn-quiet" onClick={leave}>关闭</button>
          <button type="button" className="btn btn-primary" disabled={!adoptable || busy} onClick={() => void adopt()}>
            采用预览版本
            <span className="kbd">Ctrl Enter</span>
          </button>
        </>
      }
    >
      {view ? (
        <div className="va" onKeyDown={onKeyDown}>
          <VariantPlate view={view} draft={draft} which={which} />
          <p className="va-info">
            {labels.map((label) => (
              <span key={label} className={label.startsWith('原文') || label === '新候选尚未采用' ? 'warn' : ''}>{label}</span>
            ))}
          </p>
          {view.source.trim() && (
            <p className="va-source" title={view.source}>
              <b className="num">B{view.bubbleId}</b>
              {view.parties && <span className="va-parties">{view.parties}</span>}
              <span>{view.source}</span>
            </p>
          )}
          <div className="va-pair" role="radiogroup" aria-label="预览版本">
            <VersionCard
              label="完整译文"
              checked={which === 'full'}
              metric={draft?.full}
              onPick={() => setWhich('full')}
            >
              <textarea className="field va-text" value={view.full} readOnly aria-label="完整译文" spellCheck={false} />
            </VersionCard>
            <VersionCard
              label="精简译文"
              checked={which === 'short'}
              metric={draft?.short}
              onPick={() => setWhich('short')}
            >
              <textarea
                ref={shortField}
                className="field va-text"
                value={short}
                placeholder="输入精简译文，或从模型获取候选。"
                aria-label="精简译文"
                spellCheck={false}
                onFocus={() => setWhich('short')}
                onChange={(e) => edited(e.target.value)}
              />
            </VersionCard>
          </div>
          {draft && draft.risks.length > 0 && (
            <p className="va-risk" role="note">
              <Icon name="alert" size={13} />
              <span>请复核：{draft.risks.join('　')}</span>
            </p>
          )}
          <p className={`ro-sheet-note va-status ${note?.warn ? 'warn' : ''}`} aria-live="polite">{note?.text ?? ''}</p>
        </div>
      ) : (
        <span className="va-wait"><PaperFold size={24} label="正在准备试排" /></span>
      )}
    </Sheet>
  );
}

function VersionCard({
  label, checked, metric, onPick, children,
}: {
  label: string;
  checked: boolean;
  metric?: { fit: string; overflow: boolean };
  onPick: () => void;
  children: React.ReactNode;
}) {
  return (
    <div className="va-card" data-checked={checked || undefined}>
      <button type="button" role="radio" aria-checked={checked} className="va-pick" onClick={onPick}>
        <span className="va-dot" aria-hidden="true" />
        <span className="va-label">{label}</span>
        <span className={`va-fit num ${metric?.overflow ? 'warn' : ''}`}>{metric?.fit ?? '—'}</span>
      </button>
      {children}
    </div>
  );
}

/** BubblePreviewCanvas: the bubble and its surroundings as they would be exported. */
function VariantPlate({ view, draft, which }: { view: VariantView; draft: VariantDraft | null; which: 'full' | 'short' }) {
  const ed = useEditor();
  const detail = ed.detail?.page.id === view.pageId ? ed.detail : null;
  const { crop } = view;
  const own = draft?.[which].ink ?? null;
  return (
    <figure className="va-plate" aria-label={`试排 · ${which === 'full' ? '完整译文' : '精简译文'}`}>
      {detail ? (
        <svg viewBox={`${crop.x} ${crop.y} ${crop.w} ${crop.h}`} preserveAspectRatio="xMidYMid meet" role="img">
          <image
            href={assetUrl(`/api/session/pages/${view.pageId}/image`, { v: detail.page.version })}
            x={0}
            y={0}
            width={detail.page.width}
            height={detail.page.height}
          />
          {detail.bubbles.map((b) => {
            if (b.id === view.bubbleId || !b.ink) return null;
            return (
              <image key={b.id} href={assetUrl(`/api/session/pages/${view.pageId}/bubbles/${b.id}/ink.png`, { k: b.ink.key })}
                x={b.ink.x} y={b.ink.y} width={b.ink.w} height={b.ink.h} />
            );
          })}
          {own && (
            <image href={assetUrl(`/api/session/pages/${view.pageId}/bubbles/${view.bubbleId}/draft.png`, { k: own.key })}
              x={own.x} y={own.y} width={own.w} height={own.h} />
          )}
          {detail.effects.layer && (
            <image href={assetUrl(`/api/session/pages/${view.pageId}/effects.png`, { k: detail.effects.layer.key })}
              x={detail.effects.layer.x} y={detail.effects.layer.y} width={detail.effects.layer.w} height={detail.effects.layer.h} />
          )}
        </svg>
      ) : (
        <span className="va-wait"><PaperFold size={22} label="正在载入页面" /></span>
      )}
      <figcaption className="va-tag">试排 · {which === 'full' ? '完整译文' : '精简译文'}</figcaption>
    </figure>
  );
}

function ShortService({
  service, asking, onSend, onClose,
}: {
  service: VariantView['service'];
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
      eyebrow={<Eyebrow no="05" zh="嵌字" en="SHORTEN" />}
      title="生成精简候选"
      detail="用兼容 Chat Completions 的服务拟一份精简稿。候选只在试排窗口里显示，是否保存或采用由你决定。"
      onClose={onClose}
      footer={
        <>
          <p className={`ro-sheet-note ${error ? 'warn' : ''}`}>
            {error || (host ? `本章原文、人物资料与这句译文将发给 ${host}。` : '')}
          </p>
          <button type="button" className="btn btn-quiet" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={asking} onClick={() => void send()}>
            {asking ? '正在发送…' : '发送并试排'}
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
          <input className="field" value={model} spellCheck={false} placeholder="模型名称" onChange={(e) => setModel(e.target.value)} />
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

function ShortWorkBuddy({
  pageId, bubbleId, base, onReply, onRefused, onClose,
}: {
  pageId: number;
  bubbleId: number;
  base: string;
  onReply: (reply: { short: string; same: boolean }) => void;
  onRefused: (text: string) => void;
  onClose: () => void;
}) {
  const { api } = useEditor();
  const [asked, setAsked] = useState<{ prompt: string; basis: string } | null>(null);
  const [reply, setReply] = useState('');
  const [note, setNote] = useState<Note>(null);
  const [checking, setChecking] = useState(false);
  const [asking, setAsking] = useState(false);
  const replyRef = useRef<HTMLTextAreaElement>(null);
  const url = `/api/session/pages/${pageId}/bubbles/${bubbleId}/variants`;

  // A pasted reply exists only here until it is tried out: leaving the work asks about it, and so
  // does closing this sheet (取消, Esc, ×). Nothing closes while it is being checked, so a refusal
  // still finds the reply here. Trying it only previews a candidate, so there is no 重试保存.
  useUnsaved(Boolean(reply.trim()), {
    discard: onClose,
    focus: () => {
      setAsking(false);
      requestAnimationFrame(() => replyRef.current?.focus());
    },
    describe: '粘贴的 WorkBuddy 精简回复还没有试排。',
  });
  const tryClose = () => {
    if (checking) return;
    if (reply.trim()) setAsking(true);
    else onClose();
  };

  useEffect(() => {
    let alive = true;
    api<{ prompt: string; basis: string }>('POST', `${url}/prompt`, { base })
      .then((a) => alive && setAsked(a))
      .catch((error) => alive && onRefused(message(error)));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const paste = async () => {
    const text = await shell.readClipboard();
    if (text) {
      setReply(text);
      setNote(null);
    }
  };

  const check = async () => {
    if (!asked || !reply.trim() || checking) return;
    setChecking(true);
    try {
      onReply(await api<{ short: string; same: boolean }>('POST', `${url}/reply`, { text: reply, basis: asked.basis, base }));
    } catch (error) {
      setNote({ text: message(error), warn: true });
      setChecking(false);
    }
  };

  if (asking) {
    return (
      <AskDiscard eyebrow={<Eyebrow no="05" zh="嵌字" en="WORKBUDDY" />} title="放弃粘贴的回复？"
        detail="WorkBuddy 的精简回复还没有试排，关闭后要回 WorkBuddy 重新复制。" keep="继续试排"
        onKeep={() => {
          setAsking(false);
          requestAnimationFrame(() => replyRef.current?.focus());
        }}
        onDiscard={onClose} />
    );
  }

  return (
    <Sheet
      eyebrow={<Eyebrow no="05" zh="嵌字" en="WORKBUDDY" />}
      title="从 WorkBuddy 获取精简候选"
      detail="在 WorkBuddy 新任务里发送下面的提示，再把它的完整 JSON 回复贴回来试排。"
      onClose={tryClose}
      wide
      footer={
        <>
          <p className={`ro-sheet-note ${note?.warn ? 'warn' : ''}`} aria-live="polite">{note?.text ?? ''}</p>
          <button type="button" className="btn btn-quiet" disabled={checking} onClick={tryClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={!asked || !reply.trim() || checking} onClick={() => void check()}>
            {checking ? '正在核对…' : '试排回复'}
          </button>
        </>
      }
    >
      <div className="ro-exchange">
        <div className="ro-steps">
          <span className="ro-step"><b className="num">1</b>
            <CopyMorph text={asked?.prompt ?? ''} label="复制提示，在 WorkBuddy 新任务中发送" disabled={!asked}
              onCopied={() => setNote({ text: '已复制提示。' })} />
          </span>
        </div>
        {asked ? (
          <textarea className="field ro-prompt" value={asked.prompt} readOnly aria-label="文字提示" spellCheck={false} />
        ) : (
          <span className="va-wait"><PaperFold size={22} label="正在准备提示" /></span>
        )}
        <div className="ro-reply-head">
          <span className="ro-step"><b className="num">2</b><span className="field-label">WorkBuddy 的回复</span></span>
          <button type="button" className="link" disabled={checking} onClick={() => void paste()}>
            <Icon name="clipboard" size={12} />
            从剪贴板粘贴
          </button>
        </div>
        <textarea
          ref={replyRef}
          className="field ro-reply"
          value={reply}
          placeholder='将 WorkBuddy 的完整 JSON 回复粘贴在这里，例如 {"short":"精简译文"}'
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

// ---------------------------------------------------------------- 字太小 · 章节校对

function needsReview(row: SizeRow, minPx: number, minPercent: number) {
  const fit = row.fit;
  return fit !== null && (!fit.complete || fit.pixels < minPx || fit.pixels * 100 < row.requested * minPercent);
}

export function SizeSheet() {
  const ed = useEditor();
  if (!ed.sizesOpen) return null;
  return <SizeBody />;
}

function SizeBody() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const [rows, setRows] = useState<SizeRow[] | null>(null);
  const [minPx, setMinPx] = useState(16);
  const [minPercent, setMinPercent] = useState(80);
  const [current, setCurrent] = useState(0);
  const comparing = useRef<number | null>(null);
  const list = useRef<HTMLDivElement>(null);
  const hidden = ed.variantFor?.from === 'sizes';

  useEffect(() => {
    let alive = true;
    api<{ rows: SizeRow[] }>('POST', '/api/sizes')
      .then((r) => alive && setRows(r.rows))
      .catch((error) => {
        if (!alive) return;
        wb.fail(error);
        ed.setSizesOpen(false);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Back from 试排: measure that page again, so a resolved line drops out at once.
  useEffect(() => {
    if (hidden || comparing.current === null) return;
    const page = comparing.current;
    comparing.current = null;
    api<{ pageId: number; rows: SizeRow[] }>('GET', `/api/sizes/pages/${page}`)
      .then((r) => setRows((all) => (all ? [...all.filter((x) => x.pageId !== page), ...r.rows] : all)))
      .catch((error) => wb.fail(error));
    requestAnimationFrame(() => list.current?.focus());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hidden]);

  const filtered = useMemo(() => {
    const picked = (rows ?? []).filter((r) => needsReview(r, minPx, minPercent));
    return picked.sort((a, b) =>
      Number(a.fit!.complete) - Number(b.fit!.complete)
      || a.fit!.pixels / a.requested - b.fit!.pixels / b.requested
      || a.page - b.page
      || a.order - b.order);
  }, [rows, minPx, minPercent]);
  const index = Math.min(current, Math.max(0, filtered.length - 1));
  const generated = (rows ?? []).filter((r) => r.fit === null).length;

  const reload = () =>
    api<{ rows: SizeRow[] }>('POST', '/api/sizes')
      .then((r) => setRows(r.rows))
      .catch((error) => wb.fail(error));

  const compare = async (row = filtered[index]) => {
    if (!row) return;
    comparing.current = row.pageId;
    await ed.goToLine(row.pageId, row.bubbleId);
    ed.setVariantFor({ pageId: row.pageId, id: row.bubbleId, from: 'sizes', stamp: Date.now() });
  };

  const onKeyDown = (event: ReactKeyboardEvent) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setCurrent(Math.max(0, Math.min(filtered.length - 1, index + (event.key === 'ArrowDown' ? 1 : -1))));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      void compare();
    }
  };

  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [index]);

  let summary = '';
  if (rows) {
    summary = `共 ${rows.length} 句有译文，${filtered.length} 句需要校对。字号使用原图像素。`;
    if (generated) summary += ` 其中 ${generated} 句为生成位图，无法读取实际字号，可从对应气泡打开本地试排。`;
  }

  return (
    <div hidden={hidden}>
      <Sheet
        eyebrow={<Eyebrow no="05" zh="嵌字" en="SIZE CHECK" />}
        title="字太小 · 章节校对"
        detail="按导出时的排版逐句量出实际字号，列出可能看不清的对白。"
        onClose={hidden ? undefined : () => ed.setSizesOpen(false)}
        wide
        footer={
          <>
            <p className="ro-sheet-note" aria-live="polite">{summary}</p>
            <button type="button" className="btn btn-quiet" onClick={() => ed.setSizesOpen(false)}>关闭</button>
            <button type="button" className="btn btn-primary" disabled={!filtered.length} onClick={() => void compare()}>
              在气泡里比较两版…
            </button>
          </>
        }
      >
        <div className="sz">
          <OriginalSizes onChanged={reload} />
          <div className="sz-filters">
            <span>实际字号低于</span>
            <Stepper value={minPx} min={0} max={1000} unit="px" label="实际字号下限" onChange={setMinPx} />
            <span>或低于设定字号的</span>
            <Stepper value={minPercent} min={0} max={100} unit="%" label="设定字号比例下限" onChange={setMinPercent} />
          </div>
          {rows === null ? (
            <span className="va-wait"><PaperFold size={24} label="正在检查全章实际字号" /></span>
          ) : (
            <div className="sz-table" role="grid" aria-label="需要校对的对白" aria-rowcount={filtered.length}>
              <div className="sz-row sz-head" role="row">
                <span role="columnheader">位置</span>
                <span role="columnheader">说话人</span>
                <span role="columnheader">实际字号</span>
                <span role="columnheader">设定字号</span>
                <span role="columnheader">行数</span>
                <span role="columnheader">当前译文</span>
              </div>
              <div ref={list} className="sz-body" tabIndex={0} role="rowgroup" onKeyDown={onKeyDown}>
                {filtered.length === 0 && <p className="sz-empty">没有低于这两条标准的对白。</p>}
                {filtered.map((r, i) => (
                  <div
                    key={`${r.pageId}:${r.bubbleId}`}
                    className="sz-row"
                    role="row"
                    aria-selected={i === index}
                    onClick={() => setCurrent(i)}
                    onDoubleClick={() => void compare(r)}
                  >
                    <span role="gridcell" className="sz-where">第 {r.page} 页 · 第 {r.order} 句</span>
                    <span role="gridcell">{r.speaker || '—'}</span>
                    <span role="gridcell" className={`num ${!r.fit!.complete ? 'warn' : ''}`}>
                      {r.fit!.complete ? `${r.fit!.pixels} px` : '未完整排入'}
                    </span>
                    <span role="gridcell" className="num">{r.requested} px</span>
                    <span role="gridcell" className="num">{r.fit!.lines}</span>
                    <span role="gridcell" className="sz-text" title={r.text}>{r.text}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </Sheet>
    </div>
  );
}

// ---------------------------------------------------------------- 按原文定字号

type FitRun =
  | { phase: 'idle' }
  | { phase: 'running'; done: number; total: number; stopping: boolean }
  | { phase: 'done'; changed: OriginalSizeChange[]; kept: number; missed: number; stopped: boolean; failed: string }
  | { phase: 'restored'; restored: number; skipped: number };

/** Measure the original lettering page by page and set each line that large; one click puts it all back. */
function OriginalSizes({ onChanged }: { onChanged: () => void }) {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const [run, setRun] = useState<FitRun>({ phase: 'idle' });
  const stop = useRef(false);
  const alive = useRef(true);
  useEffect(() => () => {
    alive.current = false;
    stop.current = true;
  }, []);

  const start = async () => {
    const pages = ed.session.pages.map((p) => p.id);
    stop.current = false;
    setRun({ phase: 'running', done: 0, total: pages.length, stopping: false });
    const changed: OriginalSizeChange[] = [];
    let kept = 0;
    let missed = 0;
    let failed = '';
    let done = 0;
    for (const id of pages) {
      if (stop.current) break;
      try {
        const page = await api<OriginalSizePage>('POST', `/api/sizes/original/pages/${id}`);
        changed.push(...page.changed);
        kept += page.kept;
        missed += page.missed;
      } catch (error) {
        failed = error instanceof Error ? error.message : String(error);
        break;
      }
      done += 1;
      if (alive.current) setRun((r) => (r.phase === 'running' ? { ...r, done } : r));
    }
    if (!alive.current) return;
    setRun({ phase: 'done', changed, kept, missed, stopped: stop.current && done < pages.length, failed });
    if (changed.length) onChanged();
  };

  const restore = async (changed: OriginalSizeChange[]) => {
    try {
      const r = await api<{ restored: number; skipped: number }>('POST', '/api/sizes/original/restore', { rows: changed });
      if (!alive.current) return;
      setRun({ phase: 'restored', restored: r.restored, skipped: r.skipped });
      onChanged();
    } catch (error) {
      wb.fail(error);
    }
  };

  let note: string;
  let action: ReactNode = null;
  if (run.phase === 'running') {
    note = run.stopping ? '正在停止，这一页量完就停…' : `正在量第 ${Math.min(run.done + 1, run.total)} / ${run.total} 页的原文字号…`;
    action = (
      <button type="button" className="btn btn-quiet btn-sm" disabled={run.stopping}
        onClick={() => {
          stop.current = true;
          setRun({ ...run, stopping: true });
        }}>
        停止
      </button>
    );
  } else if (run.phase === 'done') {
    const parts = [run.changed.length ? `已按原文调整 ${run.changed.length} 句的字号` : '量完了，没有需要调整的句子'];
    if (run.kept) parts.push(`${run.kept} 句是手动定的字号，未改动`);
    if (run.missed) parts.push(`${run.missed} 句没量到原文，保持不变`);
    note = parts.join('；') + '。';
    if (run.stopped) note = `已停止。${note}`;
    if (run.failed) note = `${note} 中途出错：${run.failed}`;
    if (run.changed.length) {
      action = (
        <button type="button" className="btn btn-quiet btn-sm" onClick={() => void restore(run.changed)}>
          恢复原字号
        </button>
      );
    }
  } else if (run.phase === 'restored') {
    note = `已恢复 ${run.restored} 句的原字号${run.skipped ? `，${run.skipped} 句之后又改过，未动` : ''}。`;
  } else {
    note = '量出每句原文的字有多大，把译文设成同样大小；放不下时仍会自动缩小。手动改过字号的句子不动。';
  }
  const idle = run.phase !== 'running';
  return (
    <div className="sz-fit" aria-live="polite">
      {run.phase === 'running' && <PaperFold size={18} label="正在量原文字号" />}
      <p>{note}</p>
      {action}
      {idle && !(run.phase === 'done' && run.changed.length) && (
        <button type="button" className="btn btn-sm" onClick={() => void start()}>按原文定字号</button>
      )}
    </div>
  );
}

export function Stepper({
  value, min, max, unit, label, onChange,
}: {
  value: number;
  min: number;
  max: number;
  unit: string;
  label: string;
  onChange: (value: number) => void;
}) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const commit = (raw: number) => {
    const next = Math.max(min, Math.min(max, Number.isFinite(raw) ? Math.round(raw) : value));
    setText(String(next));
    onChange(next);
  };
  return (
    <span className="stepper sz-stepper" role="group" aria-label={label}>
      <button type="button" aria-label={`${label}减小`} onClick={() => commit(value - 1)}>−</button>
      <input
        className="num"
        inputMode="numeric"
        value={text}
        aria-label={label}
        onChange={(e) => {
          const digits = e.target.value.replace(/[^\d]/g, '').slice(0, 4);
          setText(digits);
          if (digits) onChange(Math.max(min, Math.min(max, Number(digits))));
        }}
        onBlur={() => commit(Number(text))}
        onKeyDown={(e) => {
          if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
            e.preventDefault();
            e.stopPropagation();
            commit(value + (e.key === 'ArrowUp' ? 1 : -1));
          }
        }}
      />
      <span className="sz-unit">{unit}</span>
      <button type="button" aria-label={`${label}增大`} onClick={() => commit(value + 1)}>+</button>
    </span>
  );
}

// ---------------------------------------------------------------- 拟声词图层

const INKS = [
  { color: '#151515', name: '墨黑' },
  { color: '#ffffff', name: '纸白' },
  { color: '#c93b2b', name: '朱砂' },
  { color: '#2e4a7d', name: '靛青' },
];

/** The capsule's 拟声词图层 button and its menu (SoundEffectControls.populate). */
export function EffectsButton() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const button = useRef<HTMLButtonElement>(null);
  const [menu, setMenu] = useState<{ view: EffectsView; anchor: DOMRect } | null>(null);
  const [asking, setAsking] = useState<EffectItem | null>(null);
  const effects = ed.detail?.effects;
  const hasPage = ed.pageId !== null && ed.detail !== null;
  const title = effects && !effects.visible ? '拟声词图层 · 已隐藏' : `拟声词图层${effects?.count ? ` · ${effects.count}` : ''}`;

  const open = async () => {
    if (menu) {
      setMenu(null);
      return;
    }
    const page = ed.pageId;
    if (page === null || !button.current) return;
    try {
      const view = await api<EffectsView>('GET', `/api/session/pages/${page}/effects`);
      setMenu({ view, anchor: button.current.getBoundingClientRect() });
    } catch (error) {
      wb.fail(error);
    }
  };

  const entries: MenuEntry[] = [];
  if (menu) {
    const { view } = menu;
    entries.push(
      { label: '圈选并添加拟声词…', onSelect: () => ed.startEffectDraw(null) },
      { label: '显示整个拟声词图层', checked: view.visible, onSelect: () => ed.setEffectsLayer(!view.visible, view.version) },
    );
    if (view.effects.length) entries.push('sep');
    for (const effect of view.effects) {
      const name = effect.text.split(/\s+/).join(' ').trim() || '（空文字）';
      entries.push(
        { heading: `${effect.visible ? '' : '已隐藏 · '}${name.slice(0, 36)}` },
        { label: '编辑文字和样式…', onSelect: () => void ed.editEffect(effect) },
        { label: '重新圈定位置…', onSelect: () => ed.startEffectDraw(effect) },
        { label: '显示在画布和导出中', checked: effect.visible, onSelect: () => ed.toggleEffect(effect) },
        { label: '删除拟声词…', danger: true, onSelect: () => setAsking(effect) },
      );
    }
  }

  return (
    <>
      <button
        ref={button}
        type="button"
        className="cap-tool cap-sfx"
        aria-label={title}
        aria-haspopup="menu"
        aria-expanded={Boolean(menu)}
        title={title}
        disabled={!hasPage}
        data-hidden={effects && !effects.visible ? '' : undefined}
        onClick={() => void open()}
      >
        <Icon name="burst" size={15} />
        {Boolean(effects?.count) && <span className="cap-badge num">{effects!.count}</span>}
      </button>
      {menu && (
        <Menu x={0} y={0} anchor={menu.anchor} owner={button.current} label="拟声词图层" entries={entries} onClose={() => setMenu(null)} />
      )}
      {asking && (
        <Sheet
          eyebrow={<Eyebrow no="05" zh="拟声" en="SOUND EFFECT" />}
          title="删除拟声词"
          detail={`删除「${asking.text}」？`}
          onClose={() => setAsking(null)}
          footer={
            <>
              <button type="button" className="btn btn-quiet" autoFocus onClick={() => setAsking(null)}>取消</button>
              <button
                type="button"
                className="btn btn-danger"
                onClick={() => {
                  ed.deleteEffect(asking);
                  setAsking(null);
                }}
              >
                删除
              </button>
            </>
          }
        />
      )}
    </>
  );
}

export function EffectSheet() {
  const ed = useEditor();
  const edit = ed.effectEdit;
  if (!edit) return null;
  return <EffectBody key={edit.stamp} edit={edit} />;
}

function EffectBody({ edit }: { edit: EffectEdit }) {
  const ed = useEditor();
  const { api } = ed;
  const [draft, setDraft] = useState<EffectItem>(edit.draft);
  const [note, setNote] = useState<Note>(null);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);
  const ticket = useRef(0);
  const words = useRef<HTMLTextAreaElement>(null);
  const loaded = edit.draft;
  const dirty = draft.text !== loaded.text || draft.family !== loaded.family || draft.size !== loaded.size
    || draft.color.toLowerCase() !== loaded.color.toLowerCase() || draft.visible !== loaded.visible
    || draft.x !== loaded.x || draft.y !== loaded.y || draft.width !== loaded.width || draft.height !== loaded.height;
  const fonts = edit.fonts.some((f) => f.family === draft.family)
    ? edit.fonts
    : [...edit.fonts, { family: draft.family, label: draft.family }];

  useEffect(() => {
    words.current?.focus();
    return () => {
      ticket.current += 1;          // a preview still on its way lands nowhere
      ed.setEffectsPreview(null);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // SoundEffectDialog.refresh → preview: the page's layer with this draft in it.
  useEffect(() => {
    const mine = ++ticket.current;
    const box = { x: draft.x, y: draft.y, width: draft.width, height: draft.height };
    const timer = window.setTimeout(() => {
      api<{ layer: InkLayer | null }>(
        'POST', `/api/session/pages/${edit.pageId}/effects/preview`, { drafts: [...edit.others, draft] },
      )
        .then((r) => {
          if (mine !== ticket.current) return;
          ed.setEffectsPreview({ pageId: edit.pageId, layer: r.layer, box });
          setNote((n) => (n?.warn ? null : n));
        })
        .catch((error) => {
          if (mine !== ticket.current) return;
          ed.setEffectsPreview({ pageId: edit.pageId, layer: null, box: null });
          setNote({ text: message(error), warn: true });
        });
    }, 90);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft]);

  const set = (patch: Partial<EffectItem>) => setDraft((d) => ({ ...d, ...patch }));
  const close = () => {
    ticket.current += 1;
    ed.setEffectEdit(null);
    ed.setEffectsPreview(null);
  };
  const save = async (): Promise<boolean> => {
    if (!draft.text.trim() || saving) return false;
    setSaving(true);
    const ok = await ed.saveEffect(edit, draft);
    setSaving(false);
    if (ok) close();
    return ok;
  };
  // A changed effect is work: 取消, Esc and × ask before it is thrown away.
  const tryClose = () => (dirty ? setAsking(true) : close());

  // Leaving the work asks about the changed effect like any other unsaved change.
  useUnsaved(dirty, {
    save,
    discard: close,
    focus: () => {
      setAsking(false);
      words.current?.focus();
    },
    describe: '编辑中的拟声词改过了，还没有保存。',
  });

  const number = (name: 'x' | 'y' | 'width' | 'height', label: string) => (
    <label className="fx-num">
      <span>{label}</span>
      <input
        className="field num"
        type="number"
        step={1}
        min={name === 'width' || name === 'height' ? 0.01 : undefined}
        value={Number(draft[name].toFixed(2))}
        aria-label={`${label}（原图像素）`}
        onChange={(e) => {
          const value = Number(e.target.value);
          if (e.target.value !== '' && Number.isFinite(value)) set({ [name]: value } as Partial<EffectItem>);
        }}
      />
    </label>
  );

  return (
    <>
      <Sheet
        eyebrow={<Eyebrow no="05" zh="拟声" en="SOUND EFFECT" />}
        title="编辑拟声词"
        detail="画面上即时预览；位置与大小以原图像素计，文字在框内尽量放大到字号上限。"
        onClose={asking ? undefined : tryClose}
        dock
        footer={
          <>
            <p className={`ro-sheet-note ${note?.warn ? 'warn' : ''}`} aria-live="polite">{note?.text ?? ''}</p>
            <button type="button" className="btn btn-quiet" onClick={tryClose}>取消</button>
            <button type="button" className="btn btn-primary" disabled={!draft.text.trim() || saving} onClick={() => void save()}>
              保存
              <span className="kbd">Ctrl Enter</span>
            </button>
          </>
        }
      >
        <form
          className="fx"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
              e.preventDefault();
              void save();
            }
          }}
        >
          <label className="sheet-field">
            <span className="field-label">文字</span>
            <textarea
              ref={words}
              className="field fx-words"
              rows={2}
              value={draft.text}
              placeholder="输入拟声词，例如：咔哒"
              aria-label="拟声词文字"
              spellCheck={false}
              style={{ fontFamily: `"${draft.family}", var(--font-sans)` }}
              onChange={(e) => set({ text: e.target.value })}
            />
          </label>
          <label className="sheet-field">
            <span className="field-label">字体</span>
            <select className="field" aria-label="拟声词字体" value={draft.family} onChange={(e) => set({ family: e.target.value })}>
              {fonts.map((f) => (
                <option key={f.family} value={f.family}>{f.label}</option>
              ))}
            </select>
          </label>
          <div className="fx-two">
            <label className="sheet-field">
              <span className="field-label">字号上限</span>
              <span className="fx-size">
                <input
                  className="field num"
                  type="number"
                  min={1}
                  max={1000}
                  value={draft.size}
                  aria-label="字号上限（像素）"
                  onChange={(e) => {
                    const value = Math.round(Number(e.target.value));
                    if (Number.isFinite(value) && value >= 1) set({ size: Math.min(1000, value) });
                  }}
                />
                <span>px</span>
              </span>
            </label>
            <div className="sheet-field">
              <span className="field-label">文字颜色</span>
              <div className="fx-inks" role="radiogroup" aria-label="文字颜色">
                {INKS.map((ink) => (
                  <button
                    key={ink.color}
                    type="button"
                    role="radio"
                    aria-checked={draft.color.toLowerCase() === ink.color}
                    aria-label={ink.name}
                    title={`${ink.name} ${ink.color}`}
                    className="fx-ink"
                    style={{ background: ink.color }}
                    onClick={() => set({ color: ink.color })}
                  />
                ))}
                <label className="fx-custom" title="其他颜色">
                  <input type="color" value={draft.color} aria-label="其他颜色" onChange={(e) => set({ color: e.target.value })} />
                  <span className="num">{draft.color}</span>
                </label>
              </div>
            </div>
          </div>
          <fieldset className="fx-box">
            <legend className="field-label">位置与大小（原图像素）</legend>
            {number('x', '左')}
            {number('y', '上')}
            {number('width', '宽')}
            {number('height', '高')}
          </fieldset>
          <label className="tr-switch">
            <InkSwitch checked={draft.visible} label="在画布和导出中显示" onChange={(visible) => set({ visible })} />
            <span>在画布和导出中显示</span>
          </label>
          <button type="submit" hidden />
        </form>
      </Sheet>
      {asking && (
        <AskDiscard
          eyebrow={<Eyebrow no="05" zh="拟声" en="SOUND EFFECT" />}
          title="放弃拟声词修改？"
          detail="改过的文字、字体、字号、颜色或位置还没有保存，关闭后这些修改不会保留。"
          keep="继续编辑"
          onKeep={() => setAsking(false)}
          onDiscard={close}
        />
      )}
    </>
  );
}
