import { useEffect, useRef, useState } from 'react';
import { LeaveAsk, nudgeSheet, StatusBar, Toasts, useSheetOpen, VerticalIndex, type IndexItem } from './components/Chrome';
import { CommandPalette } from './components/CommandPalette';
import { DropOverlay } from './components/DropOverlay';
import { Icon } from './components/Icon';
import { StepTrack } from './components/StepTrack';
import { FlowMenu } from './components/FlowMenu';
import { SettingsRoom } from './components/Settings';
import { TitleBar } from './components/TitleBar';
import { ResizeGrips } from './components/WindowControls';
import { useHotkeys } from './lib/hotkeys';
import { api } from './lib/api';
import { droppedPaths } from './lib/shell';
import { useWorkbench } from './store';
import { HomeView } from './views/HomeView';
import { BusySheet, ImportSheet } from './views/ImportSheets';
import { EditorView } from './editor/EditorView';
import { ReaderView } from './reader/ReaderView';
import { PaperFold } from './components/PaperFold';
import { afterStop, type TranslateState } from './lib/types';

const HOME_INDEX: IndexItem[] = [
  { key: 'recent', label: '目録', title: '最近打开' },
  { key: 'shelf', label: '書架', title: '作品书架' },
];
const PROJECT_INDEX: IndexItem[] = [
  { key: 'pages', label: '頁次', title: '页面' },
  { key: 'shelf', label: '書架', title: '作品书架' },
  { key: 'check', label: '檢査', title: '整章校对与跨页回改' },
];

/** How far the batch under way has come: translations back so far, else whether the model is still
 *  reasoning, and how long it has been out. A batch can take minutes; the clock shows it is alive. */
function BatchProgress({ state }: { state: TranslateState }) {
  const since = state.batchStarted ?? 0;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!since) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [since]);
  if (!since) return null;
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  const clock = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
  const size = state.batchSize ?? 0;
  const received = state.received ?? 0;
  const stage = received > 0 && size > 0 ? `已收到 ${received}/${size} 句` : state.thinking ? '模型思考中' : '等待模型回复';
  return (
    <span className="sb-batch" title="本批译文全部收到后一起保存">
      <span>{stage}</span>
      <span className="num sb-clock">{clock}</span>
    </span>
  );
}

