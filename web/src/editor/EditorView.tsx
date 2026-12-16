// The four-zone editor: page rail | canvas with the floating capsule | dialogue inspector, over
// the status bar. Every desktop shortcut of make_shortcuts is here, with the same keys.
import { useEffect, useMemo, useRef, useState } from 'react';
import { AskDiscard, Eyebrow, Sheet, useSheetOpen } from '../components/Chrome';
import { Icon } from '../components/Icon';

import { ApiError } from '../lib/api';
import { isTyping, useHotkeys, type KeyMap } from '../lib/hotkeys';
import { useUnsaved } from '../lib/pending';
import { SHORTCUTS as HELP } from '../lib/shortcuts';
import type { EffectsView, ReviewMode, Task } from '../lib/types';
import { useWorkbench } from '../store';
import { Canvas } from './Canvas';
import { Capsule } from './Capsule';
import { EditorProvider, useEditor } from './EditorContext';
import { ExportSheet } from './ExportSheet';
import { Inspector } from './Inspector';
import { Menu, type MenuEntry } from './Menu';
import { PageRail } from './PageRail';
import { ReviewRoom } from './ReviewRoom';
import { RoleRoom } from './RoleRoom';
import { AdviceSheet, NotesSheet } from './RoleSheets';
import { EffectSheet, SizeSheet, VariantSheet } from './TypesetSheets';
import { OcrRoom, PrepareSheet } from './PageSheets';
import { HistorySheet, TranslateFlow } from './TranslateSheets';
import { LostWords } from './LostWords';
import { TranslateProgress } from './TranslateProgress';

export function EditorView() {
  return (
    <EditorProvider>
      <Editor />
    </EditorProvider>
  );
}

