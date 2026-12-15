// 作品书架 (shelf_dialog.ShelfDialog): books and their chapters on the home page. Reading opens the
// bilingual reader where the book was left; each chapter can still be opened in the editor. New
// books, adding chapters, their order, read marks, relinking a moved file and taking things off the
// shelf all live here. Nothing on disk is ever deleted: only the shelf entry, progress and bookmarks.
import { createContext, useContext, useEffect, useRef, useState } from 'react';
import { Eyebrow, Sheet } from '../components/Chrome';
import { Icon } from '../components/Icon';
import { Menu, type MenuEntry } from '../editor/Menu';
import { api, ApiError } from '../lib/api';
import { shell } from '../lib/shell';
import type { ShelfBook, ShelfChapter } from '../lib/types';
import { useWorkbench } from '../store';

type Ask =
  | { kind: 'new' }
  | { kind: 'book'; book: ShelfBook }
  | { kind: 'chapter'; chapter: ShelfChapter };

interface ShelfActions {
  ask: (ask: Ask) => void;
  fresh: number | null;
  run: (work: () => Promise<unknown>, done?: string) => Promise<boolean>;
  addChapters: (book: ShelfBook) => Promise<void>;
  addCurrent: (book: ShelfBook) => Promise<void>;
  relink: (chapter: ShelfChapter) => Promise<boolean>;
  read: (book: ShelfBook, chapter: ShelfChapter | null) => Promise<void>;
}

const Actions = createContext<ShelfActions | null>(null);
// Books left open stay open after reading and coming back.
const expanded = new Set<number>();
const useShelf = () => useContext(Actions)!;
const message = (error: unknown) => (error instanceof ApiError || error instanceof Error ? error.message : String(error));
const two = (n: number) => String(n).padStart(2, '0');

export function ShelfProvider({ children }: { children: React.ReactNode }) {
  const wb = useWorkbench();
  const [asking, setAsking] = useState<Ask | null>(null);
  const [fresh, setFresh] = useState<number | null>(null);

  const run = async (work: () => Promise<unknown>, done?: string) => {
    try {
      await work();
      if (done) wb.say(done);
      return true;
    } catch (error) {
      wb.toast(message(error), 'error');
      return false;
    } finally {
      await wb.refreshHome();
    }
  };

  const actions: ShelfActions = {
    ask: setAsking,
    fresh,
    run,
    addChapters: async (book) => {
      const paths = await shell.pickProjects();
      if (!paths.length) return;
      let count = 0;
      const ok = await run(async () => {
        count = (await api<{ count: number }>('POST', `/api/shelf/books/${book.id}/chapters`, { paths })).count;
      });
      if (ok) {
        setFresh(book.id);
        wb.say(`已把 ${count} 章加入《${book.title}》。`);
      }
    },
    addCurrent: async (book) => {
      const name = wb.session?.name ?? '当前工程';
      if (await run(() => api('POST', `/api/shelf/books/${book.id}/current`, undefined, { open: wb.session?.openId }), `已把「${name}」加入《${book.title}》。`)) setFresh(book.id);
    },
    relink: async (chapter) => {
      const path = await shell.pickProject();
      if (!path) return false;
      return run(() => api('POST', `/api/shelf/chapters/${chapter.id}/relink`, { path }), `已重新定位《${chapter.title}》。`);
    },
    // ShelfDialog._open_reader: a chapter whose file moved is relinked first.
    read: async (book, chapter) => {
      const target = chapter ?? book.chapters.find((c) => c.id === book.resume?.chapterId) ?? null;
      if (target && !target.exists) {
        wb.say(`找不到工程：${target.path}。请选择它现在的位置。`, 'info', 6000);
        if (!(await actions.relink(target))) return;
      }
      wb.openReader(book.id, chapter ? chapter.id : book.resume?.chapterId ?? null);
    },
  };

  return (
    <Actions.Provider value={actions}>
      {children}
      {asking?.kind === 'new' && (
        <NewBook
          onClose={() => setAsking(null)}
          onCreate={async (title) => {
            let id = 0;
            const ok = await run(async () => {
              id = (await api<{ id: number }>('POST', '/api/shelf/books', { title })).id;
            });
            if (ok) {
              setAsking(null);
              setFresh(id);
              wb.setHomeTab('shelf');
              wb.say(`已新建《${title.trim()}》，可以加入章节了。`);
            }
            return ok;
          }}
        />
      )}
      {asking && asking.kind !== 'new' && (
        <RemoveAsk
          ask={asking}
          onClose={() => setAsking(null)}
          onRemove={async () => {
            const ok =
              asking.kind === 'book'
                ? await run(() => api('DELETE', `/api/shelf/books/${asking.book.id}`), `已从书架移出《${asking.book.title}》。`)
                : await run(() => api('DELETE', `/api/shelf/chapters/${asking.chapter.id}`), `已从书架移出《${asking.chapter.title}》。`);
            if (ok) setAsking(null);
          }}
        />
      )}
    </Actions.Provider>
  );
}

