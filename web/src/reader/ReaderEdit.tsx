// 校改这句对白 (reader_edit.ReaderEditDialog): the line as it sits in its bubble, redrawn by the
// local engine as it is typed, with the original, the translation and who speaks to whom. Saving
// writes it against the snapshot that was shown, so a change made elsewhere is never overwritten.
import { useEffect, useRef, useState } from 'react';
import { Eyebrow, Sheet } from '../components/Chrome';
import { PaperFold } from '../components/PaperFold';
import { api, ApiError, assetUrl } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import type { ReaderDraft, ReaderEditData } from '../lib/types';

export interface EditTarget {
  pageId: number;
  bubbleId: number;
  page: number;
  line: number;
  /** The reader opening the line was chosen in: a save after another chapter was opened is refused. */
  reading: string;
}

interface Fields {
  source: string;
  translation: string;
  speaker: string;
  listener: string;
}

const DRAFT_MS = 200;
const message = (error: unknown) => (error instanceof ApiError || error instanceof Error ? error.message : String(error));

export function ReaderEdit({
  target,
  onClose,
  onSaved,
}: {
  target: EditTarget;
  onClose: () => void;
  onSaved: (result: { stamp: string; current: boolean; message: string }) => void;
}) {
  const [data, setData] = useState<ReaderEditData | null>(null);
  const [fields, setFields] = useState<Fields | null>(null);
  const [draft, setDraft] = useState<ReaderDraft | null>(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);
  const translationRef = useRef<HTMLTextAreaElement>(null);
  const seq = useRef(0);

  // The cursor goes to the end of the translation once the line's words are shown: only then is the
  // field enabled (a focus asked for before that, on a busy page, would be lost).
  const focusOnce = useRef(true);
  useEffect(() => {
    if (!fields || !focusOnce.current) return;
    focusOnce.current = false;
    const el = translationRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, [fields]);

  useEffect(() => {
    let alive = true;
    focusOnce.current = true;
    api<ReaderEditData>('GET', `/api/reader/pages/${target.pageId}/bubbles/${target.bubbleId}`, undefined, { reading: target.reading })
      .then((d) => {
        if (!alive) return;
        setData(d);
        setFields({ source: d.source, translation: d.translation, speaker: d.speaker, listener: d.listener });
        setDraft(d);
      })
      .catch((e) => alive && setError(message(e)));
    return () => {
      alive = false;
    };
  }, [target.pageId, target.bubbleId]);

  const dirty = Boolean(
    data && fields &&
      (fields.source !== data.source || fields.translation !== data.translation ||
        fields.speaker.trim() !== data.speaker || fields.listener.trim() !== data.listener),
  );

  // The preview follows the typing, a moment after it pauses.
  useEffect(() => {
    if (!data || !fields) return;
    const ticket = ++seq.current;
    if (!dirty) {
      setDraft(data); // as it was opened: no need to draw it again
      return;
    }
    const timer = window.setTimeout(() => {
      api<ReaderDraft>('POST', '/api/reader/draft', { pageId: target.pageId, bubbleId: target.bubbleId, fields }, { reading: target.reading })
        .then((d) => ticket === seq.current && setDraft(d))
        .catch((e) => ticket === seq.current && setError(message(e)));
    }, DRAFT_MS);
    return () => window.clearTimeout(timer);
  }, [data, fields, dirty, target.pageId, target.bubbleId, target.reading]);

  const set = (patch: Partial<Fields>) => {
    setError('');
    setAsking(false);
    setFields((f) => f && { ...f, ...patch });
  };

  const save = async (): Promise<boolean> => {
    if (!data || !fields || saving) return false;
    if (!dirty) {
      onClose();
      return true;
    }
    // Saving and giving up exclude each other: once the words are on their way, 放弃 is gone.
    setAsking(false);
    setSaving(true);
    try {
      const result = await api<{ saved: boolean; stamp: string; current: boolean; message: string }>('POST', '/api/reader/save', {
        pageId: target.pageId,
        bubbleId: target.bubbleId,
        base: data.base,
        fields,
      }, { reading: target.reading });
      if (result.saved) onSaved(result);
      else onClose();
      return true;
    } catch (e) {
      setError(message(e));
      return false;
    } finally {
      setSaving(false);
    }
  };

  // Leaving the reader or the window asks about this draft like any other unsaved change.
  useUnsaved(dirty, {
    save,
    discard: onClose,
    focus: () => translationRef.current?.focus(),
    describe: '阅读器里改过的对白还没有保存。',
  });

  // While a save is on its way the fields are read-only and the sheet stays: what it answers (saved,
  // or refused with the reason) lands on exactly the words that were sent.
  const close = () => {
    if (saving) return;
    if (dirty && !asking) setAsking(true);
    else onClose();
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      // While 放弃修改？ is asked, the answer is one of its two buttons: the words are not sent.
      if (!asking) void save();
    }
  };

  const preview = draft?.preview;
  const fit = draft?.info ?? '';

  return (
    <Sheet
      eyebrow={<Eyebrow no={String(target.page).padStart(2, '0')} zh="原位校改" en="IN PLACE" />}
      title="校改这句对白"
      detail={`第 ${target.page} 页${target.line ? ` · 第 ${target.line} 句` : ''} · 保存后回到阅读位置`}
      onClose={close}
      labelledBy="re-title"
      wide
      footer={
        asking ? (
          <span className="confirm-inline re-ask" role="alertdialog" aria-label="未保存的修改">
            <span>这句对白改过了，要放弃修改吗？</span>
            <button type="button" className="btn btn-sm btn-quiet" onClick={() => { setAsking(false); translationRef.current?.focus(); }}>
              继续修改
            </button>
            <button type="button" className="btn btn-sm" disabled={saving} onClick={() => { if (!saving) onClose(); }}>放弃</button>
          </span>
        ) : (
          <>
            <span className={`sheet-foot-note ${error ? 're-error' : ''}`} role={error ? 'alert' : undefined}>
              {error || (dirty ? '已修改，尚未保存' : '　')}
            </span>
            <button type="button" className="btn btn-sm btn-quiet" disabled={saving} onClick={close}>取消</button>
            <button type="button" className="btn btn-sm btn-primary" disabled={!data || saving} onClick={() => void save()}>
              保存并继续阅读
              <span className="kbd">Ctrl Enter</span>
            </button>
          </>
        )
      }
    >
      <div className="re-body" onKeyDown={onKeyDown}>
        <figure className="re-preview">
          <div className="re-plate screentone">
            {preview ? (
              <img
                src={assetUrl('/api/reader/draft.png', { k: preview.key })}
                alt="这句对白嵌入气泡后的样子"
                style={{ aspectRatio: `${preview.w} / ${preview.h}` }}
              />
            ) : (
              <PaperFold size={22} label="正在生成字层" />
            )}
          </div>
          <figcaption className={`re-fit ${draft?.overflow ? 'warn' : ''}`}>
            <span className="re-fit-dot" aria-hidden="true" />
            {fit || '生成字层'}
            {draft?.changed && <span className="re-fit-tag">预览</span>}
          </figcaption>
        </figure>
        <div className="re-fields">
          <label className="re-field">
            <span>原文</span>
            <textarea
              className="field"
              rows={3}
              value={fields?.source ?? ''}
              disabled={!fields}
              readOnly={saving}
              onChange={(e) => set({ source: e.target.value })}
            />
          </label>
          <label className="re-field">
            <span>当前译文</span>
            <textarea
              ref={translationRef}
              className="field re-translation"
              rows={4}
              value={fields?.translation ?? ''}
              disabled={!fields}
              readOnly={saving}
              onChange={(e) => set({ translation: e.target.value })}
            />
          </label>
          <div className="re-pair">
            <label className="re-field">
              <span>说话人</span>
              <input className="field" value={fields?.speaker ?? ''} disabled={!fields} readOnly={saving} placeholder="未指定" onChange={(e) => set({ speaker: e.target.value })} />
            </label>
            <label className="re-field">
              <span>听话人</span>
              <input className="field" value={fields?.listener ?? ''} disabled={!fields} readOnly={saving} placeholder="未指定" onChange={(e) => set({ listener: e.target.value })} />
            </label>
          </div>
        </div>
      </div>
    </Sheet>
  );
}
