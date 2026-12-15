// ui-moments · leaf-tabs (gallery/originals/index.html L445-458): the selected leaf turns over
// like a page when chosen with the pointer, and jumps in 0ms when chosen from the keyboard.
import { useLayoutEffect, useRef, type ReactNode } from 'react';

export interface LeafOption<T extends string> {
  value: T;
  label: ReactNode;
  title?: string;
}

const motionOK = () => !window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function LeafTabs<T extends string>({
  options,
  value,
  onChange,
  label,
  variant = '',
  instantRef,
}: {
  options: LeafOption<T>[];
  value: T;
  onChange: (value: T, viaKeyboard: boolean) => void;
  label: string;
  variant?: string;
  /** Set to true by a caller whose change came from a shortcut, so the leaf moves in 0ms. */
  instantRef?: React.RefObject<boolean>;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const leafRef = useRef<HTMLSpanElement>(null);
  const previous = useRef<{ index: number; left: number; width: number } | null>(null);
  const viaPointer = useRef(false);
  const flip = useRef<Animation | null>(null);
  const index = Math.max(0, options.findIndex((o) => o.value === value));

  useLayoutEffect(() => {
    const list = listRef.current;
    const leaf = leafRef.current;
    if (!list || !leaf) return;
    const place = () => {
      const tab = list.querySelectorAll<HTMLElement>('[role="tab"]')[index];
      if (!tab) return null;
      leaf.style.width = `${tab.offsetWidth}px`;
      leaf.style.transform = `translateX(${tab.offsetLeft - 2}px)`;
      return { index, left: tab.offsetLeft - 2, width: tab.offsetWidth };
    };
    const from = previous.current;
    const to = place();
    flip.current?.cancel();
    const animate = viaPointer.current && !instantRef?.current && motionOK();
    if (from && to && from.index !== to.index && animate) {
      const turn = to.index > from.index ? -180 : 180;
      flip.current = leaf.animate(
        [
          { transform: `translateX(${from.left}px) rotateY(0deg)`, width: `${from.width}px`, filter: 'brightness(1)' },
          {
            transform: `translateX(${(from.left + to.left) / 2}px) translateZ(8px) rotateY(${turn / 2}deg) scaleY(1.06)`,
            offset: 0.5,
            filter: 'brightness(.88)',
          },
          { transform: `translateX(${to.left}px) rotateY(${turn}deg)`, width: `${to.width}px`, filter: 'brightness(1)' },
        ],
        { duration: 240, easing: 'cubic-bezier(.45,.05,.25,1)' },
      );
    }
    previous.current = to;
    viaPointer.current = false;
    if (instantRef) instantRef.current = false;
  });

  useLayoutEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      const tab = list.querySelectorAll<HTMLElement>('[role="tab"]')[index];
      const leaf = leafRef.current;
      if (tab && leaf) {
        leaf.style.width = `${tab.offsetWidth}px`;
        leaf.style.transform = `translateX(${tab.offsetLeft - 2}px)`;
        previous.current = { index, left: tab.offsetLeft - 2, width: tab.offsetWidth };
      }
    });
    observer.observe(list);
    return () => observer.disconnect();
  }, [index]);

  const choose = (next: number, keyboard: boolean) => {
    if (next === index) return;
    viaPointer.current = !keyboard;
    onChange(options[next].value, keyboard);
  };

  return (
    <div
      ref={listRef}
      className={`leaf-tabs ${variant}`}
      role="tablist"
      aria-label={label}
      onKeyDown={(event) => {
        const last = options.length - 1;
        const next = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: last }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        const target = (next + options.length) % options.length;
        choose(target, true);
        listRef.current?.querySelectorAll<HTMLElement>('[role="tab"]')[target]?.focus();
      }}
    >
      <span ref={leafRef} className="leaf" aria-hidden="true" />
      {options.map((option, i) => (
        <button
          key={option.value}
          type="button"
          role="tab"
          aria-selected={i === index}
          tabIndex={i === index ? 0 : -1}
          title={option.title}
          onClick={(event) => choose(i, event.detail === 0)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}