/** 新建作品… in the ledger head. */
export function NewBookButton() {
  const shelf = useShelf();
  return (
    <button type="button" className="ledger-add" onClick={() => shelf.ask({ kind: 'new' })} title="在书架上新建一部作品，再把章节工程加进来">
      <Icon name="plus" size={13} />
      <span>新建作品…</span>
    </button>
  );
}

function NewBook({ onClose, onCreate }: { onClose: () => void; onCreate: (title: string) => Promise<boolean> }) {
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => field.current?.focus(), []);
  const submit = async () => {
    if (!title.trim() || busy) return;
    setBusy(true);
    if (!(await onCreate(title))) setBusy(false);
  };
  return (
    <Sheet
      eyebrow={<Eyebrow no="02" zh="書架" en="NEW TITLE" />}
      title="新建作品"
      detail="作品是书架上的一格：新建后把各章的工程加进来，就能按顺序阅读、记住读到哪里。"
      onClose={onClose}
      labelledBy="nb-title"
      footer={
        <>
          <button type="button" className="btn btn-sm btn-quiet" onClick={onClose}>取消</button>
          <button type="button" className="btn btn-sm btn-primary" disabled={!title.trim() || busy} onClick={() => void submit()}>
            新建作品
          </button>
        </>
      }
    >
      <label className="nb-field">
        <span>作品名称</span>
        <input
          ref={field}
          className="field"
          value={title}
          maxLength={200}
          placeholder="例如：海边的约定"
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
        />
      </label>
    </Sheet>
  );
}

function RemoveAsk({ ask, onClose, onRemove }: { ask: Exclude<Ask, { kind: 'new' }>; onClose: () => void; onRemove: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const title = ask.kind === 'book' ? ask.book.title : ask.chapter.title;
  const keep = useRef<HTMLButtonElement>(null);
  useEffect(() => keep.current?.focus(), []);
  return (
    <Sheet
      title={ask.kind === 'book' ? '移出作品' : '移出本章'}
      detail={
        ask.kind === 'book'
          ? `从书架移出《${title}》及其进度和书签？磁盘中的章节工程将保留。`
          : `从书架移出《${title}》及本章进度和书签？磁盘中的工程将保留。`
      }
      onClose={onClose}
      labelledBy="rm-title"
      footer={
        <>
          <button ref={keep} type="button" className="btn btn-sm btn-quiet" onClick={onClose}>保留</button>
          <button
            type="button"
            className="btn btn-sm btn-danger"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              await onRemove();
              setBusy(false);
            }}
          >
            移出书架
          </button>
        </>
      }
    />
  );
}