export default function App() {
  const wb = useWorkbench();
  const stopScan = async () => {
    try {
      wb.setScan(await api('POST', '/api/session/scan/stop', { token: wb.scan.token }, { open: wb.session?.openId }));
    } catch (error) {
      wb.toast(error instanceof Error ? error.message : String(error), 'error');
    }
  };
  const stopTranslation = async () => {
    try {
      const reply = await api<TranslateState>('POST', '/api/translate/stop', { token: wb.translate.token }, { open: wb.session?.openId });
      wb.setTranslate((prev) => afterStop(prev, reply));
    } catch (error) {
      wb.toast(error instanceof Error ? error.message : String(error), 'error');
    }
  };
  // An open sheet holds the page: no shortcut, paste or drop leads away from what it is asking.
  const sheetOpen = useSheetOpen();
  const modal = Boolean(wb.busy || wb.leaving || wb.pending || wb.paletteOpen || wb.reviewing || sheetOpen);
  // Files dropped on the desktop window arrive with full paths from the shell. Like a drop in the
  // page, they wait while a sheet is open (its draft stays); an import that opens another chapter
  // settles what is typed first (store.runImport).
  useEffect(() => droppedPaths.on((paths) => {
    wb.setDragging(false);
    if (modal) {
      nudgeSheet();
      wb.toast('先完成或关闭当前打开的面板，再拖入文件。');
      return;
    }
    void wb.importPaths(paths);
  }), [modal, wb]);
  const openSettings = () => {
    if (wb.settings) return;
    if (sheetOpen) nudgeSheet();
    else if (!wb.busy && !wb.pending && !wb.leaving) {
      wb.setPaletteOpen(false);
      leaveReview(() => wb.setSettings('look'));
    }
  };
  // 整章校对 is open over the editor: leaving it asks first when a draft is unsaved.
  const leaveReview = (then?: () => void) => {
    if (wb.reviewing) window.dispatchEvent(new CustomEvent('cw:review-close', { detail: { then } }));
    else then?.();
  };
  const dragDepth = useRef(0);

  useHotkeys({
    'Ctrl+Shift+T': () => wb.toggleTheme(true),
    'Ctrl+Shift+L': () => wb.toggleLarge(),
    'Ctrl+,': openSettings,
    'Ctrl+K': () => {
      if (sheetOpen) nudgeSheet();
      else if (!wb.busy && !wb.pending && !wb.reviewing && !wb.leaving) wb.setPaletteOpen(!wb.paletteOpen);
    },
  });
  useHotkeys(
    {
      'Ctrl+I': () => void wb.importImages(),
      'Ctrl+Shift+I': () => void wb.importFolder(),
      'Ctrl+O': () => void wb.chooseProject(),
      'Ctrl+N': () => void wb.newProject(),
      // In the editor F6 runs the capsule's task (EditorView); elsewhere it moves to the next step.
      F6: () => {
        if (document.querySelector('.cap-main')) return false;
        document.querySelector<HTMLButtonElement>('[data-next]:not(:disabled), [data-primary]')?.focus();
      },
    },
    !modal,
  );

  // Ctrl+V anywhere outside a text field imports the clipboard's images as a new chapter.
  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => {
      const target = event.target;
      if (modal || (target instanceof Element && target.closest('input, textarea, [contenteditable="true"]'))) return;
      const files = Array.from(event.clipboardData?.files ?? []);
      event.preventDefault();
      void wb.pasteFiles(files);
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [modal, wb]);

  // Dragging files over the window: show the trim-line overlay. The desktop shell reads the full
  // paths on drop (server/shell.py); a plain browser cannot, so it explains the alternative.
  useEffect(() => {
    const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes('Files');
    const enter = (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth.current += 1;
      if (!modal) wb.setDragging(true);
    };
    const over = (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      if (event.dataTransfer) event.dataTransfer.dropEffect = modal ? 'none' : 'copy';
    };
    const leave = (event: DragEvent) => {
      if (!hasFiles(event)) return;
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (!dragDepth.current) wb.setDragging(false);
    };
    const drop = (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth.current = 0;
      wb.setDragging(false);
      if (!wb.inShell && !modal) wb.toast('浏览器预览拿不到拖入文件的完整路径，请用「导入图片…」或「导入文件夹…」。');
    };
    window.addEventListener('dragenter', enter);
    window.addEventListener('dragover', over);
    window.addEventListener('dragleave', leave);
    window.addEventListener('drop', drop);
    return () => {
      window.removeEventListener('dragenter', enter);
      window.removeEventListener('dragover', over);
      window.removeEventListener('dragleave', leave);
      window.removeEventListener('drop', drop);
    };
  }, [modal, wb]);

  const session = wb.view === 'project' ? wb.session : null;

  const reading = wb.view === 'reader' && wb.reading !== null;
  // The title bar's step menus (FlowBar): which step's menu is open, under its button.
  const [flowMenu, setFlowMenu] = useState<{ step: number; anchor: DOMRect; owner: HTMLElement } | null>(null);
  useEffect(() => setFlowMenu(null), [wb.view, wb.session?.path]);

  const context = reading ? (
    <div className="tb-context">
      <nav className="tb-crumb" aria-label="位置">
        <button type="button" onClick={() => void wb.closeReader('recent')}>首页</button>
        <Icon name="chevronRight" size={11} />
        <button type="button" onClick={() => wb.closeReader()}>作品书架</button>
        <Icon name="chevronRight" size={11} />
        <span className="here">双语阅读</span>
      </nav>
    </div>
  ) : session ? (
    <div className="tb-context">
      <nav className="tb-crumb" aria-label="位置">
        <button type="button" onClick={() => leaveReview(wb.goHome)}>首页</button>
        <Icon name="chevronRight" size={11} />
        <span className="here" title={session.path}>{session.name}</span>
      </nav>
      <span className="tb-rule" />
      <StepTrack
        steps={session.workflow.steps}
        current={session.workflow.currentStep}
        open={flowMenu?.step ?? null}
        onOpen={(step, button) => setFlowMenu(flowMenu?.step === step ? null : { step, anchor: button.getBoundingClientRect(), owner: button })}
      />
      {flowMenu && (
        <FlowMenu step={flowMenu.step} anchor={flowMenu.anchor} owner={flowMenu.owner} onClose={() => setFlowMenu(null)} />
      )}
    </div>
  ) : (
    <div className="tb-context">
      <nav className="tb-crumb" aria-label="位置">
        <span className="here">首页</span>
        {wb.session && (
          <>
            <span className="tb-sep">·</span>
            <button type="button" onClick={() => wb.setView('project')} title={wb.session.path}>
              返回「{wb.session.name}」
            </button>
          </>
        )}
      </nav>
    </div>
  );

  return (
    <div className="app">
      {/* Leaving under way (store.hold): the work being left takes no click, key or focus — the
          window, its title bar, the rail, the page, the status bar. The question about it stays. */}
      <div className="inert-wrap" inert={wb.leaving}>
      <TitleBar
        context={context}
        theme={wb.prefs.theme}
        onTheme={(theme) => wb.setTheme(theme)}
        themeInstant={wb.themeInstant}
        autoContinue={wb.prefs.autoContinue}
        onAutoContinue={(on) => void wb.savePrefs({ autoContinue: on })}
        onSearch={() => wb.setPaletteOpen(true)}
        onSettings={() => wb.setSettings('look')}
        showControls={wb.showWindowControls}
        maximized={wb.maximized}
      />
      <div className="app-body">
        {reading ? (
          <VerticalIndex
            items={HOME_INDEX}
            current="shelf"
            onSelect={(key) => void wb.closeReader(key as 'recent' | 'shelf')}
            foot="CW"
          />
        ) : session ? (
          <VerticalIndex
            items={PROJECT_INDEX}
            current={wb.reviewing ? 'check' : 'pages'}
            onSelect={(key) => {
              if (key === 'shelf') {
                leaveReview(() => {
                  wb.setHomeTab('shelf');
                  wb.goHome();
                });
              } else if (key === 'pages') {
                leaveReview();
              } else if (key === 'check' && !wb.reviewing) {
                window.dispatchEvent(new CustomEvent('cw:editor', { detail: 'review' }));
              }
            }}
            foot="CW"
          />
        ) : (
          <VerticalIndex items={HOME_INDEX} current={wb.homeTab} onSelect={(key) => wb.setHomeTab(key as 'recent' | 'shelf')} foot="CW" />
        )}
        <main className="app-main">
          {wb.bootError ? (
            <div className="boot-error">
              <Icon name="alert" size={18} />
              <p>{wb.bootError}</p>
            </div>
          ) : reading ? (
            <ReaderView />
          ) : session ? (
            // One editor per opening: the same chapter opened again (another window closed it, say)
            // starts afresh with its new opening, which every save names.
            <EditorView key={`${session.path}#${session.openId}`} />
          ) : (
            <HomeView />
          )}
        </main>
      </div>
      <StatusBar>
        {session && wb.translate.running ? (
          <span className="sb-item sb-scan" title={wb.translate.message}>
            <PaperFold size={14} label="正在翻译" />
            <span className="sb-progress">{wb.translate.message || '准备翻译…'}</span>
            <BatchProgress state={wb.translate} />
            <span className="num sb-count">{wb.translate.done ?? 0}/{wb.translate.total ?? 0}</span>
            <button type="button" className="sb-stop" onClick={() => void stopTranslation()} title="停止翻译；已保存的批次会保留">
              <Icon name="stop" size={10} />
              停止
            </button>
          </span>
        ) : session && wb.scan.running ? (
          <span className="sb-item sb-scan">
            <PaperFold size={14} label="正在找对白" />
            {wb.scan.loading ? '正在载入识别模型…' : `正在找对白 ${wb.scan.done ?? 0}/${wb.scan.total ?? 0} 页 · 已找到 ${wb.scan.found ?? 0} 处`}
            <button type="button" className="sb-stop" onClick={() => void stopScan()} title="停止找对白；已完成的页会保留">
              <Icon name="stop" size={10} />
              停止
            </button>
          </span>
        ) : (
          <span className="sb-item">
            <span className="sb-dot" />
            本地服务已连接
          </span>
        )}
        <span className="sb-rule" />
        <span className="sb-item">字体 <span className="num">{wb.boot?.fonts ?? '—'}</span> 款</span>
        <span className="sb-rule" />
        <span className="sb-item">
          <span className={`sb-dot ${wb.boot?.modelsAvailable === false ? 'warn' : ''}`} />
          {wb.boot?.modelsAvailable === false ? '识别模型未下载' : '识别模型就绪'}
        </span>
        {session && (
          <>
            <span className="sb-rule" />
            <span className="sb-item">
              {session.pages.length} 页 · {wb.prefs.reviewMode === 'every'
                ? `已定稿 ${session.workflow.progress.final}/${session.workflow.progress.regions}`
                : `已译 ${session.workflow.progress.translated}/${session.workflow.progress.regions}`}
            </span>
          </>
        )}
        {(session || reading || wb.view === 'home') && wb.status && (
          <>
            <span className="sb-rule" />
            <span className={`sb-item sb-message ${wb.status.kind === 'warn' ? 'warn' : ''}`} title={wb.status.text}>
              {wb.status.text}
            </span>
            {wb.status.action && (
              <button type="button" className="sb-stop sb-offer" onClick={wb.status.action.run}>
                {wb.status.action.label}
              </button>
            )}
          </>
        )}
        <span className="ml-auto sb-item sb-keys">
          {session ? (
            <>
              <kbd>N</kbd> 圈选
              <span className="sb-rule" />
              <kbd>Ctrl Enter</kbd> 定稿
              <span className="sb-rule" />
              <kbd>Space</kbd> 原图
              <span className="sb-rule" />
              <button type="button" className="sb-link" onClick={() => wb.toggleLarge()} aria-pressed={wb.prefs.largeText}>
                <kbd>Ctrl Shift L</kbd> 大字
              </button>
              <span className="sb-rule" />
              <button type="button" className="sb-link" onClick={() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'F1' }))}>
                <kbd>F1</kbd> 指南
              </button>
            </>
          ) : (
            <>
              <kbd>Ctrl K</kbd> 命令
              <span className="sb-rule" />
              <kbd>Ctrl Shift T</kbd> 昼夜
              <span className="sb-rule" />
              <kbd>Ctrl Shift L</kbd> 大字
            </>
          )}
        </span>
        <span className="sb-rule" />
        <span className="sb-item num">v{wb.boot?.version ?? ''}</span>
      </StatusBar>
      </div>

      {wb.dragging && !modal && <DropOverlay />}
      {wb.paletteOpen && <CommandPalette />}
      {wb.settings && <SettingsRoom />}
      <ImportSheet />
      {/* Leaving under way: no click reaches the work being left (the question about it stays above). */}
      {wb.leaving && <div className="leave-hold" aria-hidden="true" onMouseDown={(event) => event.preventDefault()} />}
      <BusySheet />
      {wb.leaveAsk && <LeaveAsk reason={wb.leaveAsk.reason} details={wb.leaveAsk.details} onAnswer={wb.answerLeave} />}
      <Toasts items={wb.toasts} dismiss={wb.dismissToast} />
      {wb.showWindowControls && wb.inShell && !wb.maximized && <ResizeGrips />}
    </div>
  );
}
