// ui-moments · step-track (gallery/originals/gestures.html L324-329) as the five-step FlowBar:
// 导入 → 找对白 → 翻译 → 校对 → 导出. Progress advances in 180ms ease-out — after a mouse action;
// after a keystroke (Ctrl+Z, Ctrl+Enter, typing…) it lands in 0ms.
import { useEffect, useRef, useState } from 'react';
import { keyedLast } from '../lib/hotkeys';

export interface StepState {
  name: string;
  done: boolean;
}

export function StepTrack({ steps, current, onOpen, open = null }: {
  steps: StepState[];
  current: number | null;
  /** The desktop window's FlowBar: each step opens its menu. Without it the track only shows progress. */
  onOpen?: (index: number, button: HTMLButtonElement) => void;
  open?: number | null;
}) {
  const last = useRef(current);
  const [pop, setPop] = useState(false);
  const signature = `${current}:${steps.map((s) => (s.done ? 1 : 0)).join('')}`;
  const [seen, setSeen] = useState(signature);
  const [instant, setInstant] = useState(false);
  if (seen !== signature) {
    setSeen(signature);
    setInstant(keyedLast());
  }

  useEffect(() => {
    if (last.current !== current) {
      last.current = current;
      if (instant) return;
      setPop(true);
      const timer = setTimeout(() => setPop(false), 200);
      return () => clearTimeout(timer);
    }
  }, [current, instant]);

  return (
    <div
      className="steps"
      data-instant={instant ? '' : undefined}
      {...(onOpen
        ? { role: 'group', 'aria-label': `章节流程，${current === null ? '全部完成' : `下一步：${steps[current]?.name}`}` }
        : {
            role: 'progressbar',
            'aria-label': '章节流程',
            'aria-valuemin': 0,
            'aria-valuemax': steps.length,
            'aria-valuenow': steps.filter((s) => s.done).length,
            'aria-valuetext': current === null ? '全部完成' : `下一步：${steps[current]?.name}`,
          })}
    >
      {steps.map((step, index) => {
        const state = index === current ? 'current' : step.done ? 'done' : 'todo';
        return (
          <span key={step.name} className="contents">
            {index > 0 && (
              <span className="step-link" style={{ '--f': steps[index - 1].done ? 1 : 0 } as React.CSSProperties} />
            )}
            {onOpen ? (
              <button
                type="button"
                className="step"
                data-state={state}
                data-pop={pop && state === 'current' ? '' : undefined}
                aria-haspopup="menu"
                aria-expanded={open === index}
                aria-label={`${step.name}${state === 'current' ? '（下一步）' : step.done ? '（已完成）' : ''}`}
                title={`${step.name}：点按展开菜单`}
                onClick={(event) => onOpen(index, event.currentTarget)}
              >
                <span className="dot" />
                <span className="idx">{String(index + 1).padStart(2, '0')}</span>
                {step.name}
              </button>
            ) : (
              <span className="step" data-state={state} data-pop={pop && state === 'current' ? '' : undefined}>
                <span className="dot" />
                <span className="idx">{String(index + 1).padStart(2, '0')}</span>
                {step.name}
              </span>
            )}
          </span>
        );
      })}
    </div>
  );
}
