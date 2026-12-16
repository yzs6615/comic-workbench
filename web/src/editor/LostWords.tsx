// 没能写入的文字: words typed into a line that was deleted, split or merged elsewhere before they
// could be saved. They stay here, selectable and copyable, until the user gives each up; leaving the
// work asks about them, and a refresh keeps them (EditorContext keepLost).
import { useEffect, useRef, useState } from 'react';
import { CopyMorph } from '../components/CopyMorph';
import { useEditor } from './EditorContext';

export function LostWords() {
  const ed = useEditor();
  const [asking, setAsking] = useState<number | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (!ed.lostWords.length) return null;

  // 放弃 asks once more on the same button for a moment: the words are the only copy.
  const giveUp = (key: number) => {
    clearTimeout(timer.current);
    if (asking === key) {
      setAsking(null);
      ed.dropLost(key);
      return;
    }
    setAsking(key);
    timer.current = setTimeout(() => setAsking(null), 3000);
  };

  return (
    <aside className="lost-words" aria-label="没能写入的文字">
      <header className="lw-head">
        <span className="lw-title">没能写入的文字</span>
        <span className="lw-why">对白已在别处删掉，这些字还没有放进任何一句</span>
      </header>
      <ol className="lw-list">
        {ed.lostWords.map((item) => (
          <li key={item.key} className="lw-item">
            <p className="lw-from num">{item.page ? `原第 ${item.page} 页 · 对白 ${item.line}` : `原对白 ${item.line}`}</p>
            <p className="lw-text" tabIndex={0}>{item.words}</p>
            <div className="lw-actions">
              <CopyMorph className="btn-sm" text={item.words} label="复制" />
              <button type="button" className={`btn btn-sm lw-drop ${asking === item.key ? 'asking' : ''}`}
                onClick={() => giveUp(item.key)}>
                {asking === item.key ? '确定放弃' : '放弃'}
              </button>
            </div>
          </li>
        ))}
      </ol>
    </aside>
  );
}
