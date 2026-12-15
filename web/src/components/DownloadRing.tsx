// ui-moments · download-ring (gallery/originals/actions.html L154-166, L264-273), redrawn for the
// manuscript: the square-cut primary button folds into a square around a ring while the chapter
// is written, the arc follows the pages, and a check is drawn when the files are there. Started
// from the keyboard, the fold and the check land at once (0ms).
import { useLayoutEffect, useRef, useState } from 'react';
import { Icon } from './Icon';

export type RingState = 'idle' | 'loading' | 'done';

const ARC = 2 * Math.PI * 9;

export function DownloadRing({
  state,
  progress,
  label,
  busyLabel,
  doneLabel,
  onClick,
  disabled,
  instant,
  title,
}: {
  state: RingState;
  /** 0–1 while loading. */
  progress: number;
  label: string;
  busyLabel: string;
  doneLabel: string;
  onClick: () => void;
  disabled?: boolean;
  instant?: boolean;
  title?: string;
}) {
  const text = useRef<HTMLSpanElement>(null);
  const [width, setWidth] = useState<number | undefined>(undefined);

  // The open width is the label's own, so the fold has a width to travel from.
  useLayoutEffect(() => {
    if (text.current) setWidth(Math.ceil(text.current.scrollWidth) + 28);
  }, [label]);

  const folded = state !== 'idle';
  const shown = Math.min(1, Math.max(0, progress));
  return (
    <button
      type="button"
      className="btn btn-primary dl"
      data-state={state}
      data-instant={instant ? '' : undefined}
      style={{ width: folded ? 34 : width }}
      aria-disabled={state === 'loading' || undefined}
      aria-label={state === 'loading' ? busyLabel : state === 'done' ? doneLabel : label}
      disabled={disabled}
      title={title}
      onClick={() => state !== 'loading' && onClick()}
    >
      <span ref={text} className="dl-label">
        <Icon name="download" size={14} />
        {label}
      </span>
      <svg className="dl-ring" viewBox="0 0 24 24" aria-hidden="true">
        <circle className="track" cx="12" cy="12" r="9" />
        <circle className="bar" cx="12" cy="12" r="9" style={{ strokeDashoffset: ARC * (1 - shown) }} />
      </svg>
      <svg className="dl-check" viewBox="0 0 20 20" aria-hidden="true">
        <path d="M4.5 10.5l3.5 3.5 7.5-8" />
      </svg>
    </button>
  );
}
