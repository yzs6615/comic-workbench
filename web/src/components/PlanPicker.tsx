// ui-moments · plan-picker (gallery/originals/inputs.html L195-205, L316-325), redrawn for the
// manuscript: square-cut cards (2px), a 1.5px ink frame that slides to the chosen card with a
// vermilion seal in its corner. Chosen with the pointer the frame slides (200ms); chosen from the
// keyboard it is there at once (0ms).
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { keyedLast } from '../lib/hotkeys';

export interface PlanOption<T extends string> {
  value: T;
  name: ReactNode;
  note?: ReactNode;
  mark?: ReactNode;
  title?: string;
}

const motionOK = () => !window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function PlanPicker<T extends string>({
  options,
  value,
  onChange,
  label,
  columns = options.length,
  className = '',
  disabled = false,
}: {
  options: PlanOption<T>[];
  value: T;
  onChange: (value: T) => void;
  label: string;
  columns?: number;
  className?: string;
  /** Held while what was chosen is in use (an export under way): seen, focusable, not changed. */
  disabled?: boolean;
}) {
  const root = useRef<HTMLDivElement>(null);
  const ring = useRef<HTMLSpanElement>(null);
  const placed = useRef(false);
  const [instant, setInstant] = useState(true);
  const index = Math.max(0, options.findIndex((o) => o.value === value));

  // The frame follows the chosen card's own box, so wrapped grids (3×3) work as well as a row.
  useLayoutEffect(() => {
    const list = root.current;
    const frame = ring.current;
    if (!list || !frame) return;
    const place = () => {
      const card = list.querySelectorAll<HTMLElement>('.plan-card')[index];
      if (!card) return;
      frame.style.width = `${card.offsetWidth}px`;
      frame.style.height = `${card.offsetHeight}px`;
      frame.style.transform = `translate(${card.offsetLeft}px, ${card.offsetTop}px)`;
    };
    place();
    placed.current = true;
    const observer = new ResizeObserver(place);
    observer.observe(list);
    return () => observer.disconnect();
  }, [index, options.length]);

  const choose = (next: T, viaKeyboard: boolean) => {
    if (disabled) return;
    setInstant(viaKeyboard || !motionOK() || !placed.current);
    onChange(next);
  };

  const onKey = (event: React.KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowDown: columns, ArrowLeft: -1, ArrowUp: -columns }[event.key];
    if (step === undefined) return;
    event.preventDefault();
    if (disabled) return;
    const target = Math.min(options.length - 1, Math.max(0, index + step));
    if (target === index) return;
    choose(options[target].value, true);
    root.current?.querySelectorAll<HTMLElement>('.plan-card')[target]?.focus();
  };

  return (
    <div
      ref={root}
      className={`plans ${className}`}
      role="radiogroup"
      aria-label={label}
      aria-disabled={disabled || undefined}
      style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
      data-instant={instant ? '' : undefined}
      onKeyDown={onKey}
    >
      <span ref={ring} className="plan-ring" aria-hidden="true" />
      {options.map((option, i) => (
        <button
          key={option.value}
          type="button"
          role="radio"
          className="plan-card"
          aria-checked={i === index}
          tabIndex={i === index ? 0 : -1}
          title={option.title}
          onClick={() => choose(option.value, keyedLast())}
        >
          {option.mark && <span className="plan-mark" aria-hidden="true">{option.mark}</span>}
          <b>{option.name}</b>
          {option.note && <small>{option.note}</small>}
        </button>
      ))}
    </div>
  );
}
