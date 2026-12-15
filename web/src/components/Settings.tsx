// 设置 (Ctrl+,): one place for how the workbench looks and behaves — appearance, what happens after
// each step, the translation service, where the files live, the keys, and what is installed here.
// Every switch applies at once and moves in 0ms from the keyboard. The translation service is the
// exception: it is saved with its own button, so a key is never stored half-typed.
import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from 'react';
import { ModelService } from '../editor/ModelService';
import { api } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import { SHORTCUTS } from '../lib/shortcuts';
import type { ReviewMode, SettingsSection, TranslateDefaults } from '../lib/types';
import { useWorkbench } from '../store';
import { AskDiscard, Eyebrow, nudgeSheet, useHold } from './Chrome';
import { Icon } from './Icon';
import { InkSwitch } from './InkSwitch';
import { LeafTabs } from './LeafTabs';

const SECTIONS: { key: SettingsSection; zh: string; en: string; lead: string }[] = [
  { key: 'look', zh: '外观', en: 'APPEARANCE', lead: '界面的明暗、文字大小，和打开工程时各栏的样子。' },
  { key: 'flow', zh: '流程', en: 'WORKFLOW', lead: '一步做完之后，工作台替你接着做什么，校对要你看哪些句子。' },
  { key: 'translate', zh: '翻译', en: 'TRANSLATION', lead: '「翻译对白」打开时默认的译文语言和翻译服务。经典版工作台用的也是这一份。' },
  { key: 'files', zh: '文件', en: 'FILES', lead: '工程和书架存放在这台电脑的哪里。' },
  { key: 'keys', zh: '快捷键', en: 'SHORTCUTS', lead: '编辑页里的全部按键，与 F1 操作指南相同。' },
  { key: 'about', zh: '关于', en: 'ABOUT', lead: '版本，以及本机识别与排字组件的状态。' },
];

const REVIEW_MODES: { value: ReviewMode; title: string; detail: string }[] = [
  { value: 'anomalies', title: '只看异常', detail: '只有模型标出的原文疑点需要你过目；其余机器译文不必逐句定稿，翻完就能导出。' },
  { value: 'accept', title: '全按建议', detail: '原文疑点也自动按模型的建议改正，什么都不用看，翻完直接导出。' },
  { value: 'every', title: '逐句定稿', detail: '每一句都要你确认才算校对完成，适合要逐字把关的章节。' },
];

type Form = { language: string; channel: 'workbuddy' | 'api'; endpoint: string; model: string; key: string; remember: boolean };
const formOf = (s: TranslateDefaults): Form => ({
  language: s.language, channel: s.channel, endpoint: s.endpoint, model: s.model, key: '', remember: s.remember,
});
const sameForm = (a: Form, b: Form) =>
  a.language === b.language && a.channel === b.channel && a.endpoint.trim() === b.endpoint.trim()
  && a.model.trim() === b.model.trim() && !a.key.trim() && a.remember === b.remember;

function Row({ title, detail, keys, children, stacked = false }: {
  title: string;
  detail?: ReactNode;
  keys?: string;
  children: ReactNode;
  /** The control sits under the words (choices, long fields) instead of beside them. */
  stacked?: boolean;
}) {
  return (
    <div className={`st-row ${stacked ? 'stacked' : ''}`}>
      <div className="st-words">
        <h4>
          {title}
          {keys && <kbd className="st-kbd">{keys}</kbd>}
        </h4>
        {detail && <p>{detail}</p>}
      </div>
      <div className="st-control">{children}</div>
    </div>
  );
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="st-group" aria-label={title}>
      <h3 className="st-group-title">{title}</h3>
      {children}
    </section>
  );
}

