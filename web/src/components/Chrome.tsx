// Small pieces of window chrome: the 28px vertical index, the 26px status bar, sheets and toasts.
import { useEffect, useId, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Icon } from './Icon';

export interface IndexItem {
  key: string;
  label: string;
  title?: string;
  disabled?: boolean;
}

/** 工艺 3 — 28px 竖排出版索引条 (writing-mode: vertical-rl). */
export function VerticalIndex({
  items,
  current,
  onSelect,
  foot,
}: {
  items: IndexItem[];
  current: string;
  onSelect: (key: string) => void;
  foot?: string;
}) {
  // A room open over the page (识别结果, 角色) holds the way out too: a press points at it.
  const locked = useSheetOpen();
  return (
    <nav className="v-index" aria-label="索引" data-locked={locked ? '' : undefined}>
      {items.map((item, i) => (
        <button
          key={item.key}
          type="button"
          aria-current={item.key === current}
          title={item.title}
          disabled={item.disabled}
          tabIndex={locked ? -1 : undefined}
          onClick={() => (locked ? nudgeSheet() : onSelect(item.key))}
        >
          <span className="vi-no">{String(i + 1).padStart(2, '0')}</span>
          <span className="vi-label">{item.label}</span>
        </button>
      ))}
      {foot && <span className="vi-foot">{foot}</span>}
    </nav>
  );
}

export function StatusBar({ children }: { children: ReactNode }) {
  return (
    <footer className="statusbar" role="status">
      {children}
    </footer>
  );
}

// The sheets open now, newest last. While any is open the way out of the page (the title bar's
// breadcrumb, steps and search; Ctrl+K and the navigation keys) waits, and a press outside the
// sheet points at it instead of closing it: nothing typed or chosen is lost to a stray click.
const openSheets: HTMLElement[] = [];
const sheetListeners = new Set<() => void>();
const nudges = new WeakMap<HTMLElement, number>();

const FOCUSABLE = [
  'a[href]', 'button:not([disabled])', 'input:not([disabled]):not([type="hidden"])', 'select:not([disabled])',
  'textarea:not([disabled])', '[tabindex]:not([tabindex="-1"])', '[contenteditable="true"]',
].join(',');

function focusables(root: HTMLElement): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(FOCUSABLE)].filter((el) => el.getClientRects().length > 0);
}

/** A sheet, or a room over the page (识别结果, 角色), holds the page while it is shown: put the
 *  returned ref on its outermost element. Keyboard focus moves into it, Tab and Shift+Tab stay
 *  inside it (the topmost one), and focus goes back where it was when it closes. */
export function useHold() {
  const [el, setEl] = useState<HTMLElement | null>(null);
  useEffect(() => {
    if (!el) return;
    openSheets.push(el);
    sheetListeners.forEach((listener) => listener());
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // Focus the dialog itself (not its first button, which may be the one that discards): Tab then
    // walks its controls. A sheet that puts the cursor somewhere itself keeps that.
    const frame = requestAnimationFrame(() => {
      if (el.contains(document.activeElement)) return;
      if (!el.hasAttribute('tabindex')) el.tabIndex = -1;
      el.dataset.trap = '';
      el.focus({ preventScroll: true });
    });
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Tab' || openSheets[openSheets.length - 1] !== el) return;
      const items = focusables(el);
      const active = document.activeElement;
      if (!items.length) {
        event.preventDefault();
        el.focus({ preventScroll: true });
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      if (!el.contains(active) || active === el) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && active === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      cancelAnimationFrame(frame);
      document.removeEventListener('keydown', onKey, true);
      const at = openSheets.lastIndexOf(el);
      if (at >= 0) openSheets.splice(at, 1);
      window.clearTimeout(nudges.get(el));
      delete el.dataset.nudge;
      sheetListeners.forEach((listener) => listener());
      // Back where it was, unless closing it moved the cursor somewhere on purpose.
      requestAnimationFrame(() => {
        const now = document.activeElement;
        const lost = !now || now === document.body || !now.isConnected || el.contains(now);
        if (lost && before?.isConnected) before.focus({ preventScroll: true });
      });
    };
  }, [el]);
  return setEl;
}

/** True while a sheet is open anywhere in the window. */
export function useSheetOpen() {
  return useSyncExternalStore(
    (listener) => {
      sheetListeners.add(listener);
      return () => sheetListeners.delete(listener);
    },
    () => openSheets.length > 0,
  );
}

/** Point at the open sheet: its frame darkens for a moment, without moving (0ms in, 0ms out). */
export function nudgeSheet() {
  const el = openSheets[openSheets.length - 1];
  if (!el) return;
  window.clearTimeout(nudges.get(el));
  el.dataset.nudge = '';
  nudges.set(el, window.setTimeout(() => delete el.dataset.nudge, 700));
}

