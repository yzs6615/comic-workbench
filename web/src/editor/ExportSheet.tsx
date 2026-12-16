// 导出整章 (export_dialog.ExportDialog + export_actions.export_to): the nine formats as a 3×3
// plan-picker under the dialog's three headings, the destination with a copy-morph, and a
// download-ring that follows the pages as exports.py writes them. Every word the dialog and the
// status bar said comes from the server (export_dialog.FORMATS, export_actions).
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Eyebrow, Sheet } from '../components/Chrome';
import { CopyMorph } from '../components/CopyMorph';
import { DownloadRing, type RingState } from '../components/DownloadRing';
import { Icon } from '../components/Icon';
import { PlanPicker } from '../components/PlanPicker';
import { waitJob } from '../lib/api';
import { keyedLast } from '../lib/hotkeys';
import { shell } from '../lib/shell';
import type { ExportKind, ExportPlan, ExportResult, Job } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';

/** One line under each card's name: what the dialog's tooltip says, in four or five characters. */
const NOTES: Record<string, string> = {
  PNG: '透明 · 无损',
  JPEG: '白底 · 轻巧',
  WebP: '网页 · 透明',
  CBZ: '漫画阅读器',
  PDF: '电脑与手机',
  EPUB: '固定版式电子书',
  PSD: '原画与嵌字分层',
  JSON: '对白与排版数据',
  TXT: '原文译文对照',
};

const baseName = (path: string) => path.split(/[\\/]/).pop() ?? path;

function elide(path: string, max: number) {
  if (path.length <= max) return path;
  const head = Math.ceil((max - 1) * 0.4);
  return `${path.slice(0, head)}…${path.slice(path.length - (max - 1 - head))}`;
}

/** The dialog elided the path in the middle (Qt.ElideMiddle), to the width it has: the drive and
 *  the folder or file it ends in both stay readable. */
function MiddlePath({ path }: { path: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [max, setMax] = useState(path.length);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ctx = document.createElement('canvas').getContext('2d');
    const fit = () => {
      if (!ctx || !el.clientWidth) return;
      // The shorthand reads back empty when it cannot carry tabular figures: build it from its parts.
      const css = getComputedStyle(el);
      ctx.font = `${css.fontStyle} ${css.fontWeight} ${css.fontSize} ${css.fontFamily}`;
      let n = path.length;
      while (n > 12 && ctx.measureText(elide(path, n)).width > el.clientWidth) n -= 1;
      setMax(n);
    };
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(el);
    return () => observer.disconnect();
  }, [path]);
  return <span ref={ref} className="ex-path num" title={path}>{elide(path, max)}</span>;
}

interface Run {
  state: RingState;
  done: number;
  total: number;
  message: string;
  result: ExportResult | null;
  instant: boolean;
  /** The format this export writes (its name): what the ring says it exported, whatever is chosen. */
  name: string;
}
const IDLE: Run = { state: 'idle', done: 0, total: 0, message: '', result: null, instant: false, name: '' };

/** A question about replacing a chapter file that is already there. */
interface Ask {
  text: string;
  folder: string;
  extension: string;
  /** The file as it was when asked (ExportFormat.seen). */
  seen: string;
  /** Its full path, shown in the question: 替换 replaces this file and no other. */
  target: string;
}

