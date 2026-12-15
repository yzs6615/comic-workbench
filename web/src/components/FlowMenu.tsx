// The title bar's five steps as the desktop window's FlowBar has them: each step opens its menu
// (app.py import_menu / find_menu / translation_menu / review_menu / export_menu). The editor's
// commands go to the open editor through `cw:editor`, as the command palette's do.
import { Menu, type MenuEntry } from '../editor/Menu';
import { useWorkbench } from '../store';

const command = (name: string) => () => window.dispatchEvent(new CustomEvent('cw:editor', { detail: name }));

export function FlowMenu({ step, anchor, owner, onClose }: {
  step: number;
  anchor: DOMRect;
  owner: HTMLElement | null;
  onClose: () => void;
}) {
  const wb = useWorkbench();
  const scanning = wb.scan.running;
  const translating = wb.translate.running;
  const review = wb.prefs.reviewMode;
  const menus: [string, MenuEntry[]][] = [
    ['导入', [
      { label: '导入图片…', onSelect: () => void wb.importImages() },
      { label: '导入文件夹…', onSelect: () => void wb.importFolder() },
      { label: '粘贴截图或图片', hint: 'Ctrl V', onSelect: () => wb.say('复制截图或图片后，在窗口里按 Ctrl+V，即可加为新页。') },
      'sep',
      { label: '导入后自动找对白', checked: wb.prefs.autoFind, onSelect: () => void wb.savePrefs({ autoFind: !wb.prefs.autoFind }) },
    ]],
    ['找对白', [
      ...(scanning ? [{ label: '停止自动找对白', onSelect: command('stopScan') }, 'sep' as const] : []),
      { label: '自动找对白 · 本页', disabled: scanning, onSelect: command('findPage') },
      { label: '自动找对白 · 整章', disabled: scanning, onSelect: command('findChapter') },
      { label: '重新找对白 · 本页…', disabled: scanning, onSelect: command('refindPage') },
      { label: '重新找对白 · 整章…', disabled: scanning, onSelect: command('refindChapter') },
      { label: '本页已人工核对，标记识别完成', disabled: scanning, onSelect: command('markChecked') },
      'sep',
      { label: 'Windows 文字识别 · 本页（逐条确认）…', onSelect: command('pageOcr') },
    ]],
    ['翻译', [
      ...(translating ? [{ label: '停止翻译', onSelect: command('stopTranslate') }, 'sep' as const] : []),
      { label: '章节资料与人物关系…', onSelect: command('notes') },
      { label: '翻译对白…', hint: 'Ctrl T', disabled: translating, onSelect: command('translate') },
      { label: '定稿并跳到下一句', hint: 'Ctrl Enter', onSelect: command('confirmNext') },
      { label: '重译所选这句', disabled: translating, onSelect: command('retranslate') },
      { label: '定稿并指定语言…', onSelect: command('confirmAs') },
      { label: '所选生成字层改用本地嵌字', onSelect: command('localInk') },
      { label: '查看翻译记录…', onSelect: command('history') },
    ]],
    ['校对', [
      { heading: '校对方式' },
      { label: '只看异常 · 原文疑点才停下', checked: review === 'anomalies', onSelect: command('reviewMode:anomalies') },
      { label: '全按建议 · 疑点自动改正', checked: review === 'accept', onSelect: command('reviewMode:accept') },
      { label: '逐句定稿 · 每句都确认', checked: review === 'every', onSelect: command('reviewMode:every') },
      'sep',
      { label: '下一处要看的对白', hint: '疑点 → 草稿', onSelect: command('nextReview') },
      { label: '整章校对与跨页回改…', onSelect: command('review') },
      'sep',
      { label: '看图校对说话人与听话人…', onSelect: command('roles') },
      { label: '重译本页已改角色的对白…', onSelect: command('rolesRetry') },
      { label: '字太小 · 检查整章…', onSelect: command('sizes') },
      { label: '整章按原文方向排（原文竖排的竖排）', onSelect: command('writingOriginal') },
      { label: '整章改为横排', onSelect: command('writingHorizontal') },
      { label: '下一处原文疑点', onSelect: command('nextDoubt') },
      { label: '所选气泡的长短译文…', onSelect: command('variants') },
      'sep',
      { label: '本页机器草稿全部定稿', onSelect: command('confirmPage') },
    ]],
    ['导出', [
      { label: '选择导出格式…', hint: 'Ctrl Alt E', onSelect: command('export') },
      { label: '导出整章图片 · 存到导出文件夹', hint: 'Ctrl Shift E', onSelect: command('exportPng') },
      { label: '整章漫画包（CBZ）· 存到导出文件夹', onSelect: command('exportBook') },
      { label: '打开导出文件夹', onSelect: command('openOutput') },
      'sep',
      { label: '导出当前页…', hint: 'Ctrl E', onSelect: command('exportPage') },
      { label: '当前页拟声词透明图层（PNG）…', onSelect: command('exportEffects') },
      { label: '整章漫画包（CBZ）· 另存到…', onSelect: command('exportBookAs') },
    ]],
  ];
  const [name, entries] = menus[step] ?? menus[0];
  return <Menu x={0} y={0} anchor={anchor} owner={owner} label={name} entries={entries} onClose={onClose} />;
}