function Editor() {
  const wb = useWorkbench();
  const ed = useEditor();
  const { api } = ed;
  // Any open sheet holds the keys too, including ones this list does not name.
  const sheetOpen = useSheetOpen();
  const modal = Boolean(sheetOpen || wb.busy || wb.leaving || wb.pending || wb.paletteOpen || ed.renaming !== null || ed.ocrResult
    || ed.refindAsk || ed.ocrLanguage || ed.helpOpen || ed.translating || ed.historyOpen || ed.review || ed.exporting
    || ed.roleRoom || ed.advising || ed.notesOpen || ed.variantFor || ed.sizesOpen || ed.effectEdit
    || ed.preparing || ed.pageOcr || ed.confirmAsFor);
  const [names, setNames] = useState<string[]>([]);

  // The chapter's next task; a selected line not yet final (a machine draft, or one just corrected
  // by hand) turns 「定位待校对句」 into 「定稿并继续」, so correcting a line never costs a second click.
  const task: Task = useMemo(() => {
    const base = ed.session.workflow.task;
    const p = ed.session.workflow.progress;
    if (wb.translate.running) {
      return { title: '正在翻译', detail: '已完成的批次会保存。停止后，其余对白保持原样。', button: '停止翻译', action: 'stopTranslate' };
    }
    const open = ed.selected && ed.selected.state !== 'confirmed' && ed.selected.translation.trim();
    if (base.action === 'review' && open) {
      return { title: `还剩 ${p.translated - p.final} 句待定稿`, detail: '在右侧改译文，画面会同步更新。按 Ctrl+Enter 确认并跳到下一句。', button: '定稿并继续', action: 'confirm' };
    }
    return base;
  }, [ed.session.workflow, ed.selected?.state, ed.selected?.translation, wb.translate.running]);

  // Proofreading starts by itself: when a chapter opens at the review step, or a translation ends
  // there, the first line to check (a doubt first) is selected at once. Only with nothing selected,
  // and once per arrival, so it never pulls the person away from a line they chose.
  const reviewing = ['review', 'doubt'].includes(ed.session.workflow.task.action) && !wb.translate.running;
  const located = useRef(false);
  useEffect(() => {
    located.current = false;
  }, [ed.session.path]);
  useEffect(() => {
    if (!reviewing) located.current = false;
  }, [reviewing]);
  useEffect(() => {
    if (!reviewing || located.current || !ed.detail || !ed.lines.lines.length) return;
    located.current = true;
    if (ed.selectedId === null) ed.nextReview();
  }, [reviewing, ed.detail, ed.lines.lines.length, ed.selectedId, ed.nextReview]);

  const runTask = () => {
    switch (task.action) {
      case 'add':
        return void wb.importImages();
      case 'scan':
        return void ed.startScan(null, 'find');
      case 'stop':
        return void ed.stopScan();
      case 'source': {
        const first = ed.lines.emptySources[0];
        if (first) void ed.goToLine(first[0], first[1]).then(() => ed.setFocusRequest({ field: 'source', stamp: Date.now() }));
        return;
      }
      case 'doubt':
        return ed.nextDoubt();
      case 'review':
        return ed.nextReview();
      case 'confirm':
        return void ed.confirmNext();
      case 'translate':
        return ed.openTranslation('chapter');
      case 'stopTranslate':
        return void ed.stopTranslation();
      case 'export':
        return ed.openExport();
      case 'open':
        return void ed.openOutput();
      case 'windows': {
        // workflow 'windows': this page if it still needs reading, else the first that does.
        const unread = ed.session.pages.filter((p) => !p.scanned);
        const target = unread.find((p) => p.id === ed.pageId) ?? unread[0];
        if (!target) return void wb.say('每页都已找过对白。');
        return void ed.goToPage(target.id).then(() => ed.openPageOcr(target.id));
      }
      default:
        wb.say(task.title);
    }
  };

  useEffect(() => {
    let alive = true;
    api<{ names: string[] }>('GET', '/api/session/names')
      .then((r) => alive && setNames(r.names))
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [ed.session.workflow.progress.regions, ed.selectedId]);

  const canvasFocused = () => Boolean(document.activeElement?.closest('.cv'));
  const typing = () => isTyping(document.activeElement);
  const inRail = () => Boolean(document.activeElement?.closest('.rail'));

  const keys: KeyMap = {
    F1: () => ed.setHelpOpen(true),
    'Shift+?': () => ed.setHelpOpen(true),
    // F6 runs the capsule's task, as the key on its button says (定稿并继续, 选择导出格式, …).
    F6: () => {
      const main = document.querySelector<HTMLButtonElement>('.cap-main');
      main?.focus();
      main?.click();
    },
    'Ctrl+C': () => (typing() || window.getSelection()?.toString() ? false : void ed.copyBubble()),
    'Ctrl+D': () => ed.duplicateBubble(),
    Delete: () => (inRail() ? ed.deletePage() : void ed.deleteSelected()),
    Backspace: () => (inRail() ? ed.deletePage() : void ed.deleteSelected()),
    PageDown: () => ed.stepPage(1),
    PageUp: () => ed.stepPage(-1),
    F2: () => ed.pageId !== null && ed.setRenaming(ed.pageId),
    N: () => ed.startDraw(),
    C: () => ed.toggleMode('cut'),
    D: () => ed.toggleMode('delete'),
    V: () => {
      ed.cancelDraw();
      ed.setMode('normal');
    },
    ']': () => ed.stepRegion(1),
    '[': () => ed.stepRegion(-1),
    F: () => ed.canvas.current?.fit(),
    'Ctrl+0': () => ed.canvas.current?.fit(),
    T: () => void wb.savePrefs({ tint: !wb.prefs.tint }),
    'Ctrl+T': () => ed.openTranslation('chapter'),
    'Ctrl+Enter': () => void ed.confirmNext(),
    'Ctrl+Alt+E': () => ed.openExport(),
    'Ctrl+Shift+E': () => ed.openExport('.png', true),
    'Ctrl+E': () => void ed.exportFile('page'),
    'Alt+ArrowDown': () => ed.stepRegion(1, true),
    'Alt+ArrowUp': () => ed.stepRegion(-1, true),
    'Ctrl+=': () => ed.canvas.current?.zoomBy(1.25),
    'Ctrl++': () => ed.canvas.current?.zoomBy(1.25),
    'Ctrl+Shift++': () => ed.canvas.current?.zoomBy(1.25),
    'Ctrl+-': () => ed.canvas.current?.zoomBy(0.8),
    'Ctrl+1': () => ed.canvas.current?.zoomTo(1),
    'Ctrl+Z': () => (typing() ? false : void ed.history(true)),
    'Ctrl+Y': () => (typing() ? false : void ed.history(false)),
    'Ctrl+Shift+Z': () => (typing() ? false : void ed.history(false)),
    ArrowLeft: () => (canvasFocused() ? false : ed.stepPage(-1)),
    ArrowRight: () => (canvasFocused() ? false : ed.stepPage(1)),
    Enter: () => (canvasFocused() || document.activeElement !== document.body ? false : ed.editTranslation()),
    Escape: () => {
      if (ed.menu) return ed.setMenu(null);
      if (ed.draw) {
        ed.cancelDraw();
        return;
      }
      if (ed.mode !== 'normal') return ed.setMode('normal');
      return false;
    },
  };
  useHotkeys(keys, !modal);

  // 按住空格临时看原图 wherever the focus is in the editor, a text field aside (the canvas has its own).
  const setPeek = ed.setPeek;
  useEffect(() => {
    if (modal) return;
    const own = (t: EventTarget | null) =>
      t instanceof Element && Boolean(t.closest('input, textarea, select, [contenteditable="true"], .cv'));
    const down = (event: KeyboardEvent) => {
      if (event.key !== ' ' || event.ctrlKey || event.altKey || event.metaKey || own(event.target)) return;
      event.preventDefault();
      if (!event.repeat) setPeek(true);
    };
    const up = (event: KeyboardEvent) => {
      if (event.key !== ' ' || own(event.target)) return;
      event.preventDefault();
      setPeek(false);
    };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    return () => {
      window.removeEventListener('keydown', down);
      window.removeEventListener('keyup', up);
    };
  }, [modal, setPeek]);

  // Commands from the palette (Ctrl+K), which lives outside the editor. None while the chapter is
  // being left: a sheet opened now would hold a draft the leaving could not wait for.
  const leavingNow = useRef(wb.leaving);
  leavingNow.current = wb.leaving;
  useEffect(() => {
    const onCommand = (event: Event) => {
      if (leavingNow.current) return;
      const command = (event as CustomEvent<string>).detail;
      if (command === 'translate') ed.openTranslation('chapter');
      else if (command === 'retranslate') void ed.retranslateSelected();
      else if (command === 'history') ed.setHistoryOpen(true);
      else if (command === 'review') void ed.openReview();
      else if (command === 'export') ed.openExport();
      else if (command === 'exportPng') ed.openExport('.png', true);
      else if (command === 'exportBook') ed.openExport('.cbz', true);
      else if (command === 'exportPage') void ed.exportFile('page');
      else if (command === 'exportEffects') void ed.exportFile('effects');
      else if (command === 'exportBookAs') void ed.exportFile('book');
      else if (command === 'openOutput') void ed.openOutput();
      else if (command === 'notes') ed.openNotes();
      else if (command === 'roles') ed.openRoles();
      else if (command === 'rolesRetry') void ed.retryRoles();
      else if (command === 'advice') ed.openAdvice();
      else if (command === 'variants') ed.openVariants();
      else if (command === 'sizes') ed.openSizes();
      else if (command === 'writingOriginal') void ed.chapterWriting('original');
      else if (command === 'writingHorizontal') void ed.chapterWriting('horizontal');
      else if (command === 'effectAdd') ed.startEffectDraw(null);
      else if (command === 'prepare') ed.openPrepare();
      else if (command === 'pageOcr') ed.openPageOcr();
      else if (command === 'findPage' && ed.pageId !== null) void ed.startScan([ed.pageId], 'find');
      else if (command === 'refindPage' && ed.pageId !== null) void ed.refind([ed.pageId]);
      else if (command === 'findChapter') void ed.startScan(null, 'find');
      else if (command === 'refindChapter') void ed.refind(null);
      else if (command === 'stopScan') void ed.stopScan();
      else if (command === 'stopTranslate') void ed.stopTranslation();
      else if (command === 'markChecked') ed.markChecked();
      else if (command === 'confirmNext') void ed.confirmNext();
      else if (command === 'focusTranslation') ed.setFocusRequest({ field: 'translation', stamp: Date.now() });
      else if (command === 'confirmAs') ed.openConfirmAs();
      else if (command === 'localInk') ed.localInk();
      else if (command === 'nextDoubt') ed.nextDoubt();
      else if (command === 'nextReview') ed.nextReview();
      else if (command.startsWith('reviewMode:')) void ed.setReviewMode(command.slice('reviewMode:'.length) as ReviewMode);
      else if (command === 'confirmPage') void ed.confirmPage();
      else if (command === 'effectsLayer' && ed.pageId !== null) {
        api<EffectsView>('GET', `/api/session/pages/${ed.pageId}/effects`)
          .then((view) => ed.setEffectsLayer(!view.visible, view.version))
          .catch((error) => wb.fail(error));
      }
    };
    window.addEventListener('cw:editor', onCommand);
    return () => window.removeEventListener('cw:editor', onCommand);
  }, [ed, wb]);

  // Ctrl+V on the canvas pastes a copied dialogue when the clipboard holds what Ctrl+C put there;
  // images on the clipboard go to the chapter as new pages (the window's own paste).
  useEffect(() => {
    const onPaste = (event: ClipboardEvent) => {
      if (modal || isTyping(event.target)) return;
      const files = Array.from(event.clipboardData?.files ?? []);
      const text = event.clipboardData?.getData('text/plain') ?? '';
      if (!files.length && ed.clipboard && (!text || text === ed.copiedText.current)) {
        event.preventDefault();
        event.stopImmediatePropagation();
        ed.pasteBubble();
      }
    };
    window.addEventListener('paste', onPaste, true);
    return () => window.removeEventListener('paste', onPaste, true);
  }, [ed, modal]);

  const railOpen = wb.prefs.railOpen;
  const inspectorOpen = wb.prefs.inspectorOpen;

  return (
    <div className={`editor ${railOpen ? '' : 'no-rail'} ${inspectorOpen ? '' : 'no-insp'}`}>
      {railOpen && <PageRail />}
      <section className="stage" aria-label="画布">
        <div className="stage-edge left">
          <button
            type="button"
            className="edge-btn"
            aria-label={railOpen ? '收起页次栏' : '展开页次栏'}
            title={railOpen ? '收起页次栏' : '展开页次栏'}
            onClick={() => void wb.savePrefs({ railOpen: !railOpen })}
          >
            <Icon name="panelLeft" size={14} />
          </button>
        </div>
        <div className="stage-edge right">
          <button
            type="button"
            className="edge-btn"
            aria-label={inspectorOpen ? '收起对白栏' : '展开对白栏'}
            title={inspectorOpen ? '收起对白栏' : '展开对白栏'}
            onClick={() => void wb.savePrefs({ inspectorOpen: !inspectorOpen })}
          >
            <Icon name="panelRight" size={14} />
          </button>
        </div>
        <Canvas />
        <ModeBar />
        <TranslateProgress />
        <LostWords />
        {ed.session.pages.length > 0 && <Capsule task={task} onTask={runTask} />}
        {ed.working && (
          <div className="stage-working" role="status">
            {ed.working}
          </div>
        )}
      </section>
      {inspectorOpen && <Inspector />}
      {ed.menu && <CanvasMenu />}
      <datalist id="cw-names">
        {names.map((name) => (
          <option key={name} value={name} />
        ))}
      </datalist>
      <RenameSheet />
      <OcrResultSheet />
      <OcrLanguageSheet />
      <RefindSheet />
      <TranslateFlow />
      <HistorySheet />
      {ed.review && <ReviewRoom key={ed.review.stamp} />}
      {ed.exporting && <ExportSheet key={ed.exporting.stamp} />}
      {ed.roleRoom && <RoleRoom key={ed.roleRoom.stamp} />}
      {ed.advising && <AdviceSheet key={ed.advising.stamp} />}
      {ed.notesOpen && <NotesSheet />}
      <SizeSheet />
      <VariantSheet />
      <EffectSheet />
      <PrepareSheet />
      <OcrRoom />
      {ed.confirmAsFor && <ConfirmAsSheet key={ed.confirmAsFor.stamp} />}
      {ed.helpOpen && <HelpSheet onClose={() => ed.setHelpOpen(false)} />}
    </div>
  );
}

/** What the canvas is waiting for, with its way out: modes, shape drawing, split, merge. */
function ModeBar() {
  const ed = useEditor();
  const d = ed.draw;
  let text = '';
  let actions: React.ReactNode = null;
  if (d?.kind === 'split') {
    text = d.parts.length === 0 ? '拆分对白 · 圈出第 1 条' : d.parts.length === 1 ? '拆分对白 · 圈出第 2 条' : '拆分对白 · 两条都已圈好';
    actions = (
      <>
        {d.parts.length > 0 && (
          <button type="button" className="btn btn-sm btn-quiet" onClick={() => ed.startSplit()}>重新圈</button>
        )}
        <button type="button" className="btn btn-sm btn-primary" disabled={d.parts.length !== 2} onClick={() => void ed.confirmSplit()}>
          拆分
        </button>
      </>
    );
  } else if (d?.kind === 'merge') {
    const other = ed.detail?.bubbles.find((b) => b.id === d.other);
    text = other ? `合并对白 · 接上对白 ${other.index}` : '合并对白 · 点选要接在后面的对白';
    actions = (
      <button type="button" className="btn btn-sm btn-primary" disabled={!d.ok} onClick={() => void ed.confirmMerge()}>
        合并
      </button>
    );
  } else if (d?.kind === 'shape') {
    text = { cut: '切掉多余部分', add: '补上一块', points: '重画气泡轮廓', erase_points: '画原文擦除区', layout_points: '画译文排版区' }[d.target];
  } else if (d?.kind === 'new') {
    text = '圈选新对白';
  } else if (ed.mode === 'cut') {
    text = '切割模式 · 圈住溢出的部分';
  } else if (ed.mode === 'delete') {
    text = '删除模式 · 点哪处删哪处';
  }
  if (!text) return null;
  return (
    <div className="modebar" role="status">
      <span className="mb-dot" />
      <span className="mb-text">{text}</span>
      {actions}
      <button
        type="button"
        className="btn btn-sm btn-quiet"
        onClick={() => {
          if (d) ed.cancelDraw();
          else ed.setMode('normal');
        }}
      >
        退出 <span className="kbd">Esc</span>
      </button>
    </div>
  );
}

/** canvas_menu: for the region under the pointer, or for the page. */
function CanvasMenu() {
  const ed = useEditor();
  const wb = useWorkbench();
  const request = ed.menu!;
  const region = request.kind === 'region' ? ed.detail?.bubbles.find((b) => b.id === request.id) ?? null : null;
  const entries: MenuEntry[] = [];
  if (region) {
    entries.push({ heading: `对白 ${region.index}` });
    const check = region.check;
    if (check) {
      entries.push({ label: '采用原文疑点建议',
        onSelect: () => void ed.adoptDoubt(region.id, { source: region.source, quote: check.quote, fix: check.fix }) });
    }
    if (region.translation.trim() && region.state !== 'confirmed') {
      entries.push({ label: '定稿并跳到下一句', hint: 'Ctrl+Enter', onSelect: () => void ed.confirmNext() });
    }
    if (region.source.trim() && region.state !== 'manual' && region.state !== 'confirmed') {
      entries.push({ label: region.translation.trim() ? '重译这句' : '翻译这句', disabled: wb.translate.running, onSelect: () => ed.retranslateSelected(region.id) });
    }
    entries.push(
      { label: '编辑译文', hint: 'Enter', onSelect: () => ed.activate(region.id) },
      { label: '识别选区文字…', onSelect: () => void ed.recognize(null, { pageId: ed.pageId, id: region.id }) },
      'sep',
      { label: '切掉多余部分（圈出要去掉的）', onSelect: () => ed.drawShape('cut', region.id) },
      { label: '补上一块（圈出要加进来的）', onSelect: () => ed.drawShape('add', region.id) },
      { label: '重画气泡轮廓', onSelect: () => ed.drawShape('points', region.id) },
      { heading: '擦除与排版' },
      { label: '画原文擦除区', onSelect: () => ed.drawShape('erase_points', region.id) },
      { label: '画译文排版区', onSelect: () => ed.drawShape('layout_points', region.id) },
      { label: '擦除与排版恢复为气泡轮廓', disabled: !region.erase && !region.layout, onSelect: ed.resetMasks },
      { heading: '拆分、合并与顺序' },
      { label: '拆成两处对白…', onSelect: ed.startSplit },
      { label: '合并两处对白…', onSelect: ed.startMerge },
      { label: '阅读顺序提前一位', disabled: region.index <= 1, onSelect: () => ed.moveRegion(-1) },
      { label: '阅读顺序延后一位', disabled: region.index >= (ed.detail?.bubbles.length ?? 0), onSelect: () => ed.moveRegion(1) },
      'sep',
      { label: '复制所选对白', hint: 'Ctrl+C', onSelect: () => void ed.copyBubble() },
      { label: '创建对白副本', hint: 'Ctrl+D', onSelect: ed.duplicateBubble },
      { label: '删除对白', hint: 'Delete', danger: true, onSelect: () => void ed.deleteSelected(region.id) },
    );
  } else {
    entries.push({ label: '圈选新对白', hint: 'N', onSelect: ed.startDraw });
  }
  entries.push(
    { label: '粘贴对白', hint: 'Ctrl+V', disabled: !ed.clipboard, onSelect: () => ed.pasteBubble(request.at ?? null) },
    'sep',
    { label: '切割模式', hint: 'C', checked: ed.mode === 'cut', onSelect: () => ed.toggleMode('cut') },
    { label: '删除模式', hint: 'D', checked: ed.mode === 'delete', onSelect: () => ed.toggleMode('delete') },
  );
  if (ed.mode !== 'normal') entries.push({ label: '选择模式', hint: 'V', onSelect: () => ed.setMode('normal') });
  entries.push(
    'sep',
    { label: ed.undo.canUndo ? `撤销 ${ed.undo.undoLabel}` : '撤销', hint: 'Ctrl+Z', disabled: !ed.undo.canUndo, onSelect: () => void ed.history(true) },
    { label: '区域着色', hint: 'T', checked: wb.prefs.tint, onSelect: () => void wb.savePrefs({ tint: !wb.prefs.tint }) },
    { label: '适合窗口', hint: 'F', onSelect: () => ed.canvas.current?.fit() },
  );
  return <Menu x={request.x} y={request.y} entries={entries} label={region ? `对白 ${region.index}` : '画布'} onClose={() => ed.setMenu(null)} />;
}

/** confirm_translation (定稿并指定语言…): final, in the language chosen or typed. */
function ConfirmAsSheet() {
  const ed = useEditor();
  const { api } = ed;
  const target = ed.confirmAsFor!;
  const bubble = ed.detail?.page.id === target.pageId ? ed.detail.bubbles.find((b) => b.id === target.id) : undefined;
  const [languages, setLanguages] = useState<{ label: string; value: string }[]>([]);
  const [value, setValue] = useState(bubble?.language || 'zh-Hans');
  const [typed, setTyped] = useState('');
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    api<{ languages: { label: string; value: string }[] }>('GET', '/api/languages')
      .then((r) => {
        setLanguages(r.languages);
        if (bubble?.language && !r.languages.some((l) => l.value === bubble.language)) setTyped(bubble.language);
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  if (!bubble) return null;
  // Once 定稿 is pressed it goes through (after the line is saved): no way out mid-way that would
  // look like a cancel while the request still goes out.
  const close = () => {
    if (!saving) ed.setConfirmAsFor(null);
  };
  // The wording made final is the one on screen: a typed one, not yet saved, included.
  const shown = ed.drafts.view(target.pageId, bubble).words.translation;
  const language = typed.trim() || value;
  const save = async () => {
    if (!language || saving) return;
    setSaving(true);
    await ed.confirmAs(target, language);
    setSaving(false);
  };
  return (
    <Sheet eyebrow={<Eyebrow no="03" zh="對白" en="CONFIRM" />} title="定稿并指定语言"
      detail="确认后，这句可作为同语言翻译的用词参考。" onClose={saving ? undefined : close}
      footer={
        <>
          <button type="button" className="btn btn-quiet" disabled={saving} onClick={close}>取消</button>
          <button type="button" className="btn btn-primary" disabled={!language || saving} onClick={() => void save()}>
            {saving ? '正在定稿…' : '定稿'}
          </button>
        </>
      }
    >
      <blockquote className="ca-line">
        <span className="ca-no num">{String(bubble.index).padStart(2, '0')}</span>
        <span>{shown}</span>
      </blockquote>
      <div className="ca-languages" role="radiogroup" aria-label="译文语言">
        {languages.map((l) => (
          <button key={l.value} type="button" role="radio" className="ca-chip" aria-checked={!typed.trim() && value === l.value}
            onClick={() => { setValue(l.value); setTyped(''); }}>
            {l.label}
          </button>
        ))}
      </div>
      <label className="sheet-field ca-other">
        <span className="field-label">其他语言</span>
        <input className="field" value={typed} placeholder="选择上面的语言，或在此输入" maxLength={40}
          onChange={(e) => setTyped(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && void save()} />
      </label>
    </Sheet>
  );
}

function RenameSheet() {
  const ed = useEditor();
  const id = ed.renaming;
  const page = ed.session.pages.find((p) => p.id === id);
  const [name, setName] = useState('');
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (page) {
      setName(page.name);
      requestAnimationFrame(() => input.current?.select());
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  if (id === null || !page) return null;
  const close = () => ed.setRenaming(null);
  const save = () => {
    const next = name.trim();
    close();
    if (next && next !== page.name) void ed.renamePage(page.id, next);
  };
  return (
    <Sheet eyebrow={<Eyebrow no="01" zh="頁次" en="RENAME" />} title="重命名页面" onClose={close}
      footer={
        <>
          <button type="button" className="btn btn-quiet" onClick={close}>取消</button>
          <button type="button" className="btn btn-primary" onClick={save}>保存</button>
        </>
      }
    >
      <label className="sheet-field">
        <span className="field-label">页面名称</span>
        <input ref={input} className="field" value={name} onChange={(e) => setName(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && save()} />
      </label>
    </Sheet>
  );
}

/** The recognised text, confirmed before it replaces the source (ocr_review for one region).
 *  The replacement names the source it replaces (the one shown when recognition began): a source
 *  changed meanwhile elsewhere is not overwritten; both are shown and the user chooses. */
function OcrResultSheet() {
  const ed = useEditor();
  const result = ed.ocrResult;
  const [text, setText] = useState('');
  const [asking, setAsking] = useState(false);
  const [theirs, setTheirs] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    setText(result?.text ?? '');
    setAsking(false);
    setTheirs(null);
  }, [result]);
  const corrected = Boolean(result && text !== result.text && text.trim());
  const close = () => ed.setOcrResult(null);
  const replace = async (): Promise<boolean> => {
    if (!result || !text.trim()) return false;
    setSaving(true);
    const seen = { theirs: null as string | null };
    const response = await ed.edit('update',
      { id: result.id, fields: { source: text, sourceOrigin: 'ocr' }, expect: { source: theirs ?? result.current } },
      {
        pageId: result.pageId,
        onError: (error) => {
          const source = error instanceof ApiError ? error.conflict?.source : undefined;
          if (typeof source !== 'string') return false;
          seen.theirs = source;
          return true;
        },
      });
    setSaving(false);
    if (response) {
      close();
      return true;
    }
    if (seen.theirs !== null) setTheirs(seen.theirs);
    return false;
  };
  // A corrected reading (or one waiting for the choice) is work: leaving asks about it too.
  // 重试保存 on leaving sends it only as a plain replacement: once the source has changed elsewhere,
  // writing over it is the user's own choice (仍然替换 here), never a general retry's.
  useUnsaved(corrected || theirs !== null, {
    save: theirs === null ? () => (saving ? Promise.resolve(false) : replace()) : undefined,
    discard: close,
    focus: () => field.current?.focus(),
    describe: theirs !== null
      ? '识别期间这处原文在别处改过了，要先在识别结果里选择仍然替换还是保留现在的原文。'
      : '识别出的原文还没有替换到对白里。',
  });
  if (!result) return null;
  // A corrected reading is work: closing without using it asks first. While it is being written the
  // sheet stays and takes no more typing: the text sent is the text shown, and a refusal finds it here.
  const tryClose = () => {
    if (saving) return;
    if (corrected || theirs !== null) setAsking(true);
    else close();
  };
  if (asking) {
    return (
      <AskDiscard eyebrow={<Eyebrow no="03" zh="識別" en="RECOGNISED" />} title="放弃改过的识别结果？"
        detail="改过的原文还没有替换到这处对白，关闭后这些修改不会保存。" keep="继续修改"
        onKeep={() => setAsking(false)} onDiscard={close} />
    );
  }
  return (
    <Sheet eyebrow={<Eyebrow no="03" zh="識別" en="RECOGNISED" />} title="识别出的原文" detail="核对后替换这处对白的原文；译文保持不变。" onClose={tryClose}
      footer={
        <>
          <button type="button" className="btn btn-quiet" disabled={saving} onClick={theirs !== null ? close : tryClose}>
            {theirs !== null ? '保留现在的原文' : '取消'}
          </button>
          <button type="button" className="btn btn-primary" disabled={!text.trim() || saving} onClick={() => void replace()}>
            {theirs !== null ? '仍然替换' : '替换原文'}
          </button>
        </>
      }
    >
      {theirs !== null ? (
        <div className="conflict-note" role="alert">
          <div className="conflict-words">
            <p className="conflict-text">识别期间，这处原文在别处改过了。替换会覆盖它。</p>
            <p className="conflict-theirs"><span>别处的原文</span>{theirs ? `「${theirs}」` : '（空）'}</p>
          </div>
        </div>
      ) : result.current.trim() && (
        <p className="ocr-current">
          <span className="field-label">现在的原文</span>
          {result.current}
        </p>
      )}
      <label className="sheet-field">
        <span className="field-label">识别结果</span>
        <textarea ref={field} className="field" rows={4} value={text} readOnly={saving} onChange={(e) => setText(e.target.value)} autoFocus />
      </label>
    </Sheet>
  );
}

function OcrLanguageSheet() {
  const ed = useEditor();
  const { api } = ed;
  const target = ed.ocrLanguage;
  const [languages, setLanguages] = useState<{ tag: string; name: string }[] | null>(null);
  const [pick, setPick] = useState<string | null>(null);
  useEffect(() => {
    if (!target) return;
    api<{ languages: { tag: string; name: string }[] }>('GET', '/api/ocr/languages')
      .then((r) => {
        setLanguages(r.languages);
        const last = r.languages.find((l) => l.tag === ed.ocrTag.current);
        setPick(last?.tag ?? r.languages.find((l) => l.tag.startsWith('ja'))?.tag ?? r.languages[0]?.tag ?? null);
      })
      .catch(() => setLanguages([]));
  }, [target]);
  if (!target) return null;
  const close = () => ed.setOcrLanguage(null);
  const page = target.id === null;
  const run = () => {
    close();
    if (!pick) return;
    if (target.id === null) void ed.ocrPage(pick, target.pageId);
    else void ed.recognize(pick, { pageId: target.pageId, id: target.id });
  };
  return (
    <Sheet eyebrow={<Eyebrow no="03" zh="識別" en="WINDOWS OCR" />}
      title={page ? 'Windows 文字识别 · 本页' : '用 Windows 文字识别'}
      detail={page ? '用 Windows 自带的文字识别读取整页，逐条确认后再添加为对白。请选择原文语言。' : '本地识别模型未下载，改用 Windows 自带的文字识别。请选择原文语言。'}
      onClose={close}
      footer={
        <>
          <button type="button" className="btn btn-quiet" onClick={close}>取消</button>
          <button type="button" className="btn btn-primary" disabled={!pick} onClick={run}>{page ? '识别本页' : '识别'}</button>
        </>
      }
    >
      {languages === null ? (
        <p className="field-label">正在读取已安装的识别语言…</p>
      ) : languages.length ? (
        <div role="radiogroup" aria-label="识别语言">
          {languages.map((l) => (
            <button key={l.tag} type="button" role="radio" className="choice" aria-checked={pick === l.tag} onClick={() => setPick(l.tag)}>
              <span className="radio" />
              <span className="choice-label">{l.name}</span>
              <span className="choice-meta num">{l.tag}</span>
            </button>
          ))}
        </div>
      ) : (
        <p className="field-label">没有可用的 Windows 识别语言。可在 Windows 设置的「语言」中添加日语或中文的光学字符识别。</p>
      )}
    </Sheet>
  );
}

/** refind_dialogue's question: replace the unchanged automatic regions? */
function RefindSheet() {
  const ed = useEditor();
  const ask = ed.refindAsk;
  if (!ask) return null;
  const close = () => ed.setRefindAsk(null);
  return (
    <Sheet eyebrow={<Eyebrow no="02" zh="對白" en="FIND AGAIN" />} title={`重新找对白 · ${ask.scope}`}
      detail={`将替换 ${ask.replaceable} 处未改动的自动对白。人工画的、改过的或已有译文的对白会保留。整次重找可用 Ctrl+Z 撤回。`}
      onClose={close}
      footer={
        <>
          <button type="button" className="btn btn-quiet" onClick={close}>取消</button>
          <button type="button" className="btn btn-primary" onClick={() => { close(); void ed.startScan(ask.pages, 'refind'); }}>重新找</button>
        </>
      }
    />
  );
}

function HelpSheet({ onClose }: { onClose: () => void }) {
  return (
    <Sheet eyebrow={<Eyebrow no="F1" zh="指南" en="GUIDE" />} title="操作指南与快捷键" onClose={onClose} lightDismiss>
      <div className="help-grid">
        {HELP.map(([group, rows]) => (
          <section key={group}>
            <h3>{group}</h3>
            <dl>
              {rows.map(([k, v]) => (
                <div key={k}>
                  <dt><kbd>{k}</kbd></dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </Sheet>
  );
}
