// The page rail: thumbnails in chapter order with each page's progress as a screentone bar.
// Drag to reorder (pages_dragged), right-click for the page menu, F2 renames, Delete removes,
// ↑/↓ choose a page. 「+ 导入漫画」 adds pages to this chapter.
import { useEffect, useRef, useState } from 'react';
import { Eyebrow } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { assetUrl } from '../lib/api';
import type { PageInfo } from '../lib/types';
import { useWorkbench } from '../store';
import { useEditor } from './EditorContext';
import { Menu, type MenuEntry } from './Menu';

/** every: 逐句定稿, where a page is done once each line is final; otherwise once each is translated. */
function pageTone(page: PageInfo, scanning: boolean, translating = false, every = true): { tone: string; text: string } {
  if (scanning || page.scan_status === 'scanning') return { tone: 'check', text: '正在找对白…' };
  if (translating) return { tone: 'check', text: '正在翻译…' };
  if (page.scan_status === 'failed') return { tone: 'doubt', text: '识别失败' };
  if (page.doubts > 0) return { tone: 'doubt', text: `疑点 ${page.doubts}` };
  if (!page.regions) return { tone: 'muted', text: page.scanned ? '无对白' : '待找对白' };
  if (page.translated < page.regions) return { tone: 'todo', text: `译 ${page.translated}/${page.regions}` };
  if (!every) return { tone: 'done', text: page.final < page.regions ? `已译 ${page.translated}` : `已定稿 ${page.final}` };
  if (page.final < page.regions) return { tone: 'machine', text: `定 ${page.final}/${page.regions}` };
  return { tone: 'done', text: `已定稿 ${page.final}` };
}

