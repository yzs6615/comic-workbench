// Translation, as the desktop window does it: TranslationDialog (what, how, where it goes, what is
// missing; folded to one line once the settings are known), WorkBuddyExchange (copy each batch's
// prompt out, paste the reply back, every reply checked) and 翻译记录. Every word the dialog says
// comes from server/translate.py, which asks the desktop modules themselves.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AskDiscard, Eyebrow, Sheet } from '../components/Chrome';
import { CopyMorph } from '../components/CopyMorph';
import { Icon } from '../components/Icon';
import { InkSwitch } from '../components/InkSwitch';
import { LeafTabs } from '../components/LeafTabs';
import { PlanPicker } from '../components/PlanPicker';

import { ApiError } from '../lib/api';
import { useUnsaved } from '../lib/pending';
import { shell } from '../lib/shell';
import { afterStart, type TranslateState, type Channel, type TierKey, type TranslatePlan, type TranslateRun, type TranslateScope, type TranslateSettings } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { ModelService } from './ModelService';

interface Form {
  scope: TranslateScope;
  language: string;
  tier: TierKey;
  channel: Channel;
  endpoint: string;
  model: string;
  key: string;
  imageEndpoint: string;
  imageModel: string;
  imageKey: string;
  redo: boolean;
  remember: boolean;
  /** 只发文字: no pictures of the page go with the text, not even the local ones. */
  textOnly: boolean;
}

/** What the dialog was last left showing without sending (never a key): a stray close, or a
 *  look at the canvas, does not cost the choices made. Sent settings are saved by the server. */
type Draft = Pick<Form, 'language' | 'tier' | 'channel' | 'endpoint' | 'model' | 'imageEndpoint' | 'imageModel' | 'remember' | 'textOnly'>;
let draft: Draft | null = null;
// 只发文字 is kept for the rest of this session once chosen, sent or not.
let textOnlyChosen = false;
const draftOf = ({ language, tier, channel, endpoint, model, imageEndpoint, imageModel, remember, textOnly }: Form): Draft =>
  ({ language, tier, channel, endpoint, model, imageEndpoint, imageModel, remember, textOnly });

type Step = { kind: 'settings' } | { kind: 'exchange'; plan: TranslatePlan } | { kind: 'preview'; plan: TranslatePlan; back: Step };

const DEPTH: Record<TierKey, number> = { quick: 1, standard: 2, fine: 3, generative: 0 };
const TITLES: Record<TranslateScope, string> = {
  selected: '翻译这句', page: '翻译本页', chapter: '翻译整章', roles: '重译角色变更的对白',
};

/** A context meter for each tier: how much of the chapter the model reads around a line. */
function Depth({ tier }: { tier: TierKey }) {
  if (tier === 'generative') return <Icon name="image" size={13} />;
  return (
    <span className="plan-depth">
      {[1, 2, 3].map((n) => (
        <i key={n} data-on={n <= DEPTH[tier] ? '' : undefined} />
      ))}
    </span>
  );
}