export function SettingsRoom() {
  const wb = useWorkbench();
  const section = wb.settings ?? 'look';
  const hold = useHold();
  const tabs = useRef<HTMLDivElement>(null);
  const pane = useRef<HTMLDivElement>(null);
  const [defaults, setDefaults] = useState<TranslateDefaults | null>(null);
  const [loadError, setLoadError] = useState('');
  const [form, setForm] = useState<Form | null>(null);
  const [invalid, setInvalid] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [asking, setAsking] = useState(false);
  const fields = useRef<Record<string, HTMLInputElement | null>>({});
  const dirty = Boolean(defaults && form && !sameForm(form, formOf(defaults)));

  const close = () => {
    if (dirty) setAsking(true);
    else wb.setSettings(null);
  };
  const go = (key: SettingsSection) => {
    wb.setSettings(key);
    pane.current?.scrollTo({ top: 0 });
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !asking) {
        event.preventDefault();
        close();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  // The translation defaults are read when their section is first shown.
  useEffect(() => {
    if (section !== 'translate' || defaults) return;
    let alive = true;
    api<TranslateDefaults>('GET', '/api/translate/settings')
      .then((s) => {
        if (!alive) return;
        setDefaults(s);
        setForm(formOf(s));
      })
      .catch((error) => alive && setLoadError(error instanceof Error ? error.message : String(error)));
    return () => {
      alive = false;
    };
  }, [section, defaults]);

  const onTabKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    if (!step && event.key !== 'Home' && event.key !== 'End') return;
    event.preventDefault();
    const at = SECTIONS.findIndex((s) => s.key === section);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? SECTIONS.length - 1 : (at + step + SECTIONS.length) % SECTIONS.length;
    go(SECTIONS[next].key);
    tabs.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus();
  };

  /** 校对方式: through the open editor when there is one (it also takes the doubts' suggestions). */
  const setReview = (mode: ReviewMode) => {
    if (mode === wb.prefs.reviewMode) return;
    if (wb.view === 'project') window.dispatchEvent(new CustomEvent('cw:editor', { detail: `reviewMode:${mode}` }));
    else void wb.savePrefs({ reviewMode: mode });
  };

  const save = async (): Promise<boolean> => {
    if (!form) return false;
    setSaving(true);
    setInvalid(null);
    try {
      const saved = await api<TranslateDefaults>('PUT', '/api/translate/settings', {
        language: form.language, channel: form.channel, endpoint: form.endpoint.trim(), model: form.model.trim(),
        key: form.key.trim(), remember: form.remember,
      });
      setDefaults(saved);
      setForm(formOf(saved));
      wb.toast('翻译设置已保存。');
      return true;
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      const field = /模型名称/.test(message) ? 'model' : /密钥/.test(message) ? 'key' : /地址|网址|http/i.test(message) ? 'endpoint' : null;
      setInvalid(field);
      if (field) fields.current[field]?.focus();
      wb.toast(message, 'error');
      return false;
    } finally {
      setSaving(false);
    }
  };

  // Closing the window with changed settings asks like any other unsaved change.
  useUnsaved(dirty, { save, discard: () => wb.setSettings(null), describe: '翻译设置改过了，还没有保存。' });

  const forgetKey = async () => {
    if (!defaults) return;
    try {
      const saved = await api<TranslateDefaults>('PUT', '/api/translate/settings', { endpoint: defaults.endpoint, forgetKey: true });
      setDefaults(saved);
      setForm((f) => (f ? { ...f, key: '' } : f));
      wb.toast('已从这台电脑删除这个地址的密钥。');
    } catch (error) {
      wb.toast(error instanceof Error ? error.message : String(error), 'error');
    }
  };

  const current = SECTIONS.find((s) => s.key === section)!;
  const number = String(SECTIONS.indexOf(current) + 1).padStart(2, '0');
  const p = wb.prefs;

  return (
    <div className="scrim" onMouseDown={(event) => event.target === event.currentTarget && nudgeSheet()}>
      <section ref={hold} className="sheet st" role="dialog" aria-modal="true" aria-labelledby="st-title">
        <aside className="st-nav">
          <div className="st-brand">
            <Eyebrow no="設" zh="设置" en="SETTINGS" />
            <h2 id="st-title">设置</h2>
          </div>
          <div ref={tabs} className="st-tabs" role="tablist" aria-orientation="vertical" aria-label="设置分区" onKeyDown={onTabKey}>
            {SECTIONS.map((s, i) => (
              <button
                key={s.key}
                type="button"
                role="tab"
                id={`st-tab-${s.key}`}
                aria-selected={s.key === section}
                aria-controls="st-pane"
                tabIndex={s.key === section ? 0 : -1}
                className="st-tab"
                onClick={() => go(s.key)}
              >
                <span className="st-no num">{String(i + 1).padStart(2, '0')}</span>
                <span className="st-zh">{s.zh}</span>
                <span className="st-en">{s.en}</span>
              </button>
            ))}
          </div>
          <p className="st-note">开关即时生效，只有翻译服务要按「保存」。</p>
        </aside>

        <div ref={pane} id="st-pane" className="st-pane" role="tabpanel" aria-labelledby={`st-tab-${section}`}>
          <header className="st-head">
            <Eyebrow no={number} zh={current.zh} en={current.en} />
            <h3>{current.zh}</h3>
            <p>{current.lead}</p>
          </header>

          {section === 'look' && (
            <>
              <Group title="界面">
                <Row title="主题" keys="Ctrl Shift T" detail="原稿是白天用的米白纸色；墨韻是夜里用的深色，画面更暗、不刺眼。">
                  <LeafTabs
                    label="主题"
                    variant="serif"
                    value={p.theme}
                    instantRef={wb.themeInstant}
                    onChange={(theme, viaKeyboard) => wb.setTheme(theme, viaKeyboard)}
                    options={[
                      { value: 'light', label: '原稿', title: '日间原稿风' },
                      { value: 'dark', label: '墨韻', title: '夜间爱藏风' },
                    ]}
                  />
                </Row>
                <Row title="大字可读" keys="Ctrl Shift L" detail="把界面上的提示和正文放大一档，适合高分屏或离屏幕较远时。导出图片的字号不受影响。">
                  <InkSwitch label="大字可读" checked={p.largeText} onChange={() => wb.toggleLarge()} />
                </Row>
              </Group>
              <Group title="画布">
                <Row title="按状态着色" keys="T" detail="给每处对白整块铺上状态色：原文疑点红、排不下紫、待核对橙、机器稿金、已定稿绿。编辑页里按 T 随时开关。">
                  <InkSwitch label="按状态着色" checked={p.tint} onChange={(on) => void wb.savePrefs({ tint: on })} />
                </Row>
              </Group>
              <Group title="打开工程时">
                <Row title="显示左侧页次栏" detail="页面缩略图一列。窗口窄时可以收起，编辑页左上角的按钮随时展开。">
                  <InkSwitch label="显示左侧页次栏" checked={p.railOpen} onChange={(on) => void wb.savePrefs({ railOpen: on })} />
                </Row>
                <Row title="显示右侧对白栏" detail="本页对白清单和所选对白的原文、译文。">
                  <InkSwitch label="显示右侧对白栏" checked={p.inspectorOpen} onChange={(on) => void wb.savePrefs({ inspectorOpen: on })} />
                </Row>
                <Row title="折起「角色」" detail="对白栏里说话人、听话人一节默认收起，需要时再点开。">
                  <InkSwitch label="折起角色" checked={p.foldRoles} onChange={(on) => void wb.savePrefs({ foldRoles: on })} />
                </Row>
                <Row title="折起「嵌字」" detail="对白栏里字体、字号一节默认收起。">
                  <InkSwitch label="折起嵌字" checked={p.foldLettering} onChange={(on) => void wb.savePrefs({ foldLettering: on })} />
                </Row>
              </Group>
            </>
          )}

          {section === 'flow' && (
            <>
              <Group title="自动">
                <Row title="导入后自动找对白" detail="导入图片或文件夹后，马上在后台圈出气泡、读出原文。需要本机识别模型。">
                  <InkSwitch label="导入后自动找对白" checked={p.autoFind} onChange={(on) => void wb.savePrefs({ autoFind: on })} />
                </Row>
                <Row
                  title="自动接续"
                  detail="整章找完对白后，自动打开「翻译对白」，发送前仍由你确认；整章翻译完成后，自动带你去下一步：有原文疑点就定位到第一处，逐句定稿时打开整章校对，可以导出时打开导出。顶栏的「自動」印章是同一个开关。"
                >
                  <InkSwitch label="自动接续" checked={p.autoContinue} onChange={(on) => void wb.savePrefs({ autoContinue: on })} />
                </Row>
              </Group>
              <Group title="校对方式">
                <div className="st-choices" role="radiogroup" aria-label="校对方式">
                  {REVIEW_MODES.map((m) => (
                    <button
                      key={m.value}
                      type="button"
                      role="radio"
                      aria-checked={p.reviewMode === m.value}
                      className="choice st-choice"
                      onClick={() => setReview(m.value)}
                    >
                      <span className="radio" aria-hidden="true" />
                      <span className="st-choice-words">
                        <b>{m.title}{m.value === 'anomalies' && <i>推荐</i>}</b>
                        <span>{m.detail}</span>
                      </span>
                    </button>
                  ))}
                </div>
                <p className="st-aside">选「全按建议」时，已打开章节里的原文疑点会马上按建议改正；其他章节在下次翻译完成时改正。顶栏「校对」菜单里也能切换。</p>
              </Group>
            </>
          )}

          {section === 'translate' && (
            <>
              {!form || !defaults ? (
                <p className="st-aside">{loadError || '正在读取翻译设置…'}</p>
              ) : (
                <>
                  <Group title="默认">
                    <Row title="译文语言" detail="翻成哪种语言。每次翻译前仍可在「翻译对白」里改。">
                      <select
                        className="field st-select"
                        aria-label="译文语言"
                        value={form.language}
                        onChange={(event) => setForm({ ...form, language: event.target.value })}
                      >
                        {defaults.languages.map((l) => <option key={l.value} value={l.value}>{l.label}</option>)}
                      </select>
                    </Row>
                    <Row title="翻译方式" stacked detail="WorkBuddy：把每批对白复制到 WorkBuddy 桌面版，再把回复粘回来，不花 API 额度。模型 API：自动发给你填的模型服务，按用量计费。">
                      <div className="st-choices two" role="radiogroup" aria-label="翻译方式">
                        {([['workbuddy', 'WorkBuddy 桌面', '复制粘贴，不花额度'], ['api', '模型 API', '自动发送，按用量计费']] as const).map(([value, title, note]) => (
                          <button
                            key={value}
                            type="button"
                            role="radio"
                            aria-checked={form.channel === value}
                            className="choice st-choice"
                            onClick={() => setForm({ ...form, channel: value })}
                          >
                            <span className="radio" aria-hidden="true" />
                            <span className="st-choice-words"><b>{title}</b><span>{note}</span></span>
                          </button>
                        ))}
                      </div>
                    </Row>
                  </Group>
                  {form.channel === 'api' && (
                    <Group title="模型服务">
                      <div className="st-service">
                        <ModelService
                          providers={defaults.providers}
                          endpoint={form.endpoint}
                          model={form.model}
                          apiKey={form.key}
                          hasKey={defaults.hasKey}
                          invalid={invalid}
                          fieldRef={(name) => (el) => {
                            fields.current[name] = el;
                          }}
                          onChange={(patch) => setForm({ ...form, ...patch })}
                        />
                      </div>
                      <Row
                        title="在这台电脑上记住密钥"
                        detail={defaults.secure ? '密钥用 Windows 加密保存，只有你的账户能解开。关掉后只在本次打开期间使用。' : '这台电脑无法加密保存，密钥只在本次打开期间使用。'}
                      >
                        <InkSwitch label="记住密钥" checked={form.remember && defaults.secure} disabled={!defaults.secure}
                          onChange={(on) => setForm({ ...form, remember: on })} />
                      </Row>
                      {defaults.hasKey && (
                        <Row title="已保存的密钥" detail="这个地址的密钥保存在这台电脑上。不再用这个服务时可以删掉。">
                          <button type="button" className="btn btn-quiet danger-text" onClick={() => void forgetKey()}>删除密钥</button>
                        </Row>
                      )}
                    </Group>
                  )}
                  {dirty && (
                    <div className="st-savebar" role="region" aria-label="保存翻译设置">
                      <span>翻译设置有改动，还没保存。</span>
                      <button type="button" className="btn btn-quiet" disabled={saving} onClick={() => setForm(formOf(defaults))}>还原</button>
                      <button type="button" className="btn btn-primary" disabled={saving} onClick={() => void save()}>
                        {saving ? '正在保存…' : '保存'}
                      </button>
                    </div>
                  )}
                </>
              )}
            </>
          )}

          {section === 'files' && wb.boot && (
            <Group title="位置">
              <Row title="工程文件夹" stacked detail="新建、导入的章节工程（.comicproj）默认存在这里。">
                <div className="st-path">
                  <code title={wb.boot.folders.projects}>{wb.boot.folders.projects}</code>
                  <button type="button" className="btn btn-quiet" onClick={() => void wb.reveal(wb.boot!.folders.projects)}>
                    <Icon name="folderOpen" size={14} />
                    打开
                  </button>
                </div>
              </Row>
              <Row title="书架资料" stacked detail="作品书架和阅读进度保存在这个文件里，与经典版工作台共用。">
                <div className="st-path">
                  <code title={wb.boot.folders.library}>{wb.boot.folders.library}</code>
                  <button type="button" className="btn btn-quiet" onClick={() => void wb.reveal(wb.boot!.folders.library)}>
                    <Icon name="reveal" size={14} />
                    在文件夹中显示
                  </button>
                </div>
              </Row>
            </Group>
          )}

          {section === 'keys' && (
            <div className="st-keys">
              <Group title="全局">
                <dl className="st-keylist">
                  {([['Ctrl+,', '设置'], ['Ctrl+O', '打开工程…'], ['Ctrl+N', '新建空工程'],
                    ['Ctrl+I', '导入图片…'], ['Ctrl+Shift+I', '导入文件夹…']] as [string, string][]).map(([k, v]) => (
                    <div key={k}><dt><kbd>{k}</kbd></dt><dd>{v}</dd></div>
                  ))}
                </dl>
              </Group>
              {SHORTCUTS.map(([group, rows]) => (
                <Group key={group} title={group}>
                  <dl className="st-keylist">
                    {rows.map(([k, v]) => (
                      <div key={k}><dt><kbd>{k}</kbd></dt><dd>{v}</dd></div>
                    ))}
                  </dl>
                </Group>
              ))}
            </div>
          )}

          {section === 'about' && wb.boot && (
            <Group title="这台电脑">
              <dl className="st-facts">
                <div><dt>版本</dt><dd className="num">v{wb.boot.version}</dd></div>
                <div><dt>运行方式</dt><dd>{wb.inShell ? '桌面窗口' : '浏览器预览'}</dd></div>
                <div><dt>本地服务</dt><dd><span className="st-dot" />已连接</dd></div>
                <div>
                  <dt>识别模型</dt>
                  <dd>
                    <span className={`st-dot ${wb.boot.modelsAvailable ? '' : 'warn'}`} />
                    {wb.boot.modelsAvailable ? '就绪，可以自动找对白' : '缺少，只能用 Windows 文字识别或手动画框'}
                  </dd>
                </div>
                <div><dt>嵌字字体</dt><dd className="num">{wb.boot.fonts} 款</dd></div>
                <div><dt>经典版</dt><dd>双击「启动经典版工作台.bat」打开，和这里共用工程、书架与翻译设置。</dd></div>
              </dl>
            </Group>
          )}
        </div>

        <button type="button" className="icon-btn st-close" aria-label="关闭设置（Esc）" title="关闭（Esc）" onClick={close}>
          <Icon name="close" size={14} />
        </button>
      </section>
      {asking && (
        <AskDiscard
          eyebrow={<Eyebrow no="設" zh="设置" en="SETTINGS" />}
          title="翻译设置还没保存"
          detail="关闭会丢掉刚才改的语言、翻译方式或模型服务。"
          keep="回去保存"
          onKeep={() => setAsking(false)}
          onDiscard={() => {
            setAsking(false);
            wb.setSettings(null);
          }}
        />
      )}
    </div>
  );
}
