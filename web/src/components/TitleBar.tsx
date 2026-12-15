// 36px frameless title bar. Empty areas drag the native window (system move loop: Aero Snap and
// drag-to-restore included); a double press toggles maximise; controls never start a drag.
import { useRef, type ReactNode } from 'react';
import { shell } from '../lib/shell';
import type { Theme } from '../lib/types';
import { nudgeSheet, useSheetOpen } from './Chrome';
import { Icon } from './Icon';
import { LeafTabs } from './LeafTabs';
import { SealMark } from './SealMark';
import { SealToggle } from './SealToggle';
import { WindowControls } from './WindowControls';

const INTERACTIVE = 'button, a, input, textarea, select, [role="tab"], [data-no-drag]';

export function TitleBar({
  context,
  theme,
  onTheme,
  themeInstant,
  autoContinue,
  onAutoContinue,
  onSearch,
  onSettings,
  showControls,
  maximized,
}: {
  context: ReactNode;
  theme: Theme;
  onTheme: (theme: Theme) => void;
  themeInstant: React.RefObject<boolean>;
  autoContinue: boolean;
  onAutoContinue: (on: boolean) => void;
  onSearch: () => void;
  onSettings: () => void;
  showControls: boolean;
  maximized: boolean;
}) {
  const ref = useRef<HTMLElement>(null);
  // While a sheet is open the way out waits: a press on the breadcrumb, the steps or the search
  // points at the sheet instead (its unsaved choices stay). Theme and window controls still work.
  const locked = useSheetOpen();
  const stop = (event: React.MouseEvent) => {
    // Empty title bar still moves the window; only the controls that lead away wait.
    if (!(event.target as HTMLElement).closest(INTERACTIVE)) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.type === 'mousedown') nudgeSheet();
  };
  const hold = locked ? { 'data-locked': '', onMouseDownCapture: stop, onClickCapture: stop } : {};

  const onMouseDown = (event: React.MouseEvent) => {
    if (event.button !== 0 || (event.target as HTMLElement).closest(INTERACTIVE)) return;
    event.preventDefault();
    if (event.detail >= 2) void shell.toggleMaximize();
    else void shell.startDrag();
  };

  return (
    <header ref={ref} className="titlebar" onMouseDown={onMouseDown}>
      <div className="tb-brand">
        <SealMark />
        <span className="tb-name">漫譯工作台</span>
        <span className="tb-sub">COMIC WORKBENCH</span>
      </div>
      <span className="tb-rule" />
      <div className="tb-way flex min-w-0 flex-1 items-center self-stretch" {...hold}>{context}</div>
      <div className="tb-actions">
        <button type="button" className="tb-search" onClick={onSearch} title="搜索命令与最近工程（Ctrl+K）"
          tabIndex={locked ? -1 : undefined} {...hold}>
          <Icon name="search" size={13} />
          <span>搜索命令…</span>
          <span className="kbd">Ctrl K</span>
        </button>
        <SealToggle on={autoContinue} onChange={onAutoContinue} />
        <LeafTabs<Theme>
          label="主题"
          variant="serif"
          value={theme}
          instantRef={themeInstant}
          onChange={(value) => onTheme(value)}
          options={[
            { value: 'light', label: '原稿', title: '日间原稿风（Ctrl+Shift+T）' },
            { value: 'dark', label: '墨韻', title: '夜间爱藏风（Ctrl+Shift+T）' },
          ]}
        />
        <button type="button" className="icon-btn tb-settings" onClick={onSettings} aria-label="设置" title="设置（Ctrl+,）"
          tabIndex={locked ? -1 : undefined} {...hold}>
          <Icon name="settings" size={15} />
        </button>
      </div>
      {showControls && <WindowControls maximized={maximized} />}
    </header>
  );
}
