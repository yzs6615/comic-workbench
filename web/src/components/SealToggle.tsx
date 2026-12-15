// 朱砂方章「自動」: a 1px vermilion seal when auto-continue is on, an unstamped grey one when off.
import { useState } from 'react';

export function SealToggle({ on, onChange }: { on: boolean; onChange: (next: boolean) => void }) {
  const [stamp, setStamp] = useState(0);
  return (
    <button
      type="button"
      className="seal"
      aria-pressed={on}
      aria-label="自动接续"
      title={on
        ? '自动接续：开 — 整章找完对白后打开「翻译对白」，发送前由你确认；整章翻完后带你去下一步（原文疑点、整章校对或导出）'
        : '自动接续：关 — 找完对白、翻完整章后停在原处，下一步由你开始（导入后自动找对白是另一个开关）'}
      key={stamp}
      data-stamp={stamp ? '' : undefined}
      onClick={(event) => {
        if (event.detail !== 0) setStamp((n) => n + 1); // the stamp press is for the pointer only
        onChange(!on);
      }}
    >
      自動
    </button>
  );
}
