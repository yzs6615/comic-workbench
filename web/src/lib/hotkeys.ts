import { useEffect, useRef } from 'react';

/**
 * "Ctrl+Shift+T" → handler. Keyboard actions run instantly: no animation is ever attached.
 * A handler that returns `false` leaves the key alone (the browser or a text field keeps it).
 */
// Which hand moved last. A change that follows the keyboard lands in 0ms (no transition, no pop);
// only what follows the mouse may animate.
let lastKey = -Infinity;
let lastPointer = -Infinity;
window.addEventListener('keydown', () => { lastKey = performance.now(); }, true);
window.addEventListener('pointerdown', () => { lastPointer = performance.now(); }, true);
export const keyedLast = () => lastKey > lastPointer;

export type KeyMap = Record<string, (event: KeyboardEvent) => void | boolean>;

export function comboOf(event: KeyboardEvent): string {
  const parts: string[] = [];
  if (event.ctrlKey || event.metaKey) parts.push('Ctrl');
  if (event.altKey) parts.push('Alt');
  if (event.shiftKey) parts.push('Shift');
  let key = event.key;
  if (key === ' ') key = 'Space';
  else if (key.length === 1) key = key.toUpperCase();
  parts.push(key);
  return parts.join('+');
}

export function isTyping(target: EventTarget | null) {
  const el = target as HTMLElement | null;
  if (!el || !el.tagName) return false;
  if (el.isContentEditable || ['TEXTAREA', 'SELECT'].includes(el.tagName)) return true;
  if (el.tagName !== 'INPUT') return false;
  const type = (el as HTMLInputElement).type;
  return !['checkbox', 'radio', 'button', 'range', 'submit'].includes(type);
}

export function useHotkeys(map: KeyMap, enabled = true) {
  const ref = useRef(map);
  ref.current = map;
  useEffect(() => {
    if (!enabled) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.isComposing || event.defaultPrevented) return;
      const combo = comboOf(event);
      const handler = ref.current[combo];
      if (!handler) return;
      // Plain keys stay with text fields; chords and function keys always reach the app.
      if (isTyping(event.target) && !combo.includes('Ctrl') && !combo.includes('Alt') && !/^F\d+$/.test(combo)) return;
      if (handler(event) !== false) event.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [enabled]);
}
