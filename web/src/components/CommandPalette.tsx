// Ctrl+K: every start-page command and the recent projects, filtered as you type. Opens,
// filters and moves with zero animation — it is a keyboard surface.
import { useEffect, useMemo, useRef, useState } from 'react';
import { useWorkbench } from '../store';
import { Icon, type IconName } from './Icon';

interface Command {
  id: string;
  label: string;
  group: string;
  icon: IconName;
  keys?: string;
  words?: string;
  run: () => void;
}

export function CommandPalette() {
  const wb = useWorkbench();
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const close = () => wb.setPaletteOpen(false);

  const commands = useMemo<Command[]>(() => {
    const items: Command[] = [
      { id: 'images', label: '导入图片…', group: '导入', icon: 'image', keys: 'Ctrl I', words: 'import daoru tupian', run: () => void wb.importImages() },
      { id: 'folder', label: '导入文件夹…', group: '导入', icon: 'folder', keys: 'Ctrl Shift I', words: 'import folder wenjianjia', run: () => void wb.importFolder() },
      { id: 'open', label: '打开工程…', group: '工程', icon: 'folderOpen', keys: 'Ctrl O', words: 'open dakai', run: () => void wb.chooseProject() },
      { id: 'new', label: '新建空工程', group: '工程', icon: 'filePlus', keys: 'Ctrl N', words: 'new xinjian', run: () => void wb.newProject() },
      { id: 'practice', label: '试用示例', group: '工程', icon: 'bookOpen', words: 'sample practice shiyong', run: () => void wb.practice() },
      {
        id: 'theme',
        label: wb.prefs.theme === 'light' ? '切换到夜间爱藏风' : '切换到日间原稿风',
        group: '外观',
        icon: wb.prefs.theme === 'light' ? 'moon' : 'sun',
        keys: 'Ctrl Shift T',
        words: 'theme dark light zhuti',
        run: () => wb.toggleTheme(true),
      },
      { id: 'large', label: wb.prefs.largeText ? '恢复默认文字大小' : '大字可读', group: '外观', icon: 'type', keys: 'Ctrl Shift L', words: 'large font dazi', run: wb.toggleLarge },
      {
        id: 'auto',
        label: wb.prefs.autoContinue ? '关闭自动接续（自動）' : '开启自动接续（自動）',
        group: '流程',
        icon: 'check',
        words: 'auto zidong',
        run: () => void wb.savePrefs({ autoContinue: !wb.prefs.autoContinue }),
      },
      { id: 'settings', label: '设置…', group: '设置', icon: 'settings', keys: 'Ctrl ,', words: 'settings preferences shezhi waiguan pianhao', run: () => wb.setSettings('look') },
      { id: 'settingsFlow', label: '设置 · 流程与校对方式', group: '设置', icon: 'settings', words: 'settings workflow liucheng zidong jiaodui', run: () => wb.setSettings('flow') },
      { id: 'settingsTranslate', label: '设置 · 翻译服务与默认语言', group: '设置', icon: 'settings', words: 'settings translate api model key miyao moxing fuwu yuyan', run: () => wb.setSettings('translate') },
      { id: 'settingsKeys', label: '设置 · 快捷键一览', group: '设置', icon: 'keyboard', words: 'settings shortcuts keys kuaijiejian', run: () => wb.setSettings('keys') },
      { id: 'shelf', label: '查看作品书架', group: '首页', icon: 'shelf', words: 'shelf shujia', run: () => { wb.setHomeTab('shelf'); wb.goHome(); } },
    ];
    if (wb.view === 'project') {
      // Editor commands go to the open editor, which owns the selection and the sheets.
      const editor = (command: string) => () => window.dispatchEvent(new CustomEvent('cw:editor', { detail: command }));
      items.push(
        { id: 'translate', label: '翻译对白…', group: '翻译', icon: 'translate', keys: 'Ctrl T', words: 'translate fanyi workbuddy api', run: editor('translate') },
        { id: 'retranslate', label: '重译所选这句', group: '翻译', icon: 'translate', words: 'retranslate chongyi', run: editor('retranslate') },
        { id: 'history', label: '查看翻译记录…', group: '翻译', icon: 'history', words: 'history jilu', run: editor('history') },
        { id: 'review', label: '整章校对与跨页回改…', group: '校对', icon: 'check', words: 'review proof jiaodui jiancha fubi jiyi', run: editor('review') },
        { id: 'notes', label: '章节资料与人物关系…', group: '翻译', icon: 'bookOpen', words: 'notes ziliao renwu guanxi shuyu glossary juqing', run: editor('notes') },
        { id: 'roles', label: '看图校对说话人与听话人…', group: '校对', icon: 'person', words: 'roles juese shuohuaren tinghuaren kantu vision workbuddy', run: editor('roles') },
        { id: 'rolesRetry', label: '重译本页已改角色的对白…', group: '校对', icon: 'translate', words: 'roles retranslate juese chongyi', run: editor('rolesRetry') },
        { id: 'variants', label: '所选气泡的长短译文…', group: '校对', icon: 'versions', words: 'variants changduan jingjian shipai short', run: editor('variants') },
        { id: 'sizes', label: '字太小 · 检查整章…', group: '校对', icon: 'textSize', words: 'size small zitaixiao zihao jiancha', run: editor('sizes') },
        { id: 'writingOriginal', label: '整章按原文方向排（原文竖排的竖排）', group: '校对', icon: 'textSize', words: 'vertical shupai yuanwen fangxiang zhengzhang paiban', run: editor('writingOriginal') },
        { id: 'writingHorizontal', label: '整章改为横排', group: '校对', icon: 'textSize', words: 'horizontal hengpai zhengzhang paiban fangxiang', run: editor('writingHorizontal') },
        { id: 'findChapter', label: '自动找对白 · 整章', group: '找对白', icon: 'scan', words: 'find dialogue zhaoduibai zhengzhang scan chapter', run: editor('findChapter') },
        { id: 'refindChapter', label: '重新找对白 · 整章…', group: '找对白', icon: 'scan', words: 'refind chongxin zhaoduibai zhengzhang', run: editor('refindChapter') },
        { id: 'markChecked', label: '本页已人工核对，标记识别完成', group: '找对白', icon: 'check', words: 'mark checked rengong hedui biaoji shibie wancheng', run: editor('markChecked') },
        { id: 'confirmAs', label: '定稿并指定语言…', group: '翻译', icon: 'check', words: 'confirm language dinggao yuyan zhiding', run: editor('confirmAs') },
        { id: 'localInk', label: '所选生成字层改用本地嵌字', group: '翻译', icon: 'type', words: 'generated local ink shengcheng ziceng bendi qianzi', run: editor('localInk') },
        { id: 'nextDoubt', label: '下一处原文疑点', group: '校对', icon: 'alert', words: 'doubt source yidian yuanwen next', run: editor('nextDoubt') },
        { id: 'reviewAnomalies', label: '校对方式 · 只看异常', group: '校对', icon: 'alert', words: 'review mode anomalies zhikan yichang jiaodui fangshi', run: editor('reviewMode:anomalies') },
        { id: 'reviewAccept', label: '校对方式 · 全按建议', group: '校对', icon: 'alert', words: 'review mode accept quanan jianyi jiaodui fangshi', run: editor('reviewMode:accept') },
        { id: 'reviewEvery', label: '校对方式 · 逐句定稿', group: '校对', icon: 'alert', words: 'review mode every zhuju dinggao jiaodui fangshi', run: editor('reviewMode:every') },
        { id: 'confirmPage', label: '本页机器草稿全部定稿', group: '校对', icon: 'check', words: 'confirm page benye caogao quanbu dinggao', run: editor('confirmPage') },
        { id: 'findPage', label: '自动找对白 · 本页', group: '页面', icon: 'scan', words: 'find dialogue zhaoduibai benye scan', run: editor('findPage') },
        { id: 'refindPage', label: '重新找对白 · 本页…', group: '页面', icon: 'scan', words: 'refind chongxin zhaoduibai benye', run: editor('refindPage') },
        { id: 'pageOcr', label: 'Windows 文字识别 · 本页（逐条确认）…', group: '页面', icon: 'type', words: 'ocr windows wenzi shibie benye recognize', run: editor('pageOcr') },
        { id: 'prepare', label: '裁边与超分…', group: '页面', icon: 'crop', words: 'crop upscale caibian chaofen fsrcnn yuchuli', run: editor('prepare') },
        { id: 'effectAdd', label: '圈选并添加拟声词…', group: '嵌字', icon: 'burst', words: 'sound effect nishengci sfx add quanxuan', run: editor('effectAdd') },
        { id: 'effectsLayer', label: '显示或隐藏拟声词图层', group: '嵌字', icon: 'eye', words: 'sound effect nishengci layer xianshi yincang', run: editor('effectsLayer') },
        { id: 'export', label: '选择导出格式…', group: '导出', icon: 'download', keys: 'Ctrl Alt E', words: 'export daochu png jpeg webp cbz pdf epub psd json txt', run: editor('export') },
        { id: 'exportPng', label: '导出整章图片 · 存到导出文件夹', group: '导出', icon: 'download', keys: 'Ctrl Shift E', words: 'export png daochu tupian', run: editor('exportPng') },
        { id: 'exportBook', label: '整章漫画包（CBZ）· 存到导出文件夹', group: '导出', icon: 'bookOpen', words: 'export cbz manhua bao', run: editor('exportBook') },
        { id: 'openOutput', label: '打开导出文件夹', group: '导出', icon: 'folderOpen', words: 'open export folder dakai daochu', run: editor('openOutput') },
        { id: 'exportPage', label: '导出当前页…', group: '导出', icon: 'image', keys: 'Ctrl E', words: 'export page dangqian ye', run: editor('exportPage') },
        { id: 'exportEffects', label: '当前页拟声词透明图层（PNG）…', group: '导出', icon: 'layers', words: 'export effects nishengci touming', run: editor('exportEffects') },
        { id: 'exportBookAs', label: '整章漫画包（CBZ）· 另存到…', group: '导出', icon: 'bookOpen', words: 'export cbz lingcun', run: editor('exportBookAs') },
      );
      items.push({ id: 'home', label: '回到首页', group: '首页', icon: 'arrowRight', words: 'home shouye', run: wb.goHome });
      items.push({ id: 'close', label: '关闭当前工程', group: '工程', icon: 'close', words: 'close guanbi', run: () => void wb.closeProject() });
    } else if (wb.session) {
      items.push({ id: 'back', label: `返回「${wb.session.name}」`, group: '工程', icon: 'arrowRight', run: () => void wb.returnToProject() });
    }
    for (const card of wb.recent ?? []) {
      if (!card.exists) continue;
      items.push({ id: `recent:${card.path}`, label: card.name, group: '最近', icon: 'pages', keys: card.openedLabel, words: card.folder, run: () => void wb.openProject(card.path) });
    }
    return items;
  }, [wb]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter((c) => `${c.label} ${c.group} ${c.words ?? ''}`.toLowerCase().includes(q));
  }, [commands, query]);

  useEffect(() => input.current?.focus(), []);
  useEffect(() => setActive(0), [query]);
  useEffect(() => {
    list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  const run = (command: Command | undefined) => {
    if (!command) return;
    close();
    command.run();
  };

  const onKey = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActive((i) => (filtered.length ? (i + 1) % filtered.length : 0));
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((i) => (filtered.length ? (i - 1 + filtered.length) % filtered.length : 0));
    } else if (event.key === 'Enter') {
      event.preventDefault();
      run(filtered[active]);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      close();
    }
  };

  return (
    <>
      <div className="palette-scrim" onMouseDown={close} />
      <div className="palette" role="dialog" aria-modal="true" aria-label="命令面板">
        <input
          ref={input}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={onKey}
          placeholder="输入命令或工程名…"
          role="combobox"
          aria-expanded="true"
          aria-controls="palette-list"
          aria-activedescendant={filtered[active] ? `cmd-${active}` : undefined}
        />
        {filtered.length ? (
          <ul ref={list} id="palette-list" role="listbox">
            {filtered.map((command, i) => (
              <li
                key={command.id}
                id={`cmd-${i}`}
                role="option"
                aria-selected={i === active}
                onMouseMove={() => setActive(i)}
                onMouseDown={(event) => {
                  event.preventDefault();
                  run(command);
                }}
              >
                <Icon name={command.icon} size={14} />
                <span className="truncate">{command.label}</span>
                {command.keys && <span className="keys">{command.keys}</span>}
                <span className="grp">{command.group}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="empty">没有匹配的命令。</p>
        )}
      </div>
    </>
  );
}