export function ExportSheet() {
  const wb = useWorkbench();
  const ed = useEditor();
  const { api } = ed;
  const request = ed.exporting!;
  const [folder, setFolder] = useState('');
  const [plan, setPlan] = useState<ExportPlan | null>(null);
  /** The folder the plan shown was asked for: a plan for another one is never acted on. */
  const [planWhere, setPlanWhere] = useState<string | null>(null);
  /** The folder whose plan could not be had (no answer, refused): chosen again, it is asked again. */
  const [planFailed, setPlanFailed] = useState<string | null>(null);
  /** Counts the plans asked for: only the latest one's answer is shown. */
  const planAsked = useRef(0);
  const [extension, setExtension] = useState(request.extension ?? '.png');
  const [direction, setDirection] = useState('auto');
  const [run, setRun] = useState<Run>(IDLE);
  /** The question about replacing one file: 替换 agrees to exactly this file, in this folder and
   *  format, as it was when asked (the plan's ``seen``), and to nothing else. */
  const [ask, setAsk] = useState<Ask | null>(null);
  /** Counts questions: a newer one, or a change of format or folder, makes an older one moot. */
  const asking = useRef(0);
  const [error, setError] = useState('');
  const root = useRef<HTMLDivElement>(null);
  const live = useRef({ wb, ed });
  live.current = { wb, ed };
  const autoStarted = useRef(false);
  const focused = useRef(false);
  /** The sheet was closed (取消, Esc): nothing still on its way may export after that. */
  const gone = useRef(false);
  useEffect(() => {
    gone.current = false;
    return () => {
      gone.current = true;
      asking.current += 1;
    };
  }, []);

  /** The plan for this folder. An answer overtaken by a later request (another folder chosen, the
   *  same one asked again) is dropped: never shown, never acted on (null). */
  const load = async (where: string) => {
    const mine = ++planAsked.current;
    setPlanFailed(null);
    try {
      const query = where ? `?folder=${encodeURIComponent(where)}` : '';
      const next = await api<ExportPlan>('GET', `/api/export/plan${query}`);
      // Closed since (取消, Esc): this sheet's answer touches nothing, a sheet opened after it least of all.
      if (mine !== planAsked.current || gone.current) return null;
      setPlan(next);
      setPlanWhere(where);
      setPlanFailed(null);
      return next;
    } catch (failure) {
      if (mine !== planAsked.current || gone.current) return null;
      setPlanFailed(where);
      live.current.wb.fail(failure);
      if (!plan) live.current.ed.setExporting(null);
      return null;
    }
  };

  useEffect(() => {
    void load(folder);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [folder]);

  // Only a plan made for the folder chosen now: while another one's is still on its way, nothing
  // can be exported or replaced.
  const format = planWhere === folder ? plan?.formats.find((f) => f.extension === extension) ?? null : null;
  const loading = run.state === 'loading';

  const close = () => {
    if (!loading) ed.setExporting(null);
  };

  const dropAsk = () => {
    asking.current += 1;
    setAsk(null);
  };

  const choose = (next: string) => {
    // The format being exported stays chosen until it is written: what is said afterwards is about it.
    if (loading) return;
    setExtension(next);
    dropAsk();
    setError('');
    if (!loading) setRun({ ...IDLE, instant: keyedLast() });
  };

  /** 翻页方向 is part of what an export asks for, like the format: changed while a replace check or
   *  question is on its way, that export is given up and the next 导出 asks with the new direction. */
  const chooseDirection = (next: string) => {
    if (loading) return;
    setDirection(next);
    dropAsk();
    setError('');
    setRun({ ...IDLE, instant: keyedLast() });
  };

  /** Ask about replacing the chapter file, as it is now: 替换 replaces only that file. Answers
   *  whether there is nothing to ask about (the file is gone); a question overtaken meanwhile (another
   *  click, another format or folder) is dropped without being shown. */
  const askReplace = async (text: string, where: string, kind: string) => {
    const mine = ++asking.current;
    const fresh = await load(where);
    if (mine !== asking.current || !fresh) return true;
    const now = fresh.formats.find((f) => f.extension === kind);
    if (!now || !now.exists) return false;
    setAsk({ text, folder: where, extension: kind, seen: now.seen ?? '', target: now.target });
    return true;
  };

  /** export_to: a chapter file that is already there is replaced only after asking. ``agreed``: the
   *  question 替换 answered; a file that appeared or changed since is never replaced, and an answer
   *  about another format or folder than the one chosen now replaces nothing. */
  const start = async (agreed: Ask | null = null) => {
    if (!plan || !format || loading) return;
    if (agreed && (agreed.extension !== extension || agreed.folder !== folder)) {
      dropAsk();
      return;
    }
    const replace = agreed !== null;
    const seen = agreed?.seen ?? '';
    const keyed = keyedLast();
    if (!format.perPage && format.exists && !replace) {
      if (await askReplace(`「${baseName(format.target)}」已经存在，要替换它吗？`, folder, extension)) return;
      // Closed while it was being checked: the export asked for is given up, not started unseen.
      if (gone.current) return;
    }
    dropAsk();
    setError('');
    setRun({ state: 'loading', done: 0, total: plan.pages, message: '正在保存修改…', result: null, instant: keyed, name: format.name });
    // What is typed is saved first; a change that cannot be saved stops the export (it is shown).
    if (!(await live.current.ed.settleForExport()) || gone.current) {
      setRun(IDLE);
      return;
    }
    setRun((r) => ({ ...r, message: '正在导出整章…' }));
    try {
      const job = await api<Job<ExportResult>>('POST', '/api/export/start', { extension, folder, direction, replace, seen });
      const result = await waitJob(job, (j) =>
        setRun((r) => ({ ...r, done: j.done, total: j.total || r.total, message: j.message || r.message })),
      );
      setRun((r) => ({ ...r, state: 'done', done: r.total, result, message: result.message }));
      const { wb: workbench, ed: editor } = live.current;
      workbench.say(result.message, 'info', 15000, { label: '打开文件夹', run: () => void workbench.reveal(result.folder) });
      void editor.refreshState();
      void load(folder);
    } catch (failure) {
      const text = failure instanceof Error ? failure.message : String(failure);
      setRun(IDLE);
      if (text.includes('要替换')) {
        if (!(await askReplace(text, folder, extension))) setError(text);
      } else setError(text);
    }
  };

  // Ctrl+Shift+E (export_all) and 存到导出文件夹 (export_book_here) start as soon as the plan is in.
  useEffect(() => {
    if (!plan) return;
    if (!focused.current) {
      focused.current = true;
      root.current?.querySelector<HTMLElement>('.plan-card[aria-checked="true"]')?.focus();
    }
    if (request.start && !autoStarted.current) {
      autoStarted.current = true;
      void start();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plan]);

  /** Another folder (chosen, or the one beside the project again): what was said about the last one
   *  (exported, a question about replacing a file there, a refusal) goes with it. */
  const moveTo = (where: string) => {
    if (loading) return;
    setRun(IDLE);
    dropAsk();
    setError('');
    setFolder(where);
    // The same folder chosen again while its plan is missing (it failed, or is still on its way):
    // asked again, as a new folder would be.
    if (where === folder && planWhere !== folder) void load(where);
  };

  const changeFolder = async () => {
    const chosen = await shell.pickFolder('请输入导出位置的完整路径：');
    if (!chosen) return;
    moveTo(chosen);
  };

  /** export_current / export_sound_effects / export_book: their own save dialogs. */
  const single = (kind: ExportKind) => {
    ed.setExporting(null);
    void ed.exportFile(kind);
  };

  // Enter on a format card exports it (the dialog's default button); Ctrl+Enter from anywhere;
  // Ctrl+E, as its key says, saves the current page alone.
  const onKey = (event: React.KeyboardEvent) => {
    if (event.ctrlKey && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'e') {
      event.preventDefault();
      if (!loading) single('page');
      return;
    }
    if (event.key !== 'Enter' || event.altKey || event.shiftKey) return;
    const target = event.target as HTMLElement;
    if (event.ctrlKey || target.closest('.plans')) {
      event.preventDefault();
      void start();
    }
  };

  const groups = plan ? [...new Set(plan.formats.map((f) => f.group))] : [];
  // Once exported, where it really went (PNG pages go to a folder of their own when the chosen one
  // already holds files of the same names): that is what 复制路径 copies and 打开文件夹 opens.
  const result = run.state === 'done' ? run.result ?? null : null;
  // Another folder chosen, its plan not here yet (or not had): that folder is shown, being checked —
  // never the last one's path, to copy or to export to.
  const checking = Boolean(plan) && planWhere !== folder;
  const destination = result
    ? (format?.perPage || result.files.length !== 1 ? result.folder : result.files[0])
    : checking ? folder || plan?.default || '' : format?.target ?? plan?.folder ?? '';

  return (
    <Sheet
      eyebrow={<Eyebrow no="05" zh="導出" en="EXPORT" />}
      title="导出整章"
      detail={plan?.heading}
      labelledBy="export-title"
      onClose={ask ? dropAsk : loading ? undefined : close}
      wide
      footer={
        ask ? (
          <div className="ex-ask" role="alertdialog" aria-label="替换导出文件" aria-describedby="ex-ask-text">
            <Icon name="alert" size={14} />
            <span id="ex-ask-text" className="ex-ask-text mr-auto">
              {ask.text}
              <span className="ex-ask-path num">{ask.target}</span>
            </span>
            <button type="button" className="btn btn-quiet" autoFocus onClick={dropAsk}>保留</button>
            <button type="button" className="btn btn-primary" onClick={() => void start(ask)}>替换</button>
          </div>
        ) : (
          <>
            <span className="sheet-foot-note ex-note" data-state={error ? 'error' : run.state} aria-live="polite">
              {run.state === 'done' && <Icon name="check" size={13} />}
              {error || (run.state === 'idle' ? format?.summary : run.message)}
            </span>
            {run.state === 'done' && run.result && (
              <button type="button" className="btn btn-quiet" onClick={() => void wb.reveal(run.result!.folder)}>
                <Icon name="folderOpen" size={14} />
                打开文件夹
              </button>
            )}
            <button type="button" className="btn btn-quiet" disabled={loading} onClick={close}>
              {run.state === 'done' ? '关闭' : '取消'}
            </button>
            <DownloadRing
              state={run.state}
              progress={run.total ? run.done / run.total : 0}
              label={`导出 ${format?.name ?? ''}`}
              busyLabel={`正在导出 ${run.done}/${run.total}`}
              doneLabel={`${run.name || format?.name || ''} 已导出，再按一次重新导出`}
              title="导出（Enter）"
              disabled={!format}
              instant={run.instant}
              onClick={() => void start()}
            />
          </>
        )
      }
    >
      <div className="ex" ref={root} onKeyDown={onKey} aria-busy={loading || undefined}>
        {plan ? (
          <>
            <div className="ex-picker">
              <div className="ex-groups" aria-hidden="true">
                {groups.map((g) => <span key={g}>{g}</span>)}
              </div>
              <PlanPicker
                label="导出格式"
                columns={3}
                value={extension}
                onChange={choose}
                disabled={loading}
                className="ex-plans"
                options={plan.formats.map((f) => ({
                  value: f.extension,
                  name: f.name,
                  note: NOTES[f.name],
                  mark: <span className="ex-ext">{f.extension}</span>,
                  title: `${f.group} · ${f.description}`,
                }))}
              />
            </div>
            <p className="ex-desc" aria-live="polite">{format?.description}</p>
            {extension === '.epub' && (
              <select className="field ex-direction" aria-label="翻页方向" value={direction} disabled={loading}
                onChange={(e) => chooseDirection(e.target.value)}>
                {plan.directions.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}
              </select>
            )}
            <div className="ex-dest">
              <span className="field-label">
                {result ? '已保存到' : !checking ? '保存到' : planFailed === folder ? '未能核对' : '正在核对'}
              </span>
              <MiddlePath path={destination} />
              {checking && planFailed === folder ? (
                <button type="button" className="btn btn-sm btn-quiet" onClick={() => void load(folder)}>重试</button>
              ) : (
                <CopyMorph text={destination} label="复制路径" className="btn-sm btn-quiet" disabled={checking} />
              )}
              <button type="button" className="btn btn-sm btn-quiet" disabled={loading} onClick={() => void changeFolder()}>
                更改位置…
              </button>
            </div>
            {folder && folder !== plan.default && (
              <button type="button" className="link ex-reset" disabled={loading} onClick={() => moveTo('')}>
                改回工程旁的「{baseName(plan.default)}」
              </button>
            )}
            <div className="ex-single">
              <span className="ex-single-head">单独一份</span>
              <button type="button" className="link" disabled={loading} onClick={() => single('page')}>
                当前页图片…
                <kbd>Ctrl E</kbd>
              </button>
              <button type="button" className="link" disabled={loading} onClick={() => single('effects')}>
                当前页拟声词透明层…
              </button>
              <button type="button" className="link" disabled={loading} onClick={() => single('book')}>
                整章漫画包 CBZ · 另存到…
              </button>
            </div>
          </>
        ) : (
          <p className="ex-desc">正在读取导出位置…</p>
        )}
      </div>
    </Sheet>
  );
}
