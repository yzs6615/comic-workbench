// The floating capsule at the foot of the canvas: [原图|译文] · ‹ page › · zoom · tools ·
// undo/redo · 着色 · the chapter's next task in vermilion. The one pill-shaped bar in the editor.
// It always fits the canvas: when the canvas is narrow (a laptop screen, both side panels open) the
// less frequent groups fold into 更多, in this order: zoom, undo and 着色; then the tools; then page
// tools. The current task, 原图/译文 and the page arrows always stay on the bar.
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Icon, type IconName } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { LeafTabs } from '../components/LeafTabs';
import type { Task } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor, type Mode } from './EditorContext';
import { EffectsButton } from './TypesetSheets';
import { PageToolsButton } from './PageSheets';

function Tool({
  icon,
  label,
  keyHint,
  pressed,
  disabled,
  onClick,
}: {
  icon: IconName;
  label: string;
  keyHint: string;
  pressed?: boolean;
  disabled?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="cap-tool"
      aria-pressed={pressed}
      aria-label={`${label}（${keyHint}）`}
      title={`${label}　${keyHint}`}
      disabled={disabled}
      onClick={onClick}
    >
      <Icon name={icon} size={15} />
    </button>
  );
}

/** How much of the bar fits: 0 all; 1 without the key hint and the 着色 label; 2 zoom, undo and
 *  着色 in 更多; 3 the tools too; 4 page tools too, and the task's name may shorten. */
type Fit = 0 | 1 | 2 | 3 | 4;

function useFit(bar: React.RefObject<HTMLDivElement | null>, deps: unknown[]): Fit {
  const [fit, setFit] = useState<Fit>(0);
  useLayoutEffect(() => {
    const el = bar.current;
    const stage = el?.parentElement;
    if (!el || !stage) return;
    const measure = () => {
      const room = stage.clientWidth - 24;
      let level: Fit = 0;
      for (; level < 4; level = (level + 1) as Fit) {
        el.dataset.fit = String(level);
        if (el.scrollWidth <= room) break;
      }
      el.dataset.fit = String(level);
      setFit(level);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(stage);
    return () => observer.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return fit;
}

/** 更多: the groups the bar has no room for, in a panel above it. */
function MoreButton({ children, fit }: { children: ReactNode; fit: Fit }) {
  const [open, setOpen] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (fit < 2) setOpen(false);
  }, [fit]);
  useEffect(() => {
    if (!open) return;
    const away = (event: PointerEvent) => {
      const target = event.target as Node;
      if (panel.current?.contains(target) || button.current?.contains(target)) return;
      // A menu opened from inside the panel (page tools, 拟声词) lives elsewhere: leave the panel up.
      if ((target as HTMLElement).closest?.('[role="menu"]')) return;
      setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
        button.current?.focus();
      }
    };
    document.addEventListener('pointerdown', away, true);
    document.addEventListener('keydown', key);
    return () => {
      document.removeEventListener('pointerdown', away, true);
      document.removeEventListener('keydown', key);
    };
  }, [open]);
  return (
    <>
      <span className="cap-rule cap-more-rule" />
      <button ref={button} type="button" className="cap-tool cap-more" aria-label="更多工具" title="更多工具（缩放、撤销、着色…）"
        aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((v) => !v)}>
        <Icon name="more" size={15} />
      </button>
      {open && (
        <div ref={panel} className="cap-overflow" role="group" aria-label="更多工具">
          {children}
        </div>
      )}
    </>
  );
}

