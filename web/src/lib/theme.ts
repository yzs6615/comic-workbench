import type { Theme } from './types';

/**
 * Switch palettes in one frame. Every colour is a CSS variable, so flipping the root attribute
 * repaints everything at once; transitions are suspended for that frame so nothing cross-fades.
 */
export function paintTheme(theme: Theme) {
  const root = document.documentElement;
  if (root.dataset.theme === theme) return;
  root.classList.add('theme-switching');
  root.dataset.theme = theme;
  void root.offsetWidth; // flush styles with transitions off
  requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('theme-switching')));
}

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

export function paintLarge(large: boolean) {
  document.documentElement.dataset.large = String(large);
}
