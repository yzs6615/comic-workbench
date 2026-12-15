// 模型服务 in the translation sheet: a common service picked from a menu (its address filled in,
// its usual models offered as chips, its live model list one press away), or any address that
// speaks the OpenAI chat-completions protocol, typed by hand (自定义 API).
import { useEffect, useId, useRef, useState } from 'react';
import { Icon } from '../components/Icon';
import { api } from '../lib/api';
import type { ModelProvider } from '../lib/types';
import { Menu, type MenuEntry } from './Menu';

type Field = 'endpoint' | 'model' | 'key';

const tidy = (address: string) => address.trim().replace(/\/+$/, '').toLowerCase();
/** The preset whose address this is (model_catalog.provider_for); null for a custom API. */
export const providerFor = (providers: ModelProvider[], endpoint: string) =>
  providers.find((p) => tidy(p.endpoint) === tidy(endpoint)) ?? null;
const hostOf = (address: string) => {
  try {
    return new URL(address).host;
  } catch {
    return address;
  }
};

const REGIONS: [ModelProvider['region'], string][] = [['国内', '国内服务'], ['海外', '海外服务'], ['本机', '本机运行']];

interface Listing {
  endpoint: string;
  models: string[];
  error: string;
  busy: boolean;
}

export function ModelService({
  providers,
  endpoint,
  model,
  apiKey,
  hasKey,
  invalid,
  fieldRef,
  onChange,
}: {
  providers: ModelProvider[];
  endpoint: string;
  model: string;
  apiKey: string;
  /** A key for this address is kept on this computer. */
  hasKey: boolean;
  invalid: string | null;
  fieldRef: (name: Field) => (el: HTMLInputElement | null) => void;
  onChange: (patch: { endpoint?: string; model?: string; key?: string }) => void;
}) {
  const preset = providerFor(providers, endpoint);
  // The address field shows for a custom API, or once 改地址 asks for it. No address yet: the
  // picker asks for a service first (自定义 API is one of its choices).
  const [editing, setEditing] = useState(!preset && endpoint.trim() !== '');
  const [menu, setMenu] = useState<DOMRect | null>(null);
  const [listing, setListing] = useState<Listing | null>(null);
  const pick = useRef<HTMLButtonElement>(null);
  const address = useRef<HTMLInputElement | null>(null);
  const chips = useRef<HTMLDivElement>(null);
  const seq = useRef(0);
  const latest = useRef({ model, apiKey });
  latest.current = { model, apiKey };
  const autoTried = useRef(new Set<string>());
  const listId = `cw-models-${useId()}`;

  const showAddress = editing || (!preset && endpoint.trim() !== '');
  const blank = !preset && !showAddress;
  const suggested = preset?.models ?? [];
  const live = listing && tidy(listing.endpoint) === tidy(endpoint) ? listing : null;

  /** GET <address>/models with the key typed now (else the one kept for this address). A list
   *  fetched on its own, for a service on this computer, never sends a typed key. */
  const fetchModels = async (auto: boolean) => {
    const target = endpoint.trim();
    if (!target) return;
    const n = ++seq.current;
    setListing((prev) => ({ endpoint: target, models: prev && tidy(prev.endpoint) === tidy(target) ? prev.models : [], error: '', busy: true }));
    let next: Listing;
    try {
      const reply = await api<{ models: string[]; error: string }>('POST', '/api/translate/models', {
        endpoint: target, key: auto ? '' : latest.current.apiKey,
      });
      next = { endpoint: target, models: reply.models, error: reply.error, busy: false };
    } catch (error) {
      next = { endpoint: target, models: [], error: error instanceof Error ? error.message : String(error), busy: false };
    }
    if (n !== seq.current) return;
    setListing(next);
    // Nothing chosen yet: the service's first model is the natural start.
    if (!next.error && next.models.length && !latest.current.model.trim()) onChange({ model: next.models[0] });
  };

  // A service on this computer answers at once and needs no key: its list is fetched on its own.
  useEffect(() => {
    if (!preset?.local || autoTried.current.has(preset.endpoint)) return;
    autoTried.current.add(preset.endpoint);
    void fetchModels(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preset?.id]);

  const choose = (provider: ModelProvider) => {
    const stays = tidy(provider.endpoint) === tidy(endpoint);
    const keep = stays || provider.models.some((m) => m.id === model);
    onChange({
      endpoint: provider.endpoint,
      model: keep ? model : provider.models[0]?.id ?? '',
      // A key belongs to one service: never carry a typed key over to another.
      ...(stays ? {} : { key: '' }),
    });
    setEditing(false);
  };

  const custom = () => {
    setEditing(true);
    if (preset) onChange({ endpoint: '', key: '' });
    requestAnimationFrame(() => address.current?.focus());
  };

  const entries: MenuEntry[] = [
    ...REGIONS.flatMap(([region, heading]) => {
      const rows = providers.filter((p) => p.region === region);
      return rows.length
        ? [{ heading }, ...rows.map((p) => ({ label: p.name, hint: hostOf(p.endpoint), checked: preset?.id === p.id, onSelect: () => choose(p) }))]
        : [];
    }),
    'sep',
    { label: '自定义 API…', hint: 'OpenAI 兼容', checked: !preset, onSelect: custom },
  ];

  // Chips are one radio group: arrows move the choice, 0ms.
  const onChipKey = (event: React.KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step || !suggested.length) return;
    event.preventDefault();
    const at = suggested.findIndex((m) => m.id === model);
    const next = (at + step + suggested.length) % suggested.length;
    onChange({ model: suggested[next].id });
    chips.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
  };

  let hint = '';
  if (live?.busy) hint = '正在获取模型列表…';
  else if (live?.error) hint = live.error;
  else if (live) hint = live.models.length ? `已获取 ${live.models.length} 个模型，在输入框里选择或搜索。` : '这个服务没有列出可用于对话的模型，请直接输入模型名。';

  const listed = [...suggested.map((m) => m.id), ...(live?.models ?? [])].filter((id, i, all) => all.indexOf(id) === i);
  const checkedChip = suggested.some((m) => m.id === model);

  return (
    <fieldset className="tr-service ms">
      <legend>模型服务</legend>

      <div className="sheet-field tr-wide">
        <div className="field-head">
          <span className="field-label" id={`${listId}-provider`}>服务商</span>
          {preset && !showAddress && (
            <button type="button" className="link" onClick={() => {
              setEditing(true);
              requestAnimationFrame(() => address.current?.focus());
            }}>
              改地址
            </button>
          )}
        </div>
        <button
          ref={(el) => {
            pick.current = el;
            // With no address field shown, a missing address is chosen here.
            if (!showAddress) fieldRef('endpoint')(el as unknown as HTMLInputElement | null);
          }}
          type="button"
          className="field ms-pick"
          data-blank={blank ? '' : undefined}
          aria-haspopup="menu"
          aria-expanded={Boolean(menu)}
          aria-labelledby={`${listId}-provider ${listId}-picked`}
          aria-invalid={blank && invalid === 'endpoint' ? true : undefined}
          onClick={() => setMenu(menu ? null : pick.current!.getBoundingClientRect())}
        >
          <span className="ms-name" id={`${listId}-picked`}>{preset ? preset.name : blank ? '选择服务商' : '自定义 API'}</span>
          {!blank && <span className="ms-region">{preset ? preset.region : 'OpenAI 兼容'}</span>}
          <span className="ms-host num">
            {preset && !showAddress ? preset.endpoint.replace(/^https?:\/\//, '') : blank ? 'DeepSeek、通义千问、Kimi、OpenAI、Claude、Ollama…' : ''}
          </span>
          <Icon name="chevronDown" size={12} />
        </button>
        {menu && (
          <Menu x={menu.left} y={menu.bottom} anchor={menu} owner={pick.current} entries={entries} label="选择模型服务"
            onClose={() => setMenu(null)} />
        )}
        {showAddress && (
          <input
            ref={(el) => {
              address.current = el;
              fieldRef('endpoint')(el);
            }}
            className="field num"
            aria-label="服务地址"
            value={endpoint}
            placeholder="https://…/v1（兼容 OpenAI 的 chat/completions）"
            spellCheck={false}
            aria-invalid={invalid === 'endpoint' ? true : undefined}
            onChange={(e) => onChange({ endpoint: e.target.value })}
          />
        )}
      </div>

      <div className="sheet-field tr-wide">
        <div className="field-head">
          <span className="field-label" id={`${listId}-model`}>模型</span>
          <button type="button" className="link" disabled={!endpoint.trim() || live?.busy}
            title="向这个服务查询它提供的模型（使用下面填的密钥；没填则用这台电脑上保存的）" onClick={() => void fetchModels(false)}>
            <Icon name="download" size={12} />
            {live?.busy ? '正在获取…' : '获取模型列表'}
          </button>
        </div>
        {suggested.length > 0 && (
          <div ref={chips} className="ms-chips" role="radiogroup" aria-label="推荐模型" onKeyDown={onChipKey}>
            {suggested.map((m, i) => (
              <button
                key={m.id}
                type="button"
                role="radio"
                className="ms-chip"
                aria-checked={model === m.id}
                tabIndex={model === m.id || (!checkedChip && i === 0) ? 0 : -1}
                onClick={() => onChange({ model: m.id })}
              >
                <span className="num">{m.id}</span>
                {m.note && <small>{m.note}</small>}
              </button>
            ))}
          </div>
        )}
        <input
          ref={fieldRef('model')}
          className="field num"
          list={listId}
          aria-labelledby={`${listId}-model`}
          value={model}
          placeholder={suggested.length ? '或输入其他模型名' : live?.models.length ? '选择或输入模型名' : '模型名称'}
          spellCheck={false}
          autoComplete="off"
          aria-invalid={invalid === 'model' ? true : undefined}
          onChange={(e) => onChange({ model: e.target.value })}
        />
        <datalist id={listId}>
          {listed.map((id) => <option key={id} value={id} />)}
        </datalist>
        {hint && <p className={`ms-hint ${live?.error ? 'bad' : ''}`} aria-live="polite">{hint}</p>}
      </div>

      <label className="sheet-field">
        <span className="field-label">API 密钥</span>
        <input
          ref={fieldRef('key')}
          className="field"
          type="password"
          value={apiKey}
          autoComplete="off"
          spellCheck={false}
          placeholder={hasKey && !apiKey ? '已保存在本机，留空沿用' : preset?.local ? '无需密钥' : '粘贴 API 密钥'}
          aria-invalid={invalid === 'key' ? true : undefined}
          onChange={(e) => onChange({ key: e.target.value })}
        />
      </label>
      <p className="ms-keynote">
        {preset?.local ? (
          preset.note
        ) : preset ? (
          <>
            密钥在 <span className="ms-site num" title="可选中复制">{preset.keySite}</span> 获取。
            {preset.note && <> {preset.note}</>}
          </>
        ) : (
          '任何兼容 OpenAI 接口的服务都可以；本机服务可不填密钥。'
        )}
      </p>
    </fieldset>
  );
}
