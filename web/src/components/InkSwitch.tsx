// ui-moments · ink-switch (gallery/originals/index.html L386-396), tuned to 160ms and the token palette.
// Pointer toggles splash ink from the knob; keyboard toggles are instant (0ms), and so is any
// change made elsewhere (a shortcut such as T, or the server's reply).
import { useEffect, useRef, useState } from 'react';

const motionOK = () => !window.matchMedia('(prefers-reduced-motion: reduce)').matches;

export function InkSwitch({
  checked,
  onChange,
  label,
  id,
  disabled,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
  id?: string;
  disabled?: boolean;
}) {
  const ref = useRef<HTMLButtonElement>(null);
  const [instant, setInstant] = useState(false);
  const [shown, setShown] = useState(checked);
  const byPointer = useRef(false);
  const motions = useRef<Animation[]>([]);

  // A new value that this switch's own pointer click did not ask for lands in 0ms.
  if (checked !== shown) {
    setShown(checked);
    setInstant(!byPointer.current);
    byPointer.current = false;
  }

  useEffect(() => () => motions.current.forEach((m) => m.cancel()), []);

  const toggle = (event: React.MouseEvent<HTMLButtonElement>) => {
    const keyboard = event.detail === 0;
    const next = !checked;
    setInstant(keyboard);
    byPointer.current = !keyboard;
    onChange(next);
    motions.current.forEach((m) => m.cancel());
    motions.current = [];
    const el = ref.current;
    if (!el || keyboard || !motionOK()) return;
    const knob = el.querySelector<HTMLElement>('.ink-knob');
    if (knob) {
      motions.current.push(
        knob.animate(
          [{ scale: '1 1' }, { scale: '1.22 .86', offset: 0.35 }, { scale: '.96 1.04', offset: 0.7 }, { scale: '1 1' }],
          { duration: 200, easing: 'cubic-bezier(.3,.7,.4,1)' },
        ),
      );
    }
    if (next) {
      el.querySelectorAll<HTMLElement>('.ink-splash i').forEach((drop, index) => {
        const angle = ((-60 + index * 60) * Math.PI) / 180;
        const x = Math.cos(angle) * (9 + index * 2);
        const y = Math.sin(angle) * 6;
        motions.current.push(
          drop.animate(
            [
              { opacity: 1, transform: 'translate(0,0) scale(1)' },
              { opacity: 1, transform: `translate(${x}px,${y}px) scale(.9)`, offset: 0.55 },
              { opacity: 0, transform: `translate(${x * 1.25}px,${y * 1.25}px) scale(0)` },
            ],
            { duration: 220, delay: 20 + index * 15, easing: 'cubic-bezier(.2,.8,.3,1)' },
          ),
        );
      });
    }
  };

  return (
    <button
      ref={ref}
      id={id}
      type="button"
      role="switch"
      className="ink"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      data-instant={instant ? '' : undefined}
      onClick={toggle}
    >
      <span className="ink-fill" aria-hidden="true" />
      <span className="ink-splash" aria-hidden="true">
        <i />
        <i />
        <i />
      </span>
      <span className="ink-knob" aria-hidden="true" />
    </button>
  );
}