export function Sheet({
  eyebrow,
  title,
  detail,
  children,
  footer,
  onClose,
  labelledBy,
  wide = false,
  dock = false,
  lightDismiss = false,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  detail?: ReactNode;
  children?: ReactNode;
  footer?: ReactNode;
  onClose?: () => void;
  labelledBy?: string;
  /** The translation and export sheets: room for cards and prompts. */
  wide?: boolean;
  /** Docked at the right over the inspector, the page left in view (拟声词: edited in place). */
  dock?: boolean;
  /** Read-only sheets (操作指南, 翻译记录): a press outside closes them. Any other sheet stays,
   *  so a stray click never throws away what is being typed or chosen. */
  lightDismiss?: boolean;
}) {
  const ownId = useId();
  const titleId = labelledBy ?? `sheet-title-${ownId}`;
  const hold = useHold();
  useEffect(() => {
    if (!onClose) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        // Esc held down repeats itself: only the press counts, so holding it never answers a
        // question it raised (放弃修改？) on the user's behalf.
        if (!event.repeat) onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div
      className={`scrim ${dock ? 'dock' : ''}`}
      onMouseDown={(event) => {
        if (dock || event.target !== event.currentTarget) return;
        if (lightDismiss && onClose) onClose();
        else nudgeSheet();
      }}
    >
      <section ref={hold} className={`sheet ${wide ? 'wide' : ''} ${dock ? 'dock' : ''}`} role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="sheet-head">
          {eyebrow}
          <h2 id={titleId}>{title}</h2>
          {detail && <p>{detail}</p>}
          {onClose && (
            <button type="button" className="icon-btn absolute right-3 top-3" aria-label="关闭" onClick={onClose}>
              <Icon name="close" size={14} />
            </button>
          )}
        </div>
        {children && <div className="sheet-body">{children}</div>}
        {footer && <div className="sheet-foot">{footer}</div>}
      </section>
    </div>
  );
}

/** 放弃…？ — asked before closing throws away work that is not saved anywhere yet. */
export function AskDiscard({ eyebrow, title, detail, keep, onKeep, onDiscard }: {
  eyebrow?: ReactNode;
  title: string;
  detail: string;
  /** The button that goes back to the work (it has the focus, so Enter is the safe answer). */
  keep: string;
  onKeep: () => void;
  onDiscard: () => void;
}) {
  return (
    <Sheet eyebrow={eyebrow} title={title} detail={detail} onClose={onKeep}
      footer={
        <>
          <button type="button" className="btn btn-quiet" autoFocus onClick={onKeep}>{keep}</button>
          <button type="button" className="btn btn-danger" onClick={onDiscard}>放弃</button>
        </>
      }
    />
  );
}

/** Leaving the chapter stopped at a change that is not saved: stay (the safe answer, focused),
 *  try the save again, or leave without it. Nothing is given up unless asked here. */
export function LeaveAsk({ reason, details, onAnswer }: {
  reason: 'refused' | 'slow';
  details: string[];
  onAnswer: (choice: 'stay' | 'retry' | 'discard') => void;
}) {
  const refused = reason === 'refused';
  return (
    <Sheet
      title={refused ? '有一处修改没有保存' : '上一处修改还在保存'}
      detail={refused
        ? `${details.join('') || '有一处修改没有保存成功。'}现在离开会丢掉它。`
        : '本地服务暂时没有回应。可以再等一等，也可以放弃这处修改离开。'}
      onClose={() => onAnswer('stay')}
      footer={
        <>
          <button type="button" className="btn btn-quiet" autoFocus onClick={() => onAnswer('stay')}>继续修改</button>
          <button type="button" className="btn" onClick={() => onAnswer('retry')}>{refused ? '重试保存' : '再等一等'}</button>
          <button type="button" className="btn btn-danger" onClick={() => onAnswer('discard')}>放弃修改并离开</button>
        </>
      }
    />
  );
}

export interface ToastItem {
  id: number;
  text: string;
  kind: 'info' | 'error';
}

export function Toasts({ items, dismiss }: { items: ToastItem[]; dismiss: (id: number) => void }) {
  return (
    <div className="toasts" aria-live="polite">
      {items.map((toast) => (
        <div key={toast.id} className={`toast ${toast.kind === 'error' ? 'error' : ''}`} role={toast.kind === 'error' ? 'alert' : 'status'}>
          {toast.kind === 'error' && <Icon name="alert" size={14} style={{ color: 'var(--accent-primary)' }} />}
          <span>{toast.text}</span>
          <button type="button" aria-label="关闭提示" onClick={() => dismiss(toast.id)}>
            <Icon name="close" size={12} />
          </button>
        </div>
      ))}
    </div>
  );
}

export function Eyebrow({ no, zh, en, ruled = false }: { no: string; zh: string; en: string; ruled?: boolean }) {
  return (
    <div className={`eyebrow ${ruled ? 'ruled' : ''}`}>
      <span className="eb-no">{no}</span>
      <span className="eb-zh">{zh}</span>
      <span className="eb-sl">//</span>
      <span className="eb-en">{en}</span>
    </div>
  );
}
