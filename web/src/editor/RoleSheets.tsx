// 角色与字体建议 (translation_advice_dialog.TranslationAdviceDialog) and 章节资料与人物关系
// (translation_notes_dialog.ChapterNotesDialog). Every check and word comes from server/roles.py.
import { useEffect, useMemo, useState } from 'react';
import { Eyebrow, Sheet } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { LeafTabs } from '../components/LeafTabs';
import { PaperFold } from '../components/PaperFold';
import { assetUrl } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import type { AdviceView, NotesValues, NotesView } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';

/** review_advice: what the model said of this line; nothing changes until a field is chosen. */
export function AdviceSheet() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const request = ed.advising!;
  const [advice, setAdvice] = useState<AdviceView | null>(null);
  const [family, setFamily] = useState('');
  const [roles, setRoles] = useState(false);
  const [lettering, setLettering] = useState(false);
  const [saving, setSaving] = useState(false);
  const close = () => ed.setAdvising(null);
  const base = `/api/session/pages/${request.pageId}/bubbles/${request.id}/advice`;

  useEffect(() => {
    api<AdviceView>('GET', base)
      .then((a) => {
        setAdvice(a);
        setFamily(a.families[0] ?? '');
      })
      .catch((error) => {
        wb.fail(error);
        ed.setAdvising(null);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request.stamp]);

  const apply = async () => {
    if (!advice || saving || !(roles || lettering)) return;
    setSaving(true);
    const done = await ed.post(base, { base: advice.base, roles, lettering, family });
    if (done) close();
    else setSaving(false);
  };

  return (
    <Sheet
      eyebrow={<Eyebrow no="04" zh="角色" en="ADVICE" />}
      title="角色与字体建议"
      detail="查看这句的模型回复，选择要采纳的字段。"
      onClose={close}
      footer={
        <>
          <button type="button" className="btn btn-quiet" onClick={close}>关闭</button>
          <button type="button" className="btn btn-primary" disabled={!advice || saving || !(roles || lettering)}
            onClick={() => void apply()}>
            采纳所选建议
          </button>
        </>
      }
    >
      {advice ? (
        <div className="adv">
          <div className="adv-plate" aria-label="试排">
            <img
              src={assetUrl(`${base}/sample.png`, { family, bold: advice.bold ? 'true' : 'false', k: advice.base })}
              alt={advice.translation}
              draggable={false}
            />
            <span className="adv-tag">试排 · {family}</span>
          </div>
          <dl className="adv-rows">
            {advice.rows.map((row) => (
              <div key={row.label} className="adv-row" data-warn={row.warn || undefined}>
                <dt>{row.label}</dt>
                <dd>{row.value}</dd>
              </div>
            ))}
            <div className="adv-row">
              <dt>试排字体</dt>
              <dd>
                <select className="field" aria-label="试排字体" value={family} onChange={(e) => setFamily(e.target.value)}>
                  {advice.families.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </dd>
            </div>
            <div className="adv-row"><dt>字重</dt><dd>{advice.weight}</dd></div>
            <div className="adv-row"><dt>建议字号</dt><dd className="num">{advice.size}</dd></div>
          </dl>
          <div className="adv-pick">
            <label className="tr-switch" data-disabled={!advice.rolesEnabled || undefined}>
              <InkSwitch checked={roles} disabled={!advice.rolesEnabled} onChange={setRoles} label="将建议填入空白角色" />
              <span>将建议填入空白角色</span>
            </label>
            <label className="tr-switch">
              <InkSwitch checked={lettering} onChange={setLettering} label="应用字体、字重和字号" />
              <span>应用字体、字重和字号</span>
            </label>
          </div>
        </div>
      ) : (
        <span className="pf-wait adv-wait"><PaperFold size={22} label="正在读取建议" /></span>
      )}
    </Sheet>
  );
}

type Tab = 'overview' | 'characters' | 'relationships' | 'glossary';
type TableKey = Exclude<Tab, 'overview'>;

const TABLES: Record<TableKey, { title: string; fields: string[]; labels: string[]; hint: string }> = {
  characters: {
    title: '人物口吻', fields: ['name', 'voice'], labels: ['角色名', '说话习惯'],
    hint: '角色名应与气泡里的名字一致。可记录角色在正式或亲密场合的说话习惯。',
  },
  relationships: {
    title: '对话关系', fields: ['speaker', 'listener', 'relationship', 'address'],
    labels: ['说话人', '听话人', '两人的关系', '对听话人的称呼'],
    hint: '按说话方向填写，例如小林对陈老师称“老师”。陈老师对小林的称呼可以另加一行。',
  },
  glossary: {
    title: '术语表', fields: ['source', 'target'], labels: ['原词', '约定译法'],
    hint: '填写作品里的地名、组织或专有词及约定译法。译入语言在「作品与剧情」中选择。',
  },
};

type Row = Record<string, string>;

/** ChapterNotesDialog: four leaves, saved together; a change made elsewhere meanwhile wins. */
export function NotesSheet() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const [view, setView] = useState<NotesView | null>(null);
  const [form, setForm] = useState<{ synopsis: string; chapter_summary: string; language: string; tables: Record<TableKey, Row[]> } | null>(null);
  const [tab, setTab] = useState<Tab>('overview');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);

  useEffect(() => {
    api<NotesView>('GET', '/api/notes')
      .then((v) => {
        setView(v);
        setForm({
          synopsis: v.values.synopsis, chapter_summary: v.values.chapter_summary,
          language: v.language || v.values.reference_language,
          tables: {
            characters: v.values.characters.map((r) => ({ ...r })),
            relationships: v.values.relationships.map((r) => ({ ...r })),
            glossary: v.values.glossary.map((r) => ({ ...r })),
          },
        });
      })
      .catch((error) => {
        wb.fail(error);
        ed.setNotesOpen(false);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const values = useMemo<NotesValues | null>(() => {
    if (!form) return null;
    const rows = (key: TableKey) =>
      form.tables[key]
        .map((r) => Object.fromEntries(TABLES[key].fields.map((f) => [f, (r[f] ?? '').trim()])))
        .filter((r) => Object.values(r).some(Boolean));
    return {
      synopsis: form.synopsis.trim(), chapter_summary: form.chapter_summary.trim(), reference_language: form.language.trim(),
      characters: rows('characters') as NotesValues['characters'],
      relationships: rows('relationships') as NotesValues['relationships'],
      glossary: rows('glossary') as NotesValues['glossary'],
    };
  }, [form]);

  const dirty = useMemo(() => {
    if (!view || !values) return false;
    const label = (tag: string) => view.languages.find((l) => l.value.toLowerCase() === tag.toLowerCase())?.label ?? tag;
    const before = { ...view.values, reference_language: label(view.values.reference_language) };
    const after = { ...values, reference_language: label(values.reference_language) };
    return JSON.stringify(before) !== JSON.stringify(after);
  }, [values, view]);

  const close = () => ed.setNotesOpen(false);
  // While the notes are being saved the sheet stays and its fields take no input: the answer
  // (saved and closed, or refused with the reason) is about exactly the notes that were sent.
  const tryClose = () => {
    if (saving) return;
    if (dirty) setAsking(true);
    else close();
  };

  const save = async (): Promise<boolean> => {
    if (!view || !values || saving) return false;
    setSaving(true);
    setError('');
    try {
      const saved = await api<NotesView>('PUT', '/api/notes', { values, base: view.values });
      wb.say(saved.message ?? '本章资料已保存。');
      close();
      return true;
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      setError(message);
      if (message.startsWith('请填写术语')) setTab('glossary');
      setSaving(false);
      return false;
    }
  };

  // Leaving the work asks about unsaved chapter notes like any other unsaved change.
  useUnsaved(dirty, { save, discard: close, describe: '本章资料改过了，还没有保存。' });

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Enter' && event.ctrlKey && !asking) {
        event.preventDefault();
        void save();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  if (asking) {
    return (
      <Sheet
        eyebrow={<Eyebrow no="03" zh="資料" en="NOTES" />}
        title="放弃资料修改？"
        detail="章节资料改过了，关闭后这些修改不会保存。"
        onClose={() => setAsking(false)}
        footer={
          <>
            <button type="button" className="btn btn-quiet" autoFocus onClick={() => setAsking(false)}>继续修改</button>
            <button type="button" className="btn btn-danger" onClick={close}>放弃</button>
          </>
        }
      />
    );
  }

  const count = (key: TableKey) => values?.[key].length ?? 0;
  const setRows = (key: TableKey, rows: Row[]) => setForm((f) => (f ? { ...f, tables: { ...f.tables, [key]: rows } } : f));

  return (
    <Sheet
      eyebrow={<Eyebrow no="03" zh="資料" en="NOTES" />}
      title="章节资料与人物关系"
      detail="翻译时会一并参考：剧情帮助理解上下文，人物口吻与对话关系决定称呼和语气，术语表统一译法。"
      onClose={tryClose}
      wide
      footer={
        <>
          <p className={`ro-sheet-note ${error ? 'warn' : ''}`} aria-live="polite">{error || (dirty ? '已修改，尚未保存' : '')}</p>
          <button type="button" className="btn btn-quiet" disabled={saving} onClick={tryClose}>取消</button>
          <button type="button" className="btn btn-primary" disabled={!form || saving} onClick={() => void save()}>
            {saving ? '正在保存…' : '保存资料'}
            <span className="kbd">Ctrl Enter</span>
          </button>
        </>
      }
    >
      {form && view ? (
        <div className="nt" inert={saving}>
          <LeafTabs
            label="章节资料"
            value={tab}
            onChange={(next) => setTab(next)}
            options={[
              { value: 'overview', label: '作品与剧情' },
              ...(Object.keys(TABLES) as TableKey[]).map((key) => ({
                value: key,
                label: (
                  <span className="nt-tab">
                    {TABLES[key].title}
                    <span className="num">{String(count(key)).padStart(2, '0')}</span>
                  </span>
                ),
              })),
            ]}
          />
          {tab === 'overview' ? (
            <div className="nt-overview">
              <label className="sheet-field">
                <span className="field-label">作品简介</span>
                <textarea className="field nt-text" value={form.synopsis} placeholder="作品设定、背景和主要人物"
                  onChange={(e) => setForm({ ...form, synopsis: e.target.value })} />
              </label>
              <label className="sheet-field">
                <span className="field-label">本章剧情</span>
                <textarea className="field nt-text" value={form.chapter_summary}
                  placeholder="本章发生了什么？可记下场景变化、伏笔和结尾揭示。"
                  onChange={(e) => setForm({ ...form, chapter_summary: e.target.value })} />
              </label>
              <label className="sheet-field nt-language">
                <span className="field-label">称呼与术语的译入语言</span>
                <input className="field" list="nt-languages" value={form.language} placeholder="选择或输入语言"
                  onChange={(e) => setForm({ ...form, language: e.target.value })} />
                <datalist id="nt-languages">
                  {view.languages.map((l) => <option key={l.value} value={l.label}>{l.value}</option>)}
                </datalist>
              </label>
            </div>
          ) : (
            <NotesTable key={tab} spec={TABLES[tab]} rows={form.tables[tab]} onChange={(rows) => setRows(tab, rows)} />
          )}
        </div>
      ) : (
        <span className="pf-wait adv-wait"><PaperFold size={22} label="正在读取章节资料" /></span>
      )}
    </Sheet>
  );
}

/** NotesTable: one row per entry; empty rows are dropped on save. */
function NotesTable({
  spec, rows, onChange,
}: {
  spec: (typeof TABLES)[TableKey];
  rows: Row[];
  onChange: (rows: Row[]) => void;
}) {
  const [focusRow, setFocusRow] = useState<number | null>(null);
  const columns = `repeat(${spec.fields.length}, minmax(0, 1fr)) 28px`;
  const add = () => {
    onChange([...rows, Object.fromEntries(spec.fields.map((f) => [f, '']))]);
    setFocusRow(rows.length);
  };
  return (
    <div className="nt-table">
      <p className="nt-hint">{spec.hint}</p>
      <div className="nt-head" style={{ gridTemplateColumns: columns }}>
        {spec.labels.map((label) => <span key={label}>{label}</span>)}
        <span />
      </div>
      <div className="nt-rows">
        {rows.length === 0 && <p className="nt-empty">还没有条目。</p>}
        {rows.map((row, i) => (
          <div key={i} className="nt-row" style={{ gridTemplateColumns: columns }}>
            {spec.fields.map((field, c) => (
              <input
                key={field}
                className="field"
                aria-label={`${spec.labels[c]}（第 ${i + 1} 行）`}
                value={row[field] ?? ''}
                autoFocus={focusRow === i && c === 0}
                onChange={(e) => onChange(rows.map((r, k) => (k === i ? { ...r, [field]: e.target.value } : r)))}
              />
            ))}
            <button type="button" className="icon-btn nt-del" aria-label={`删除第 ${i + 1} 行`} title="删除这一行"
              onClick={() => onChange(rows.filter((_, k) => k !== i))}>
              <Icon name="close" size={12} />
            </button>
          </div>
        ))}
      </div>
      <button type="button" className="btn btn-quiet btn-sm nt-add" onClick={add}>
        <Icon name="plus" size={13} />
        添加一行
      </button>
    </div>
  );
}
