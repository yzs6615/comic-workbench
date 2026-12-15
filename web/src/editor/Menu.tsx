// A popover menu: the canvas and page right-click menus, and the inspector's small menus.
// Opens and closes in 0ms; arrow keys move, Enter chooses, Esc closes. Submenus of the desktop
// menus are shown as labelled groups, so every action is one click away.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';

export type MenuEntry =
  | { label: string; onSelect: () => void; hint?: string; disabled?: boolean; danger?: boolean; checked?: boolean }
  | { heading: string }
  | 'sep';

export function Menu({
  x,
  y,
  entries,
  onClose,
  label,
  anchor,
  owner,
}: {
  x: number;
  y: number;
  entries: MenuEntry[];
  onClose: () => void;
  label: string;
  /** For a menu opened from a button: placed under it, right-aligned when near the edge. */
  anchor?: DOMRect;
  /** The button that opened the menu: pressing it again is its own toggle, not a click away. */
  owner?: HTMLElement | null;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<{ left: number; top: number } | null>(null);
  const [active, setActive] = useState(-1);
  const items = entries
    .map((entry, index) => ({ entry, index }))
    .filter(({ entry }) => typeof entry === 'object' && 'label' in entry && !entry.disabled);

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const { width, height } = el.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    let left = anchor ? anchor.left : x;
    let top = anchor ? anchor.bottom + 4 : y;
    if (left + width > vw - 6) left = anchor ? Math.max(6, anchor.right - width) : Math.max(6, x - width);
    if (top + height > vh - 6) top = anchor ? Math.max(6, anchor.top - height - 4) : Math.max(6, vh - height - 6);
    setPlace({ left, top });
    // A hidden element cannot take focus: show it in place first, so the keys reach the menu.
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
    el.style.visibility = 'visible';
    el.focus({ preventScroll: true });
  }, [x, y, anchor]);

  useEffect(() => {
    const away = (event: Event) => {
      const target = event.target as Node;
      if (ref.current && !ref.current.contains(target) && !owner?.contains(target)) onClose();
    };
    const blur = () => onClose();
    // Esc closes the menu wherever the focus is, and goes no further (not to a sheet or the reader).
    const escape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || ref.current?.contains(event.target as Node)) return;
      event.preventDefault();
      event.stopPropagation();
      onClose();
    };
    window.addEventListener('keydown', escape, true);
    window.addEventListener('pointerdown', away, true);
    window.addEventListener('wheel', away, true);
    window.addEventListener('resize', blur);
    window.addEventListener('blur', blur);
    return () => {
      window.removeEventListener('keydown', escape, true);
      window.removeEventListener('pointerdown', away, true);
      window.removeEventListener('wheel', away, true);
      window.removeEventListener('resize', blur);
      window.removeEventListener('blur', blur);
    };
  }, [onClose, owner]);

  const choose = (entry: MenuEntry) => {
    if (typeof entry !== 'object' || !('label' in entry) || entry.disabled) return;
    onClose();
    entry.onSelect();
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    const at = items.findIndex((i) => i.index === active);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const step = event.key === 'ArrowDown' ? 1 : -1;
      const next = items[(at + step + items.length) % items.length];
      if (next) setActive(next.index);
    } else if (event.key === 'Home' || event.key === 'End') {
      const next = event.key === 'Home' ? items[0] : items[items.length - 1];
      if (next) setActive(next.index);
    } else if (event.key === 'Enter' || event.key === ' ') {
      if (active >= 0) choose(entries[active]);
    } else if (event.key === 'Escape' || event.key === 'Tab') {
      onClose();
    } else {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  };

  return createPortal(
    <div
      ref={ref}
      className="menu"
      role="menu"
      aria-label={label}
      tabIndex={-1}
      style={place ?? { left: x, top: y, visibility: 'hidden' }}
      onKeyDown={onKeyDown}
      onContextMenu={(event) => event.preventDefault()}
    >
      {entries.map((entry, index) => {
        if (entry === 'sep') return <div key={index} className="menu-sep" role="separator" />;
        if ('heading' in entry) return <div key={index} className="menu-heading" role="presentation">{entry.heading}</div>;
        return (
          <button
            key={index}
            type="button"
            role={entry.checked === undefined ? 'menuitem' : 'menuitemcheckbox'}
            aria-checked={entry.checked}
            className={`menu-item ${entry.danger ? 'danger' : ''} ${active === index ? 'active' : ''}`}
            disabled={entry.disabled}
            tabIndex={-1}
            onPointerEnter={() => setActive(index)}
            onPointerLeave={() => setActive(-1)}
            onClick={() => choose(entry)}
          >
            <span className="menu-check" aria-hidden="true">{entry.checked ? '✓' : ''}</span>
            <span className="menu-label">{entry.label}</span>
            {entry.hint && <kbd className="menu-hint">{entry.hint}</kbd>}
          </button>
        );
      })}
    </div>,
    document.body,
  );
}

/** A button that opens a Menu under itself. */
export function MenuButton({
  label,
  entries,
  children,
  className = 'btn btn-sm btn-quiet',
  disabled,
  title,
}: {
  label: string;
  entries: () => MenuEntry[];
  children: ReactNode;
  className?: string;
  disabled?: boolean;
  title?: string;
}) {
  const [open, setOpen] = useState<DOMRect | null>(null);
  const ref = useRef<HTMLButtonElement>(null);
  return (
    <>
      <button
        ref={ref}
        type="button"
        className={className}
        aria-haspopup="menu"
        aria-expanded={Boolean(open)}
        disabled={disabled}
        title={title}
        onClick={() => setOpen(open ? null : ref.current!.getBoundingClientRect())}
      >
        {children}
      </button>
      {open && (
        <Menu
          x={open.left}
          y={open.bottom}
          anchor={open}
          owner={ref.current}
          entries={entries()}
          label={label}
          onClose={() => {
            setOpen(null);
          }}
        />
      )}
    </>
  );
}
