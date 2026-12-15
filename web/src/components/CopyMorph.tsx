// ui-moments · copy-morph (gallery/originals/actions.html L121-133, L231-236): the clip folds away and
// a check is drawn in its place, the label turns over to 已复制, and both come back after 1.4s.
// Pressed from the keyboard the change lands at once (0ms), as every keyed change here does.
import { useEffect, useRef, useState } from 'react';
import { keyedLast } from '../lib/hotkeys';

export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    // Older WebView2 without clipboard permission: the hidden-textarea route still works.
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    return ok;
  }
}

export function CopyMorph({
  text,
  label,
  done = '已复制',
  onCopied,
  className = '',
  disabled,
  autoFocus,
}: {
  text: string | (() => string);
  label: string;
  done?: string;
  onCopied?: () => void;
  className?: string;
  disabled?: boolean;
  autoFocus?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const [instant, setInstant] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = async () => {
    const keyed = keyedLast();
    const ok = await copyText(typeof text === 'function' ? text() : text);
    if (!ok) return;
    setInstant(keyed);
    setCopied(true);
    onCopied?.();
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setCopied(false), 1400);
  };

  return (
    <button
      type="button"
      className={`btn copy-morph ${className}`}
      data-done={copied ? '' : undefined}
      data-instant={instant ? '' : undefined}
      disabled={disabled}
      autoFocus={autoFocus}
      onClick={() => void copy()}
    >
      <span className="cm-icon" aria-hidden="true">
        <svg className="cm-clip" viewBox="0 0 20 20">
          <rect x="6.5" y="6.5" width="10" height="10" rx="1" />
          <path d="M13.5 6.5V4.5a1 1 0 0 0-1-1H4.5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h2" />
        </svg>
        <svg className="cm-check" viewBox="0 0 20 20">
          <path d="M4.5 10.5l3.5 3.5 7.5-8" />
        </svg>
      </span>
      <span className="cm-swap">
        <span>{label}</span>
        <span aria-hidden="true">{done}</span>
      </span>
      <span className="sr-only" aria-live="polite">{copied ? done : ''}</span>
    </button>
  );
}