export function Capsule({ task, onTask }: { task: Task; onTask: () => void }) {
  const wb = useWorkbench();
  const ed = useEditor();
  const instant = useRef(false);
  const bar = useRef<HTMLDivElement>(null);
  const fit = useFit(bar, [task.button, ed.session.pages.length]);
  const pages = ed.session.pages;
  const index = pages.findIndex((p) => p.id === ed.pageId);
  const hasPage = ed.pageId !== null && ed.detail !== null;
  const hasRegions = Boolean(ed.detail?.bubbles.length);
  const drawingNew = ed.draw?.kind === 'new';
  const mode: Mode | 'draw' = drawingNew ? 'draw' : ed.mode;
  const percent = Math.round(ed.zoom.scale * 100);

  const zoomGroup = (
    <div className="cap-zoom" role="group" aria-label="缩放">
      <button type="button" className="cap-tool" aria-label="缩小（Ctrl+-）" title="缩小　Ctrl+-" disabled={!hasPage} onClick={() => ed.canvas.current?.zoomBy(0.8)}>
        <Icon name="zoomOut" size={15} />
      </button>
      <button
        type="button"
        className="cap-percent num"
        title={ed.zoom.fit ? '原大 100%　Ctrl+1' : '适合窗口　F'}
        disabled={!hasPage}
        onClick={() => (ed.zoom.fit ? ed.canvas.current?.zoomTo(1) : ed.canvas.current?.fit())}
      >
        {percent}%
      </button>
      <button type="button" className="cap-tool" aria-label="放大（Ctrl+=）" title="放大　Ctrl+=" disabled={!hasPage} onClick={() => ed.canvas.current?.zoomBy(1.25)}>
        <Icon name="zoomIn" size={15} />
      </button>
    </div>
  );
  const toolsGroup = (
    <div className="cap-tools" role="group" aria-label="工具">
      <Tool icon="cursor" label="选择" keyHint="V" pressed={mode === 'normal' && !ed.draw} disabled={!hasPage} onClick={() => { ed.cancelDraw(); ed.setMode('normal', true); }} />
      <Tool icon="lasso" label="圈选新对白" keyHint="N" pressed={mode === 'draw'} disabled={!hasPage} onClick={() => (drawingNew ? ed.cancelDraw() : ed.startDraw())} />
      <Tool icon="scissors" label="切割模式" keyHint="C" pressed={mode === 'cut'} disabled={!hasRegions} onClick={() => ed.toggleMode('cut')} />
      <Tool icon="trash" label="删除模式" keyHint="D" pressed={mode === 'delete'} disabled={!hasRegions} onClick={() => ed.toggleMode('delete')} />
      <EffectsButton />
    </div>
  );
  const historyGroup = (
    <div className="cap-history" role="group" aria-label="撤销">
      <button
        type="button"
        className="cap-tool"
        aria-label={ed.undo.canUndo ? `撤销 ${ed.undo.undoLabel}（Ctrl+Z）` : '撤销（Ctrl+Z）'}
        title={ed.undo.canUndo ? `撤销：${ed.undo.undoLabel}　Ctrl+Z` : '没有可撤销的操作'}
        disabled={!ed.undo.canUndo || wb.scan.running}
        onClick={() => void ed.history(true)}
      >
        <Icon name="undo" size={15} />
      </button>
      <button
        type="button"
        className="cap-tool"
        aria-label={ed.undo.canRedo ? `重做 ${ed.undo.redoLabel}（Ctrl+Y）` : '重做（Ctrl+Y）'}
        title={ed.undo.canRedo ? `重做：${ed.undo.redoLabel}　Ctrl+Y` : '没有可重做的操作'}
        disabled={!ed.undo.canRedo || wb.scan.running}
        onClick={() => void ed.history(false)}
      >
        <Icon name="redo" size={15} />
      </button>
    </div>
  );
  const tint = (
    <label className="cap-tint" title="按状态给对白区域整块着色（T）。按住空格可临时看原图。">
      <InkSwitch checked={wb.prefs.tint} label="着色" onChange={(on) => void wb.savePrefs({ tint: on })} />
      <span>着色</span>
    </label>
  );

  return (
    <div ref={bar} className="capsule-bar" data-fit={fit} role="toolbar" aria-label="画布工具" onPointerDown={(event) => event.stopPropagation()}>
      <LeafTabs
        variant="capsule"
        label="显示"
        value={ed.original ? 'original' : 'lettered'}
        instantRef={instant}
        options={[
          { value: 'original', label: '原图', title: '只看原图（按住空格临时查看）' },
          { value: 'lettered', label: '译文', title: '显示嵌好的译文' },
        ]}
        onChange={(value) => ed.setOriginal(value === 'original')}
      />
      <span className="cap-rule" />
      <div className="cap-pages" role="group" aria-label="翻页">
        <button type="button" className="cap-tool" aria-label="上一页（←）" title="上一页　←" disabled={index <= 0} onClick={() => ed.stepPage(-1)}>
          <Icon name="chevronLeft" size={15} />
        </button>
        <span className="cap-odometer num" aria-live="polite">
          <b>{index >= 0 ? String(index + 1).padStart(2, '0') : '––'}</b>
          <span>/</span>
          {String(pages.length).padStart(2, '0')}
        </span>
        <button
          type="button"
          className="cap-tool"
          aria-label="下一页（→）"
          title="下一页　→"
          disabled={index < 0 || index >= pages.length - 1}
          onClick={() => ed.stepPage(1)}
        >
          <Icon name="chevronRight" size={15} />
        </button>
        <span className="cap-wrap cap-fold-4"><PageToolsButton /></span>
      </div>
      <span className="cap-rule cap-fold-2" />
      <span className="cap-wrap cap-fold-2">{zoomGroup}</span>
      <span className="cap-rule cap-fold-3" />
      <span className="cap-wrap cap-fold-3">{toolsGroup}</span>
      <span className="cap-rule cap-fold-2" />
      <span className="cap-wrap cap-fold-2">{historyGroup}</span>
      <span className="cap-rule cap-fold-2" />
      <span className="cap-wrap cap-fold-2">{tint}</span>
      {/* Always on the bar (hidden while everything fits) so the width it takes is measured. */}
      <MoreButton fit={fit}>
        {fit >= 3 && toolsGroup}
        {zoomGroup}
        {historyGroup}
        {tint}
        {fit >= 4 && <PageToolsButton />}
      </MoreButton>
      <button type="button" className="cap-main" data-primary onClick={onTask} title={task.detail ? `${task.button}：${task.detail}` : task.button}>
        <span className="cap-main-text">{task.button}</span>
        <span className="kbd">F6</span>
      </button>
    </div>
  );
}
