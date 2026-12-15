// Confirmation sheets for imports that need a decision, and the progress sheet for any job.
import { useEffect, useState } from 'react';
import { Eyebrow, Sheet } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { PaperFold } from '../components/PaperFold';
import type { Candidate } from '../lib/types';
import { useWorkbench } from '../store';

function Choices({
  candidates,
  value,
  onChange,
  name,
}: {
  candidates: Candidate[];
  value: number | null;
  onChange: (index: number) => void;
  name: string;
}) {
  return (
    <div role="radiogroup" aria-label={name}>
      {candidates.map((c, i) => (
        <button
          key={c.source}
          type="button"
          role="radio"
          className="choice"
          aria-checked={value === i}
          onClick={() => onChange(i)}
          title={c.source}
        >
          <span className="radio" />
          <span className="choice-label">{c.label}</span>
          <span className="choice-meta num">{c.pages} 张</span>
        </button>
      ))}
    </div>
  );
}

export function ImportSheet() {
  const wb = useWorkbench();
  const pending = wb.pending;
  const [choice, setChoice] = useState<number | null>(null);
  const [chapterChoices, setChapterChoices] = useState<Record<number, number>>({});

  useEffect(() => {
    setChoice(null);
    // Pre-select the first candidate of every chapter that needs one; the user can change it.
    const preset: Record<number, number> = {};
    pending?.plan.chapters.forEach((ch, i) => {
      if (ch.candidates.length) preset[i] = 0;
    });
    setChapterChoices(preset);
  }, [pending]);

  if (!pending) return null;
  const { plan, paths } = pending;
  const close = () => wb.setPending(null);

  if (plan.kind === 'choose') {
    return (
      <Sheet
        eyebrow={<Eyebrow no="01" zh="導入" en="IMPORT" />}
        title={plan.title}
        detail={plan.detail}
        onClose={close}
        footer={
          <>
            <button type="button" className="btn btn-quiet" onClick={close}>取消</button>
            <button type="button" className="btn btn-primary" disabled={choice === null} onClick={() => void wb.runImport(paths, choice ?? undefined, undefined, pending.after)}>
              导入这个文件夹
            </button>
          </>
        }
      >
        <Choices candidates={plan.candidates} value={choice} onChange={setChoice} name="原图文件夹" />
        {plan.imageCount > 0 && <p className="sheet-note">另有 {plan.imageCount} 张散图会一起导入。</p>}
      </Sheet>
    );
  }

  // series
  const total = plan.chapters.reduce((sum, ch) => sum + ch.pages, 0);
  return (
    <Sheet
      eyebrow={<Eyebrow no="01" zh="上架" en="SERIES" />}
      title={plan.title}
      detail={plan.detail}
      onClose={close}
      footer={
        <>
          <span className="sheet-foot-note">
            <Icon name="shelf" size={13} /> 共 <span className="num">{plan.chapters.length}</span> 章 · <span className="num">{total}</span> 页
          </span>
          <button type="button" className="btn btn-quiet" onClick={close}>取消</button>
          <button type="button" className="btn btn-primary" onClick={() => void wb.runImport(paths, undefined, chapterChoices)}>
            导入整部作品
          </button>
        </>
      }
    >
      <ol className="chapter-plan">
        {plan.chapters.map((ch, i) => (
          <li key={ch.source}>
            <div className="cp-row">
              <span className="num cp-no">{String(i + 1).padStart(2, '0')}</span>
              <span className="cp-name" title={ch.source}>{ch.name}</span>
              <span className="num cp-pages">{ch.candidates.length ? '选择原图' : `${ch.pages} 页`}</span>
            </div>
            {ch.candidates.length > 0 && (
              <div className="cp-choices">
                <Choices
                  candidates={ch.candidates}
                  value={chapterChoices[i] ?? null}
                  onChange={(pick) => setChapterChoices((all) => ({ ...all, [i]: pick }))}
                  name={`${ch.name} 的原图文件夹`}
                />
              </div>
            )}
          </li>
        ))}
      </ol>
      {plan.skipped > 0 && <p className="sheet-note">已跳过 {plan.skipped} 个不是漫画图片的文件。</p>}
    </Sheet>
  );
}

/** Shown only when work takes longer than a blink, so quick opens never flash a sheet. */
export function BusySheet() {
  const { busy } = useWorkbench();
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!busy) {
      setVisible(false);
      return;
    }
    const timer = setTimeout(() => setVisible(true), 220);
    return () => clearTimeout(timer);
  }, [busy]);

  if (!busy || !visible) return null;
  const determinate = busy.total > 0;
  const ratio = determinate ? Math.min(1, busy.done / busy.total) : 0;
  return (
    <div className="scrim">
      <section className="sheet busy" role="alertdialog" aria-busy="true" aria-labelledby="busy-title">
        <div className="busy-body">
          <PaperFold size={30} label={busy.title} />
          <div className="min-w-0 flex-1">
            <h2 id="busy-title">{busy.title}</h2>
            <p className="busy-msg">{busy.message}</p>
          </div>
          {determinate && (
            <span className="busy-count num">
              {busy.done}<span>/{busy.total}</span>
            </span>
          )}
        </div>
        <div className={`progress ${determinate ? '' : 'indeterminate'}`}>
          <i style={determinate ? { width: `${ratio * 100}%` } : undefined} />
        </div>
      </section>
    </div>
  );
}