export function TranslateFlow() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const request = ed.translating;
  const [settings, setSettings] = useState<TranslateSettings | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [plan, setPlan] = useState<TranslatePlan | null>(null);
  /** The settings (form) the plan shown was made for. */
  const [planFor, setPlanFor] = useState('');
  const [step, setStep] = useState<Step>({ kind: 'settings' });
  const [folded, setFolded] = useState(false);
  const [visible, setVisible] = useState(false);
  const visibleNow = useRef(false);
  visibleNow.current = visible;
  const [sending, setSending] = useState(false);
  const sendingNow = useRef(false);
  sendingNow.current = sending;
  /** WorkBuddy replies handed to a run: kept until that run has written them all. If it ends
   *  without (refused, stopped), they come back into the exchange the next time it opens, to be
   *  checked again there; nothing old is applied by itself. */
  /** Replies the run under way was given: once it has written them all they are let go of. */
  const [held, setHeld] = useState<Held | null>(null);
  /** WorkBuddy replies runs could not write, by the prompt of the batch each answers. A batch is
   *  let go of only when a run writes it or the user gives it up; another run's success elsewhere
   *  leaves the rest. */
  const [kept, setKept] = useState<ReadonlyMap<string, string>>(new Map());
  const planSeq = useRef(0);
  /** One per opening of the sheet: an answer that arrives after it was closed starts nothing. */
  const opening = useRef(0);
  const quickTried = useRef(false);
  const fields = useRef<Record<string, HTMLInputElement | null>>({});
  const restored = useRef(false);
  const formNow = useRef(form);
  formNow.current = form;

  /** Plan the settings shown once more (what was planned changed elsewhere): the same form, asked anew. */
  const replan = useCallback(() => setForm((f) => (f ? { ...f } : f)), []);
  const stepNow = useRef<Step>(step);
  stepNow.current = step;
  /** The plan WorkBuddy replies were checked against is gone (404) or out of date (412): nothing is
   *  shown as ready any more. The replies are kept under their prompts and filled back in, to be
   *  checked again, into the batches of the plan made now whose prompts are unchanged. */
  const keepAndReplan = useCallback((replies: string[], prompts: string[], status: number) => {
    setKept((before) => {
      const next = new Map(before);
      prompts.forEach((prompt, i) => { if (replies[i]?.trim()) next.set(prompt, replies[i]); });
      return next;
    });
    setStep({ kind: 'settings' });
    replan();
    wb.say(`${status === 412 ? '要发送的内容在别处改过' : '翻译设置在别处变过'}，这次没有发送。`
      + `已按现在的内容重新整理；${replies.some((r) => r.trim()) ? '粘贴的回复都保留着，' : ''}再点「下一步」打开 WorkBuddy 翻译，`
      + '提示没变的批次会自动填回并重新核对。', 'warn', 15000);
  }, [replan, wb]);

  const reset = useCallback(() => {
    opening.current += 1;
    planSeq.current += 1;
    ed.setTranslating(null);
    setSettings(null);
    setForm(null);
    setPlan(null);
    setVisible(false);
    setSending(false);
    setStep({ kind: 'settings' });
  }, [ed]);
  /** Closed without sending: the choices are kept for the next time it opens. */
  const close = useCallback(() => {
    // Not while the run is being started: it may already be under way (then 停止 in the status bar).
    if (sendingNow.current) return;
    const current = formNow.current;
    if (current && current.scope !== 'roles') draft = draftOf(current);
    reset();
  }, [reset]);

  // Open: the remembered settings, and the scope asked for (TranslationDialog.__init__).
  useEffect(() => {
    if (!request) return;
    let alive = true;
    quickTried.current = false;
    api<TranslateSettings>('GET', '/api/translate/settings')
      .then((s) => {
        if (!alive) return;
        const scope = request.scope === 'selected' && request.selectedId === null ? 'page' : request.scope;
        const roles = scope === 'roles';
        // TranslationDialog(affected=…): fine tier, the language the queued lines were translated into.
        const language = (roles && request.language) || s.language;
        const saved: Form = {
          scope, language: s.languages.find((l) => l.value.toLowerCase() === language.toLowerCase())?.label ?? language,
          tier: roles ? 'fine' : s.tier, channel: s.channel, endpoint: s.endpoint, model: s.model, key: '',
          imageEndpoint: s.imageEndpoint, imageModel: s.imageModel, imageKey: '',
          redo: scope === 'selected', remember: s.remember, textOnly: textOnlyChosen,
        };
        // The unsent choices come back (not for 重译这句, which goes straight out with saved settings).
        const back = draft && !roles && !request.quick ? draft : null;
        restored.current = Boolean(back && JSON.stringify(draftOf({ ...saved, ...back })) !== JSON.stringify(draftOf(saved)));
        setSettings(s);
        setForm(back ? { ...saved, ...back } : saved);
      })
      .catch((error) => {
        wb.fail(error);
        close();
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request?.stamp]);

  // Every change asks the server what the dialog would now say (refresh + update_delivery).
  useEffect(() => {
    if (!form || !request) return;
    const seq = ++planSeq.current;
    const key = JSON.stringify(form);
    const timer = setTimeout(() => {
      api<TranslatePlan>('POST', '/api/translate/plan', {
        ...form, pageId: request.pageId, selectedId: request.selectedId, ids: request.ids, expectSource: request.expectSource,
      })
        .then((next) => {
          if (seq === planSeq.current) {
            setPlan(next);
            setPlanFor(key);
          }
        })
        .catch((error) => {
          if (seq !== planSeq.current) return;
          wb.fail(error);
          // 重译这句 had nothing to show yet: the editor is the user's again (keys, menus, 翻译).
          if (!visibleNow.current) close();
        });
    }, plan ? 160 : 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [form]);

  const send = useCallback(
    async (current: TranslatePlan, replies?: string[], prompts?: string[]) => {
      if (!current.planId || !form) return;
      setSending(true);
      sendingNow.current = true;
      try {
        const state = await api<import('../lib/types').TranslateState>('POST', '/api/translate/start', {
          planId: current.planId, key: form.key, imageKey: form.imageKey, remember: form.remember, replies,
        });
        // Its first progress event may have arrived before this reply, or the run (and a later one)
        // may have ended before it: what was heard since stands.
        wb.setTranslate((prev) => afterStart(prev, state));
        if (replies && state.token !== undefined) setHeld({ token: state.token, replies, prompts: prompts ?? [] });
        draft = null;
        sendingNow.current = false;
        reset();
      } catch (error) {
        sendingNow.current = false;
        setSending(false);
        const expired = error instanceof ApiError && (error.status === 404 || error.status === 412);
        if (expired && replies && prompts) {
          keepAndReplan(replies, prompts, (error as ApiError).status);
          return;
        }
        wb.fail(error);
        // What was confirmed changed before it could leave: the sheet shows what a send would be now.
        if (error instanceof ApiError && error.status === 412) {
          replan();
          // 重译这句 went out without the sheet: it is shown now, to look over before sending again.
          if (!visibleNow.current) {
            setFolded(false);
            setVisible(true);
          }
        } else if (!visibleNow.current) {
          // Nothing to look at: the editor is the user's again (keys, menus, the next 翻译).
          close();
        }
      }
    },
    [close, form, keepAndReplan, replan, reset, wb],
  );

  // The run the replies went to has ended: all written, their batches are let go of; otherwise
  // each batch's reply is kept under its prompt (replacing an older one for the same prompt).
  useEffect(() => {
    const now = wb.translate;
    if (!held) return;
    let t: TranslateState;
    if (now.token === held.token) {
      if (now.running) return;
      t = now;
    } else if (now.token !== undefined && now.token > held.token) {
      // A later run has begun (another window's, say) since this one: how this one ended, as heard;
      // not heard (the window missed it), nothing is counted as written and every reply is kept.
      t = wb.runEnd(held.token) ?? { running: false, token: held.token, done: 0, error: '没有收到这一轮的结果' };
    } else {
      return;
    }
    const written = !t.error && !t.stopped && (t.total ?? 0) > 0 && t.done === t.total;
    // Batches are written in order and a run ends at the first one refused: the first ``done`` are in
    // the chapter (let go of), the rest are kept, each under its own prompt.
    const saved = written ? held.prompts.length : Math.max(0, Math.min(held.prompts.length, t.done ?? 0));
    setKept((before) => {
      const next = new Map(before);
      held.prompts.forEach((prompt, i) => {
        if (i < saved || !held.replies[i]?.trim()) next.delete(prompt);
        else next.set(prompt, held.replies[i]);
      });
      return next;
    });
    setHeld(null);
    if (!written) {
      wb.say(`${saved ? `WorkBuddy 的回复已写入 ${saved} 批，其余` : 'WorkBuddy 的回复'}没能全部用上，已保留：`
        + '再次选择 WorkBuddy 翻译时，原文和提示没变的批次会自动填回，核对后再用。', 'warn', 15000);
    }
  }, [held, wb]);
  const forget = useCallback((prompts: string[]) => setKept((before) => {
    const next = new Map(before);
    prompts.forEach((prompt) => next.delete(prompt));
    return next;
  }), []);
  useUnsaved(held !== null || kept.size > 0, {
    discard: () => {
      setHeld(null);
      setKept(new Map());
    },
    describe: held
      ? '正在把 WorkBuddy 的回复写入本章，还没有完成。'
      : 'WorkBuddy 的回复没能写入本章，只保留在这个页面里。离开后要回 WorkBuddy 重新复制。',
  });

  /** TranslationDialog.submit: a missing field takes the cursor; WorkBuddy goes to the exchange.
   *  It asks once more for the form as it stands, so a click right after typing never acts on an
   *  answer from a keystroke ago. */
  const checking = useRef<number | null>(null);
  const submit = useCallback(async () => {
    // One check at a time for this opening; one left over from an earlier opening holds nothing.
    if (!form || sending || checking.current === opening.current) return;
    // What the button said when it was clicked, and what the sheet (and its preview) showed would be
    // sent: only that is done.
    const clicked = plan?.ok;
    const shown = plan?.contents;
    const seq = ++planSeq.current;
    const opened = opening.current;
    let current: TranslatePlan;
    checking.current = opened;
    try {
      current = await api<TranslatePlan>('POST', '/api/translate/plan', {
        ...form, pageId: request?.pageId ?? null, selectedId: request?.selectedId ?? null, ids: request?.ids,
        expectSource: request?.expectSource,
      });
    } catch (error) {
      wb.fail(error);
      return;
    } finally {
      if (checking.current === opened) checking.current = null;
    }
    // 返回画布 (or Esc) while it was being asked: nothing is started, nothing sent.
    if (opened !== opening.current) return;
    // A setting changed while it was being asked (another channel, tier, scope…): the answer is
    // for settings no longer shown, so nothing is sent; the sheet shows the new ones to send.
    if (seq !== planSeq.current) {
      wb.say('等待期间改了翻译设置，这次没有发送。请确认现在的设置后再点。', 'warn', 8000);
      return;
    }
    setPlan(current);
    setPlanFor(JSON.stringify(form));
    // The settings as they are now call for something else than the button showed (it had not
    // caught up with a change): nothing is done; the button now says what a click will do.
    if (clicked !== current.ok) {
      wb.say(`设置刚改过，按钮现在是「${current.ok}」。确认后再点。`, 'warn', 8000);
      return;
    }
    // What would be sent is no longer what was shown (another window gave a line its source, made
    // one final…): nothing is sent; the sheet now says what a click will send, to be looked over.
    if (current.okEnabled && shown !== current.contents) {
      setFolded(false);
      setVisible(true);
      wb.say(`要发送的内容刚有变化：${current.count.split('。')[0]}。可以先预览，确认后再点「${current.ok}」。`, 'warn', 12000);
      return;
    }
    if (current.invalid) {
      setFolded(false);
      setVisible(true);
      requestAnimationFrame(() => fields.current[current.invalid!]?.focus());
      return;
    }
    if (!current.okEnabled || !current.planId) return;
    if (current.workbuddy) {
      setVisible(true);
      setStep({ kind: 'exchange', plan: current });
      return;
    }
    void send(current);
  }, [form, plan?.contents, plan?.ok, request, send, sending, wb]);

  // The first answer decides how the sheet opens: folded when settings are known and complete,
  // and 重译这句 sends at once then (open_translation(quick=True)).
  useEffect(() => {
    if (!plan || !settings || !request || quickTried.current) return;
    quickTried.current = true;
    // Choices brought back from last time are shown open, so they are seen before sending.
    const compact = request.scope !== 'roles' && settings.known && plan.ready && !restored.current;
    setFolded(compact);
    if (request.quick && compact && plan.okEnabled && !plan.invalid && !plan.workbuddy) {
      void send(plan);
      return;
    }
    setVisible(true);
  }, [plan, request, send, settings]);

  // Opened from the keyboard (Ctrl+T, F6), Enter goes on: the cursor starts on the main button.
  useEffect(() => {
    if (!visible || step.kind !== 'settings') return;
    requestAnimationFrame(() => {
      const ok = document.querySelector<HTMLButtonElement>('.tr-ok:not(:disabled)');
      (ok ?? document.querySelector<HTMLElement>('.plan-card[aria-checked="true"], .tr-sheet [role="tab"]'))?.focus();
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible, step.kind]);

  if (!request || !visible || !form || !settings) return null;

  if (step.kind === 'exchange') {
    return <ExchangeSheet planId={step.plan.planId!} onBack={() => setStep({ kind: 'settings' })} onClose={close}
      onDone={(replies, prompts) => void send(step.plan, replies, prompts)} sending={sending}
      kept={kept} onForget={forget}
      onExpired={(replies, prompts) => { if (stepNow.current === step) keepAndReplan(replies, prompts, 404); }} />;
  }
  if (step.kind === 'preview') {
    // One plan throughout: its id names what is shown, its count of pictures says what is said about them.
    return <PreviewSheet planId={step.plan.planId!} pictures={step.plan.pictures ?? 0} onBack={(stale) => {
      if (stepNow.current !== step) return;               // not the preview shown now
      setStep(step.back);
      if (stale) replan();
    }} />;
  }

  // While a send is under way the settings it was made with stay as they are: what the sheet shows
  // is what is being sent, not a next choice that looks like it.
  const set = (patch: Partial<Form>) => {
    if (sendingNow.current) return;
    setForm((f) => (f ? { ...f, ...patch } : f));
  };
  const roles = form.scope === 'roles';
  const tiers = roles ? settings.tiers.filter((t) => t.key !== 'generative') : settings.tiers;
  // The plan shown was made for other settings (a change not answered yet): the button waits.
  const stale = Boolean(plan) && planFor !== JSON.stringify(form);
  const busy = !plan || stale;
  const invalid = plan?.invalid ?? null;
  const fieldProps = (name: NonNullable<TranslatePlan['invalid']>) => ({
    ref: (el: HTMLInputElement | null) => {
      fields.current[name] = el;
    },
    'aria-invalid': invalid === name ? true : undefined,
  });
  const scopes = settings.scopes.filter((s) => s.key !== 'selected' || request.selectedId !== null);

  return (
    <Sheet
      eyebrow={<Eyebrow no="04" zh="翻譯" en="TRANSLATE" />}
      title={TITLES[plan?.scope ?? form.scope]}
      onClose={close}
      wide
      footer={
        <>
          {/* Like the main button: a plan made for settings changed since is not shown as what goes out. */}
          <button type="button" className="btn btn-quiet btn-sm mr-auto" disabled={busy || sending || !plan?.preview || !plan.planId}
            onClick={() => plan?.planId && !busy && setStep({ kind: 'preview', plan, back: { kind: 'settings' } })}>
            <Icon name="eye" size={13} />
            预览发送内容
          </button>
          <button type="button" className="btn btn-quiet" title="取消本次操作，回到画布核对原文。按 N 可以补画漏掉的对白。" disabled={sending} onClick={close}>
            返回画布
          </button>
          <button type="button" className="btn btn-primary tr-ok" disabled={busy || sending || (!plan.okEnabled && !plan.invalid)} onClick={() => void submit()}>
            {sending ? '正在发送…' : stale ? '正在更新…' : plan?.ok ?? '…'}
          </button>
        </>
      }
    >
      <div className="tr-sheet" aria-disabled={sending || undefined}>
        <div className="tr-row">
          <span className="field-label">翻译范围</span>
          {roles ? (
            <span className="tr-fixed-scope">本次角色变化的对白</span>
          ) : (
            <LeafTabs
              label="翻译范围"
              value={form.scope}
              options={scopes.map((s) => ({ value: s.key, label: s.label }))}
              onChange={(scope) => set({ scope, redo: scope === 'selected' })}
            />
          )}
        </div>
        <p className="tr-count" aria-live="polite">{plan?.count ?? ' '}</p>

        {folded ? (
          <div className="tr-summary">
            <span className="tr-summary-text">{plan?.summary}</span>
            <button type="button" className="link" onClick={() => setFolded(false)}>
              更改设置
              <Icon name="chevronDown" size={12} />
            </button>
          </div>
        ) : (
          <>
            <div className="tr-block">
              <span className="field-label">翻译档位</span>
              <PlanPicker
                label="翻译档位"
                value={form.tier}
                onChange={(tier) => set({ tier })}
                options={tiers.map((t) => ({
                  value: t.key, name: t.name, note: t.note, mark: <Depth tier={t.key} />, title: t.description,
                }))}
              />
              <p className="tr-desc">{plan?.description ?? tiers.find((t) => t.key === form.tier)?.description}</p>
            </div>

            <div className="tr-grid">
              <label className="sheet-field">
                <span className="field-label">目标语言</span>
                <input className="field" list="cw-languages" value={form.language} placeholder="选择或输入语言"
                  onChange={(e) => set({ language: e.target.value })} />
                <datalist id="cw-languages">
                  {settings.languages.map((l) => <option key={l.value} value={l.label}>{l.value}</option>)}
                </datalist>
              </label>
              {plan?.showChannel !== false && (
                <div className="sheet-field">
                  <span className="field-label">文字翻译通道</span>
                  <LeafTabs
                    label="文字翻译通道"
                    value={form.channel}
                    options={[
                      { value: 'workbuddy', label: 'WorkBuddy 对话', title: 'WorkBuddy 桌面对话（手动复制粘贴）' },
                      { value: 'api', label: '模型 API', title: '模型 API（自动收发，需配置服务）' },
                    ]}
                    onChange={(channel) => set({ channel })}
                  />
                </div>
              )}
            </div>

            {plan?.showApi && (
              <ModelService
                providers={settings.providers}
                endpoint={form.endpoint}
                model={form.model}
                apiKey={form.key}
                hasKey={plan.hasKey}
                invalid={invalid}
                fieldRef={(name) => (el) => {
                  fields.current[name] = el;
                }}
                onChange={set}
              />
            )}

            {plan?.showImage && (
              <fieldset className="tr-service">
                <legend>图像服务</legend>
                <label className="sheet-field tr-wide">
                  <span className="field-label">图像服务地址</span>
                  <input className="field num" value={form.imageEndpoint} placeholder="https://…/v1" spellCheck={false}
                    {...fieldProps('imageEndpoint')} onChange={(e) => set({ imageEndpoint: e.target.value })} />
                </label>
                <label className="sheet-field">
                  <span className="field-label">图像模型</span>
                  <input className="field" value={form.imageModel} placeholder="支持图像编辑的模型" spellCheck={false}
                    {...fieldProps('imageModel')} onChange={(e) => set({ imageModel: e.target.value })} />
                </label>
                <label className="sheet-field">
                  <span className="field-label">图像服务密钥</span>
                  <input className="field" type="password" value={form.imageKey} autoComplete="off" spellCheck={false}
                    placeholder={plan.hasImageKey && !form.imageKey ? '已保存在本机，留空沿用' : '图像服务密钥'}
                    {...fieldProps('imageKey')} onChange={(e) => set({ imageKey: e.target.value })} />
                </label>
              </fieldset>
            )}

            <div className="tr-switches">
              {!roles && (
                <label className="tr-switch">
                  <InkSwitch checked={form.redo} label={plan?.redoLabel ?? '重新翻译范围内已有的机器译文'} onChange={(redo) => set({ redo })} />
                  <span>{plan?.redoLabel ?? '重新翻译范围内已有的机器译文'}</span>
                </label>
              )}
              {plan?.canPicture && (
                <label className="tr-switch" title="不附任何漫画截图，只把对白文字发给模型。">
                  <InkSwitch checked={form.textOnly} label="只发文字，不附截图" onChange={(textOnly) => {
                    textOnlyChosen = textOnly;
                    set({ textOnly });
                  }} />
                  <span>只发文字，不附截图</span>
                </label>
              )}
              {(plan?.showApi || plan?.showImage) && settings.secure && (
                <label className="tr-switch">
                  <InkSwitch checked={form.remember} label="在本机加密保存密钥" onChange={(remember) => set({ remember })} />
                  <span>在本机加密保存密钥</span>
                </label>
              )}
            </div>
          </>
        )}

        {(plan?.destination || plan?.issue) && (
          <div className={`tr-note ${plan.issue ? 'warn' : ''}`} role={plan.issue ? 'alert' : undefined}>
            <Icon name={plan.issue ? 'alert' : 'send'} size={13} />
            <span>{plan.issue || plan.destination}</span>
          </div>
        )}
      </div>
    </Sheet>
  );
}

/** WorkBuddyExchange: one batch at a time, each reply checked as it is pasted. */
/** WorkBuddy replies a run was given, with the prompt of each batch they answered. */
interface Held {
  token: number;
  replies: string[];
  prompts: string[];
}

function ExchangeSheet({ planId, onBack, onClose, onDone, sending, kept, onForget, onExpired }: {
  planId: string;
  onBack: () => void;
  onClose: () => void;
  /** The replies, with the prompt each batch was given (the run keeps both if it cannot write them). */
  onDone: (replies: string[], prompts: string[]) => void;
  sending: boolean;
  /** Replies runs could not write (TranslateFlow.kept), by prompt: filled back in only into a batch
   *  whose prompt is word for word the one they answered; a batch whose lines changed starts empty. */
  kept: ReadonlyMap<string, string>;
  /** The batches shown here are given up (放弃): their kept replies are let go of. */
  onForget: (prompts: string[]) => void;
  /** The plan is gone (planned over elsewhere): the replies, by prompt, to be kept and checked again. */
  onExpired: (replies: string[], prompts: string[]) => void;
}) {
  const { api } = useEditor();
  const wb = useWorkbench();
  const [info, setInfo] = useState<{ tier: string; language: string; batches: { label: string; prompt: string; count: number }[] } | null>(null);
  const [index, setIndex] = useState(0);
  const [drafts, setDrafts] = useState<string[]>([]);
  // Each answer names the reply it was for: it counts only while the reply is still that text.
  const [checks, setChecks] = useState<({ ok: boolean; error: string; text: string } | null)[]>([]);
  const [showPrompt, setShowPrompt] = useState(false);
  const [hint, setHint] = useState('');
  // Leaving with replies pasted but not used asks first: they exist nowhere else.
  const [leaving, setLeaving] = useState<null | { then: () => void }>(null);
  const reply = useRef<HTMLTextAreaElement>(null);
  const seq = useRef<number[]>([]);
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);
  const now = useRef({ drafts: [] as string[], prompts: [] as string[] });
  /** The reply each batch was last sent to be checked with. */
  const asked = useRef<string[]>([]);

  useEffect(() => {
    let alive = true;
    api<typeof info & object>('GET', `/api/translate/plans/${planId}/batches`)
      .then((r) => {
        if (!alive) return;
        setInfo(r);
        // A reply answers the prompt it was given: it comes back only where that prompt is the same.
        const back = r.batches.map((b) => kept.get(b.prompt) ?? '');
        setDrafts(back);
        setChecks(r.batches.map(() => null));
        seq.current = r.batches.map(() => 0);
        asked.current = [];
        if (kept.size) {
          // Which kept reply belonged to which batch of this plan cannot be told for those that do not
          // match (written since, out of this scope, or their lines changed): no count is given for them.
          const filled = back.filter((text) => text.trim()).length;
          const empty = back.length - filled;
          const refill = filled ? `已填回 ${filled} 批上次没能写入的回复（这几批的原文和提示都没有变），请逐批核对后再用。` : '';
          setHint(filled
            ? `${refill}${empty ? '其余批次没有对得上的旧回复，需要复制提示去 WorkBuddy 翻译。' : ''}`
            : '上次保留的回复与这次的批次对不上（原文或提示已经改过，或已经写入），没有填回，请复制提示去 WorkBuddy 翻译。');
        }
      })
      .catch((error) => {
        if (!alive) return;
        if (error instanceof ApiError && error.status === 404) onExpired([], []);
        else {
          wb.fail(error);
          onBack();
        }
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planId]);

  const check = useCallback(
    (i: number, text: string) => {
      const n = ++seq.current[i];
      asked.current[i] = text;
      if (!text.trim()) {
        setChecks((c) => c.map((v, j) => (j === i ? null : v)));
        return;
      }
      api<{ ok: boolean; error: string }>('POST', `/api/translate/plans/${planId}/check`, { index: i, text })
        .then((result) => {
          if (seq.current[i] === n) setChecks((c) => c.map((v, j) => (j === i ? { ...result, text } : v)));
        })
        .catch((error) => {
          if (!mounted.current) return;
          // The plan was let go of (planned over elsewhere): the replies are kept and checked again
          // against the plan made now, as when 使用全部译文 finds it gone.
          if (error instanceof ApiError && error.status === 404) onExpired(now.current.drafts, now.current.prompts);
          else wb.fail(error);
        });
    },
    [planId, wb],
  );

  // Every batch whose reply changed is checked again, each on its own: turning to another batch
  // never leaves an edited one counted with its old answer.
  useEffect(() => {
    const timer = setTimeout(() => drafts.forEach((text, i) => {
      if (asked.current[i] !== text) check(i, text);
    }), 220);
    return () => clearTimeout(timer);
  }, [check, drafts]);

  now.current = { drafts, prompts: info?.batches.map((b) => b.prompt) ?? [] };
  const pasted = drafts.filter((d) => d.trim()).length;
  // Pasted replies exist nowhere else: leaving the work asks about them like any other unsaved change.
  // They are used only through 使用全部译文 once every batch checks out, so there is no 重试保存.
  // While they are being written (sending) they stay registered: the write may still be refused,
  // and then they are all that is left of the replies.
  useUnsaved(pasted > 0, {
    discard: onClose,
    focus: () => {
      setLeaving(null);
      requestAnimationFrame(() => reply.current?.focus());
    },
    describe: sending
      ? `正在把 WorkBuddy 翻译的 ${pasted} 批回复用到画布上，还没有完成。`
      : `WorkBuddy 翻译里粘贴的 ${pasted} 批回复还没有用到画布上。`,
  });

  if (!info) return null;
  // While the replies are being written the sheet stays (and takes no new text): if the write is
  // refused, the replies are still here with the reason; once it succeeds the sheet closes itself.
  const leave = (then: () => void) => () => {
    if (sending) return;
    if (pasted) setLeaving({ then });
    else then();
  };
  if (leaving) {
    return (
      <AskDiscard
        eyebrow={<Eyebrow no="04" zh="交換" en="WORKBUDDY" />}
        title={`放弃已粘贴的 ${pasted} 批回复？`}
        detail="这些回复还没有用到画布上，离开后要回 WorkBuddy 重新复制。"
        keep="继续粘贴"
        onKeep={() => setLeaving(null)}
        onDiscard={() => {
          // Given up here: the replies kept for these batches do not come back next time.
          onForget(info.batches.map((b) => b.prompt));
          leaving.then();
        }}
      />
    );
  }
  const batch = info.batches[index];
  // An answer counts only for the reply it was given; an edited reply waits for its new one.
  const answer = (i: number) => (checks[i] && checks[i]!.text === drafts[i] ? checks[i] : null);
  const ready = info.batches.filter((_, i) => answer(i)?.ok).length;
  const all = ready === info.batches.length;
  const current = answer(index);
  const remaining = info.batches.map((_, i) => i).filter((i) => !answer(i)?.ok);
  let detail = hint || '先点「复制本批提示」，再去 WorkBuddy 翻译。';
  if (current?.ok) detail = remaining.length ? `本批格式正确。请选择第 ${remaining[0] + 1} 批继续翻译。` : '回复格式正确。点「使用全部译文」回到画布校对。';
  else if (current?.error) detail = current.error;

  const paste = async () => {
    const text = await shell.readClipboard();
    if (text === null) {
      reply.current?.focus();
      setHint('请在回复框里按 Ctrl+V 粘贴。');
    } else if (text.trim()) {
      setDrafts((d) => d.map((v, j) => (j === index ? text : v)));
    } else {
      setHint('剪贴板里没有文字。');
    }
  };

  const go = (i: number) => {
    setIndex(i);
    setHint('');
  };

  return (
    <Sheet
      eyebrow={<Eyebrow no="04" zh="交換" en="WORKBUDDY" />}
      title="WorkBuddy 翻译"
      detail="每批在 WorkBuddy 新建一个任务，粘贴提示并发送。收到回复后，复制完整回复，回到这里粘贴。不用上传漫画文件。"
      onClose={leave(onClose)}
      wide
      footer={
        <>
          <button type="button" className="btn btn-quiet btn-sm mr-auto" disabled={sending} onClick={leave(onBack)}>
            <Icon name="chevronLeft" size={13} />
            返回设置
          </button>
          <span className="wb-ready num">已就绪 {ready} / {info.batches.length} 批</span>
          <button type="button" className="btn btn-primary" disabled={!all || sending}
            onClick={() => onDone(drafts, info.batches.map((b) => b.prompt))}>
            {sending ? '正在保存…' : '使用全部译文'}
          </button>
        </>
      }
    >
      <div className="wb-sheet">
        <div className="wb-steps" role="tablist" aria-label="翻译批次">
          <span className="wb-meta">{info.tier} · {info.language}</span>
          {info.batches.map((b, i) => (
            <button key={i} type="button" role="tab" aria-selected={i === index} className="wb-step num"
              data-state={answer(i)?.ok ? 'ok' : answer(i)?.error ? 'bad' : undefined} title={b.label} onClick={() => go(i)}>
              {String(i + 1).padStart(2, '0')}
            </button>
          ))}
        </div>

        <section className="wb-part">
          <div className="wb-part-head">
            <span className="wb-no">1</span>
            <span className="wb-title">复制提示，发给 WorkBuddy</span>
            <span className="wb-batch num">{batch.label}</span>
            <button type="button" className="link" onClick={() => setShowPrompt((v) => !v)}>
              {showPrompt ? '收起提示' : '查看提示'}
            </button>
            <CopyMorph text={batch.prompt} label="复制本批提示" className="btn-sm" autoFocus
              onCopied={() => {
                setHint('已复制。请粘贴到 WorkBuddy 的新任务中发送，再复制完整回复，回来按 Ctrl+V。');
                reply.current?.focus();
              }} />
          </div>
          {showPrompt && <pre className="wb-prompt" aria-label="发给 WorkBuddy 的翻译提示" tabIndex={0}>{batch.prompt}</pre>}
        </section>

        <section className="wb-part">
          <div className="wb-part-head">
            <span className="wb-no">2</span>
            <span className="wb-title">粘贴 WorkBuddy 的完整回复</span>
            <button type="button" className="btn btn-quiet btn-sm" disabled={sending} onClick={() => void paste()}>
              <Icon name="clipboard" size={13} />
              从剪贴板粘贴
            </button>
          </div>
          <textarea
            ref={reply}
            className="field wb-reply num"
            aria-label="WorkBuddy 的完整回复"
            placeholder="粘贴本批完整回复，可在这里修正格式或译文。"
            spellCheck={false}
            readOnly={sending}
            value={drafts[index] ?? ''}
            onChange={(e) => {
              const text = e.target.value;
              setDrafts((d) => d.map((v, j) => (j === index ? text : v)));
            }}
          />
          <p className={`wb-status ${current?.ok ? 'ok' : current?.error ? 'bad' : ''}`} aria-live="polite">
            {current?.ok && <Icon name="check" size={13} />}
            {detail}
          </p>
        </section>

        {info.batches.length > 1 && (
          <div className="wb-nav">
            <button type="button" className="btn btn-quiet btn-sm" disabled={index === 0} onClick={() => go(index - 1)}>上一批</button>
            <button type="button" className="btn btn-quiet btn-sm" disabled={index + 1 >= info.batches.length} onClick={() => go(index + 1)}>下一批</button>
          </div>
        )}
      </div>
    </Sheet>
  );
}

/** TranslationDialog.preview: each batch as it would be sent. */
interface PreviewItem {
  label: string;
  content: string;
  /** The pictures this batch sends, exactly as they leave (translation_pictures.region_pictures). */
  pictures?: { id: number; data: string }[];
  /** Regions too large to picture without showing most of the page: their text goes alone. */
  withheld?: number;
}

function PreviewSheet({ planId, pictures, onBack }: { planId: string; pictures: number; onBack: (stale?: boolean) => void }) {
  const { api } = useEditor();
  const wb = useWorkbench();
  const [items, setItems] = useState<PreviewItem[] | null>(null);
  const [open, setOpen] = useState(0);
  const shown = items?.reduce((n, item) => n + (item.pictures?.length ?? 0), 0) ?? 0;
  const withheld = items?.reduce((n, item) => n + (item.withheld ?? 0), 0) ?? 0;
  useEffect(() => {
    // Left (返回) before it answered: the answer touches nothing, least of all what was opened since.
    let alive = true;
    api<{ items: PreviewItem[] }>('GET', `/api/translate/plans/${planId}/preview`)
      .then((r) => alive && setItems(r.items))
      .catch((error) => {
        if (!alive) return;
        // Changed since it was planned (412), or the plan is gone (404, settings planned over and
        // over in another window): back to the settings, planned anew.
        const stale = error instanceof ApiError && (error.status === 412 || error.status === 404);
        if (stale && (error as ApiError).status === 404) {
          wb.say('翻译设置在别处变过，已按现在的设置重新整理，请再点「预览发送内容」。', 'warn', 10000);
        } else {
          wb.fail(error);
        }
        onBack(stale);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [planId]);
  return (
    <Sheet eyebrow={<Eyebrow no="04" zh="預覽" en="PREVIEW" />} title="预览发送内容"
      detail={!pictures
        ? '核对将要发出的文字。漫画图片不会发送。'
        : items === null
          ? '核对将要发出的文字和截图。'
          : `核对将要发出的文字。另附 ${shown} 张局部截图（下方逐张可见，就是实际发送的图片）`
            + (withheld ? `；${withheld} 处文字区域太大，截图会接近整页，已改为只发文字。` : '。')}
      onClose={() => onBack()} wide
      footer={<button type="button" className="btn btn-primary" onClick={() => onBack()}>返回</button>}>
      {items === null ? (
        <p className="field-label">正在整理发送内容…</p>
      ) : (
        <div className="pv-list">
          {items.map((item, i) => (
            <section key={i} className="pv-item" data-open={open === i ? '' : undefined}>
              <button type="button" className="pv-head" aria-expanded={open === i} onClick={() => setOpen(open === i ? -1 : i)}>
                <Icon name={open === i ? 'chevronDown' : 'chevronRight'} size={12} />
                <span>{item.label}</span>
                <span className="pv-size num">{item.content.length.toLocaleString()} 字</span>
              </button>
              {open === i && (
                <div className="pv-body">
                  <CopyMorph text={item.content} label="复制" className="btn-sm pv-copy" />
                  <pre className="wb-prompt">{item.content}</pre>
                  {(item.pictures?.length || item.withheld) ? (
                    <div className="pv-shots">
                      <span className="field-label">
                        随这一批发送的截图 {item.pictures?.length ?? 0} 张{item.withheld ? ` · ${item.withheld} 处区域过大，只发文字` : ''}
                      </span>
                      <div className="pv-shot-row">
                        {item.pictures?.map((pic) => (
                          <figure key={pic.id} className="pv-shot">
                            <img src={pic.data} alt={`对白 ${pic.id} 周围的局部截图`} />
                            <figcaption className="num">对白 {pic.id}</figcaption>
                          </figure>
                        ))}
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </section>
          ))}
        </div>
      )}
    </Sheet>
  );
}

/** show_history: the project's translation runs, newest first. */
export function HistorySheet() {
  const ed = useEditor();
  const { api } = ed;
  const wb = useWorkbench();
  const [runs, setRuns] = useState<TranslateRun[] | null>(null);
  useEffect(() => {
    if (!ed.historyOpen) return;
    setRuns(null);
    api<{ runs: TranslateRun[] }>('GET', '/api/translate/history')
      .then((r) => setRuns(r.runs))
      .catch((error) => {
        wb.fail(error);
        ed.setHistoryOpen(false);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ed.historyOpen]);
  const none = (v: unknown) => (v === null || v === undefined ? '未提供' : String(v));
  const rows = useMemo(() => runs ?? [], [runs]);
  if (!ed.historyOpen) return null;
  return (
    <Sheet eyebrow={<Eyebrow no="04" zh="記録" en="HISTORY" />} title="翻译记录" onClose={() => ed.setHistoryOpen(false)} wide lightDismiss
      footer={<button type="button" className="btn btn-quiet" onClick={() => ed.setHistoryOpen(false)}>关闭</button>}>
      {runs === null ? (
        <p className="field-label">正在读取…</p>
      ) : rows.length === 0 ? (
        <p className="field-label">这个工程还没有翻译记录。</p>
      ) : (
        <div className="hist-wrap">
          <table className="hist num">
            <thead>
              <tr>
                <th>开始（UTC）</th><th>档位</th><th>模型或通道</th><th>目标语</th><th>保存</th>
                <th>批次</th><th>用时</th><th title="输入 / 输出 token">token</th><th>结果</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((run, i) => (
                <tr key={i} data-status={run.status}>
                  <td title={run.started}>{run.started.slice(5, 16)}</td><td>{run.tier}</td>
                  <td className="hist-model" title={run.model}>{run.model}</td><td>{run.language}</td>
                  <td>{run.saved.replace(/ /g, '')}</td><td>{run.requests}</td>
                  <td>{run.seconds === null ? '—' : `${run.seconds}s`}</td>
                  <td title={`输入 ${none(run.inputTokens)} · 输出 ${none(run.outputTokens)}`}>
                    {run.inputTokens === null && run.outputTokens === null ? '—' : `${none(run.inputTokens)}/${none(run.outputTokens)}`}
                  </td>
                  <td className="hist-result" title={run.note ? `${run.result}\n${run.note}` : run.result}>{run.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Sheet>
  );
}