export function ShelfList({ skeleton }: { skeleton: React.ReactNode }) {
  const wb = useWorkbench();
  const shelf = useShelf();
  if (wb.shelf === null) return <>{skeleton}</>;
  if (wb.shelfError) return <div className="ledger-empty"><p className="le-title">书架暂时打不开</p><p>{wb.shelfError}</p></div>;
  if (!wb.shelf.length) {
    return (
      <div className="ledger-empty">
        <p className="le-title">书架上还没有作品</p>
        <p>
          选择「导入文件夹…」并选中整部作品的目录（每章一个文件夹），各章会按顺序保存并自动上架；
          也可以先
          <button type="button" className="link inline" onClick={() => shelf.ask({ kind: 'new' })}>新建作品</button>
          ，再加入已有的章节工程。
        </p>
      </div>
    );
  }
  return (
    <ol className="rows">
      {wb.shelf.map((book, i) => (
        <BookRow key={book.id} book={book} index={i} />
      ))}
    </ol>
  );
}

function BookRow({ book, index }: { book: ShelfBook; index: number }) {
  const wb = useWorkbench();
  const shelf = useShelf();
  const [open, setOpenState] = useState(shelf.fresh === book.id || expanded.has(book.id));
  const setOpen = (next: boolean | ((v: boolean) => boolean)) =>
    setOpenState((v) => {
      const value = typeof next === 'function' ? next(v) : next;
      if (value) expanded.add(book.id);
      else expanded.delete(book.id);
      return value;
    });
  const [menu, setMenu] = useState<{ rect: DOMRect; owner: HTMLElement | null; entries: MenuEntry[]; label: string } | null>(null);
  useEffect(() => {
    if (shelf.fresh === book.id) {
      expanded.add(book.id);
      setOpenState(true);
    }
  }, [shelf.fresh, book.id]);
  const resume = book.resume;
  const ratio = book.chapterCount ? book.readCount / book.chapterCount : 0;

  const bookMenu = (element: HTMLElement): void =>
    setMenu({
      rect: element.getBoundingClientRect(),
      owner: element,
      label: `《${book.title}》`,
      entries: [
        { label: '加入章节…', hint: '.comicproj', onSelect: () => void shelf.addChapters(book) },
        {
          label: wb.session ? `加入当前工程「${wb.session.name}」` : '加入当前工程',
          disabled: !wb.session,
          onSelect: () => void shelf.addCurrent(book),
        },
        'sep',
        { label: '移出作品…', danger: true, onSelect: () => shelf.ask({ kind: 'book', book }) },
      ],
    });

  const chapterMenu = (chapter: ShelfChapter, at: number, rect: DOMRect, owner: HTMLElement | null) =>
    setMenu({
      rect,
      owner,
      label: `《${chapter.title}》`,
      entries: [
        { label: '阅读本章', disabled: !chapter.exists, onSelect: () => void shelf.read(book, chapter) },
        { label: '在编辑器中打开', disabled: !chapter.exists, onSelect: () => void wb.openProject(chapter.path) },
        'sep',
        { label: '上移一章', disabled: at === 0, onSelect: () => void shelf.run(() => api('POST', `/api/shelf/chapters/${chapter.id}/move`, { offset: -1 })) },
        {
          label: '下移一章',
          disabled: at === book.chapters.length - 1,
          onSelect: () => void shelf.run(() => api('POST', `/api/shelf/chapters/${chapter.id}/move`, { offset: 1 })),
        },
        {
          label: chapter.isRead ? '标记为未读' : '标记为已读',
          onSelect: () => void shelf.run(() => api('PUT', `/api/shelf/chapters/${chapter.id}/read`, { isRead: !chapter.isRead })),
        },
        { label: '重新定位工程…', onSelect: () => void shelf.relink(chapter) },
        'sep',
        { label: '移出本章…', danger: true, onSelect: () => shelf.ask({ kind: 'chapter', chapter }) },
      ],
    });

  return (
    <li className="row book" data-open={open || undefined}>
      <button type="button" className="row-main" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <span className="row-no num">{two(index + 1)}</span>
        <span className="row-spine" aria-hidden="true">
          <i style={{ height: `${Math.max(8, ratio * 100)}%` }} />
        </span>
        <span className="row-text">
          <span className="row-name serif">{book.title}</span>
          <span className="row-sub">
            <span className="row-status">
              {book.chapterCount ? (
                <>共 {book.chapterCount} 章 · 已读 <span className="num">{book.readCount}</span> 章{resume?.started ? ` · 上次读到《${resume.title}》` : ''}</>
              ) : (
                '还没有章节'
              )}
            </span>
          </span>
        </span>
        <span className="row-chevron" aria-hidden="true">
          <Icon name={open ? 'chevronDown' : 'chevronRight'} size={14} />
        </span>
      </button>
      <div className="row-actions">
        {resume ? (
          <button
            type="button"
            className="btn btn-sm row-resume"
            title={resume.exists ? `${resume.started ? '继续阅读' : '从这一章开始阅读'}：${resume.path}` : '这一章的工程文件已移动或删除，先重新定位'}
            onClick={() => void shelf.read(book, null)}
          >
            <Icon name="bookOpen" size={13} />
            <span className="row-resume-text">{resume.started ? '续读' : '阅读'}：{resume.title}</span>
          </button>
        ) : (
          <button type="button" className="btn btn-sm row-resume" onClick={() => void shelf.addChapters(book)}>
            <Icon name="plus" size={13} />
            加入章节…
          </button>
        )}
        <button
          type="button"
          className="icon-btn row-more"
          aria-label={`管理《${book.title}》`}
          aria-haspopup="menu"
          title="管理作品"
          onClick={(event) => bookMenu(event.currentTarget)}
        >
          <Icon name="more" size={14} />
        </button>
      </div>
      {open && (
        <ol className="chapters">
          {book.chapters.map((ch, c) => (
            <li
              key={ch.id}
              data-missing={!ch.exists || undefined}
              onContextMenu={(event) => {
                event.preventDefault();
                chapterMenu(ch, c, new DOMRect(event.clientX, event.clientY, 0, 0), null);
              }}
            >
              <button
                type="button"
                className="ch-main"
                onClick={() => void shelf.read(book, ch)}
                title={ch.exists ? `阅读：${ch.path}` : `找不到工程：${ch.path}。点一下重新定位。`}
              >
                <span className="num">{two(c + 1)}</span>
                <span className="ch-title">{ch.title}</span>
                {ch.id === resume?.chapterId && resume.started && <span className="ch-here">读到这里</span>}
                {!ch.exists ? (
                  <span className="ch-missing">文件待定位</span>
                ) : ch.isRead ? (
                  <span className="ch-read"><Icon name="check" size={12} />已读</span>
                ) : (
                  <span className="ch-unread">未读</span>
                )}
              </button>
              <button
                type="button"
                className="icon-btn ch-edit"
                aria-label={`在编辑器中打开《${ch.title}》`}
                title="在编辑器中打开"
                disabled={!ch.exists}
                onClick={() => void wb.openProject(ch.path)}
              >
                <Icon name="pen" size={13} />
              </button>
              <button
                type="button"
                className="icon-btn ch-more"
                aria-label={`管理章节《${ch.title}》`}
                aria-haspopup="menu"
                title="管理章节"
                onClick={(event) => chapterMenu(ch, c, event.currentTarget.getBoundingClientRect(), event.currentTarget)}
              >
                <Icon name="more" size={13} />
              </button>
            </li>
          ))}
          {!book.chapters.length && (
            <li className="ch-empty">
              加入已有的章节工程，即可开始阅读。
              <button type="button" className="link inline" onClick={() => void shelf.addChapters(book)}>加入章节…</button>
            </li>
          )}
        </ol>
      )}
      {menu && (
        <Menu
          x={menu.rect.left}
          y={menu.rect.bottom}
          anchor={menu.owner ? menu.rect : undefined}
          owner={menu.owner}
          label={menu.label}
          entries={menu.entries}
          onClose={() => setMenu(null)}
        />
      )}
    </li>
  );
}
