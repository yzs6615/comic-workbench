import { Icon } from './Icon';

/** Full-window drop target: a dashed vermilion trim line on the paper, no blur. */
export function DropOverlay() {
  return (
    <div className="drop-overlay" aria-hidden="true">
      <div className="drop-frame" />
      <div className="text-center">
        <Icon name="image" size={28} style={{ color: 'var(--accent-primary)', margin: '0 auto' }} />
        <h2>松开即可导入</h2>
        <p>漫画图片、原图文件夹、多章作品目录或 .comicproj 工程</p>
      </div>
    </div>
  );
}
