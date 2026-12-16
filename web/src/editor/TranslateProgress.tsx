// The run's progress, at the top of the canvas while a translation is under way: lines saved of
// all, a bar that moves as each translation of the batch comes back, where the batch is, how long
// it has been out, and about how long the rest will take once one batch has shown the pace.
import { useEffect, useState } from 'react';
import { PaperFold } from '../components/PaperFold';

import { afterStop, type TranslateState } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';

const TIER_NAMES: Record<string, string> = { quick: '快翻', standard: '标准', fine: '精翻', generative: '生成式嵌字' };

function clock(ms: number) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** 约 N 分钟 left, from the pace of the lines already saved; null until one batch has come back. */
export function remaining(state: TranslateState, now: number): string | null {
  const lines = state.lines ?? 0;
  const done = state.linesDone ?? 0;
  const begun = state.runStarted ?? 0;
  const batch = state.batchStarted ?? 0;
  if (!done || !begun || !batch || done >= lines) return null;
  const perLine = (batch - begun) / done;
  const left = (lines - done) * perLine - (now - batch);
  if (left < 60_000) return '不到 1 分钟';
  const minutes = Math.ceil(left / 60_000);
  return minutes < 60 ? `约 ${minutes} 分钟` : `约 ${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分`;
}

function pages(numbers: number[]) {
  if (!numbers.length) return '';
  const first = numbers[0];
  const last = numbers[numbers.length - 1];
  return first === last ? `第 ${first} 页` : `第 ${first}–${last} 页`;
}

export function TranslateProgress() {
  const wb = useWorkbench();
  const ed = useEditor();
  const { api } = ed;
  const state = wb.translate;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!state.running) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [state.running]);
  if (!state.running) return null;

  const lines = state.lines ?? 0;
  const done = state.linesDone ?? 0;
  const size = state.batchSize ?? 0;
  const received = Math.min(state.received ?? 0, size);
  // The generated lettering: after the text batches, or the whole run when every line already had
  // its translation (no text batch at all).
  const lettering = done >= lines && (state.total ?? 0) > (state.batches ?? 0);
  const share = lettering
    ? (state.done ?? 0) / Math.max(1, state.total ?? 1)
    : lines
      ? (done + received) / lines
      : 0;
  const batchPages = state.batchPages ?? [];
  const here = ed.detail ? batchPages.includes(ed.session.pages.findIndex((p) => p.id === ed.detail?.page.id) + 1) : false;
  const stage = !state.batchStarted
    ? '准备中'
    : received > 0
      ? `已收到 ${received}/${size} 句`
      : state.thinking
        ? '模型思考中'
        : '等待模型回复';
  const left = remaining(state, now);
  const stop = async () => {
    try {
      const reply = await api<TranslateState>('POST', '/api/translate/stop', { token: state.token });
      wb.setTranslate((prev) => afterStop(prev, reply));
    } catch (error) {
      wb.toast(error instanceof Error ? error.message : String(error), 'error');
    }
  };

  return (
    <section className="tp" role="status" aria-label="翻译进度">
      <div className="tp-head">
        <PaperFold size={14} label="正在翻译" />
        <span className="tp-title">正在翻译</span>
        {state.tier && <span className="tp-tier">{TIER_NAMES[state.tier] ?? state.tier}</span>}
        <button type="button" className="tp-stop" onClick={() => void stop()} title="停止翻译；已保存的批次会保留">
          停止
        </button>
      </div>
      <div className="tp-count">
        {lettering ? (
          <span className="tp-big num">
            {state.done ?? 0}
            <span className="tp-of"> / {state.total ?? 0}</span>
          </span>
        ) : (
          <span className="tp-big num">
            {done}
            <span className="tp-of"> / {lines} 句已保存</span>
          </span>
        )}
        <span className="tp-left">{left ?? (lines && !done ? '第一批回来后估算剩余时间' : '')}</span>
      </div>
      <div
        className="tp-bar"
        role="progressbar"
        aria-label="翻译进度"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(share * 100)}
      >
        <span className="tp-fill" style={{ width: `${Math.min(100, share * 100)}%` }} />
        {!lettering && lines > 0 && received > 0 && (
          <span className="tp-saved" style={{ width: `${Math.min(100, (done / lines) * 100)}%` }} />
        )}
      </div>
      <div className="tp-foot">
        {lettering ? (
          <span>{state.message}</span>
        ) : (
          <>
            {(state.batches ?? 0) > 0 && (
              <span className="num">
                第 {state.batchIndex ?? 0}/{state.batches} 批
              </span>
            )}
            {batchPages.length > 0 && <span>{pages(batchPages)}</span>}
            <span className={`tp-stage ${state.thinking && !received ? 'thinking' : ''}`}>{stage}</span>
            {state.batchStarted ? <span className="num tp-clock">{clock(now - state.batchStarted)}</span> : null}
            {state.batchPageId != null && !here && (
              <button type="button" className="tp-go" onClick={() => void ed.goToPage(state.batchPageId as number)}>
                看这几页
              </button>
            )}
          </>
        )}
      </div>
    </section>
  );
}