export function PageRail() {
  const wb = useWorkbench();
  const ed = useEditor();
  const every = wb.prefs.reviewMode === 'every';
  const pages = ed.session.pages;
  const [menu, setMenu] = useState<{ x: number; y: number; id: number } | null>(null);
  const [drag, setDrag] = useState<{ id: number; over: number | null; after: boolean } | null>(null);
  const listRef = useRef<HTMLOListElement>(null);

  useEffect(() => {
    if (ed.pageId === null) return;
    listRef.current?.querySelector(`[data-page="${ed.pageId}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [ed.pageId]);

  const entries = (id: number): MenuEntry[] => {
    const index = pages.findIndex((p) => p.id === id);
    return [
      { heading: `第 ${index + 1} 页 · ${pages[index]?.name ?? ''}` },
      { label: '重命名…', hint: 'F2', onSelect: () => ed.setRenaming(id) },
      { label: '上移一页', disabled: index <= 0, onSelect: () => ed.movePage(id, -1) },
      { label: '下移一页', disabled: index >= pages.length - 1, onSelect: () => ed.movePage(id, 1) },
      'sep',
      { label: '在此页后插入图片…', onSelect: () => void wb.insertAfter(id) },
      'sep',
      { label: '删除这一页', hint: 'Delete', danger: true, onSelect: () => ed.deletePage(id) },
    ];
  };

  const drop = () => {
    if (!drag || drag.over === null || drag.over === drag.id) {
      setDrag(null);
      return;
    }
    const ids = pages.map((p) => p.id).filter((id) => id !== drag.id);
    let at = ids.indexOf(drag.over);
    if (drag.after) at += 1;
    ids.splice(at, 0, drag.id);
    setDrag(null);
    void ed.orderPages(ids, ed.pageId ?? drag.id, '拖动调整页序');
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    const index = pages.findIndex((p) => p.id === ed.pageId);
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      const next = pages[index + (event.key === 'ArrowDown' ? 1 : -1)];
      if (next) void ed.goToPage(next.id);
    } else if (event.key === 'Home' || event.key === 'End') {
      const next = event.key === 'Home' ? pages[0] : pages[pages.length - 1];
      if (next) void ed.goToPage(next.id);
    } else if ((event.key === 'Delete' || event.key === 'Backspace') && ed.pageId !== null) {
      ed.deletePage(ed.pageId);
    } else if (event.key === 'F2' && ed.pageId !== null) {
      ed.setRenaming(ed.pageId);
    } else if (event.key === 'ContextMenu' && ed.pageId !== null) {
      const el = listRef.current?.querySelector(`[data-page="${ed.pageId}"]`)?.getBoundingClientRect();
      if (el) setMenu({ x: el.left + 20, y: el.top + 20, id: ed.pageId });
    } else {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  };

  return (
    <nav className="rail" aria-label="章节页面">
      <header className="rail-head">
        <Eyebrow no="01" zh="頁次" en="PAGES" />
        <span className="rail-count num">{String(pages.length).padStart(2, '0')}</span>
      </header>
      <ol
        ref={listRef}
        className="rail-list"
        role="listbox"
        aria-label="章节页面，上下键选页，F2 改页名，右键打开页面菜单"
        tabIndex={0}
        onKeyDown={onKeyDown}
      >
        {pages.map((page) => {
          const scanning = wb.scan.running && wb.scan.pageId === page.id;
          const translating = wb.translate.running && (wb.translate.batchPageIds ?? []).includes(page.id);
          const state = pageTone(page, scanning, translating, every);
          const ratio = page.regions ? (every ? page.final : page.translated) / page.regions : page.scanned ? 1 : 0;
          const over = drag && drag.over === page.id && drag.id !== page.id ? (drag.after ? 'after' : 'before') : undefined;
          return (
            <li
              key={page.id}
              data-page={page.id}
              role="option"
              aria-selected={page.id === ed.pageId}
              className="rail-page"
              data-drop={over}
              data-dragging={drag?.id === page.id ? '' : undefined}
              draggable
              title={`${page.name}\n${state.text}`}
              onClick={() => void ed.goToPage(page.id)}
              onContextMenu={(event) => {
                event.preventDefault();
                void ed.goToPage(page.id);
                setMenu({ x: event.clientX, y: event.clientY, id: page.id });
              }}
              onDragStart={(event) => {
                event.dataTransfer.effectAllowed = 'move';
                event.dataTransfer.setData('application/x-cw-page', String(page.id));
                setDrag({ id: page.id, over: null, after: false });
              }}
              onDragOver={(event) => {
                if (!drag) return;
                event.preventDefault();
                event.stopPropagation();
                const rect = event.currentTarget.getBoundingClientRect();
                const after = event.clientY > rect.top + rect.height / 2;
                if (drag.over !== page.id || drag.after !== after) setDrag({ ...drag, over: page.id, after });
              }}
              onDrop={(event) => {
                if (!drag) return;
                event.preventDefault();
                event.stopPropagation();
                drop();
              }}
              onDragEnd={() => setDrag(null)}
            >
              <span className="rp-thumb">
                <img
                  src={assetUrl(`/api/session/pages/${page.id}/thumbnail`, { w: 240, v: page.version })}
                  alt=""
                  loading="lazy"
                  draggable={false}
                />
                {(scanning || translating) && <span className="rp-scan" aria-hidden="true" />}
              </span>
              <span className="rp-meta">
                <span className="rp-no num">{String(page.index).padStart(2, '0')}</span>
                <span className="rp-state" data-tone={state.tone}>{state.text}</span>
              </span>
              <span className="rp-bar screentone" aria-hidden="true">
                <i style={{ width: `${Math.round(ratio * 100)}%` }} data-tone={state.tone} />
              </span>
            </li>
          );
        })}
      </ol>
      <footer className="rail-foot">
        <button type="button" className="btn btn-sm btn-quiet rail-add" onClick={() => void wb.importImages()} title="导入图片到本章（Ctrl+I）">
          <Icon name="plus" size={13} />
          导入漫画
        </button>
      </footer>
      {menu && (
        <Menu x={menu.x} y={menu.y} entries={entries(menu.id)} label="页面" onClose={() => setMenu(null)} />
      )}
    </nav>
  );
}
