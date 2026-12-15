// 双页漫画对比样张: the practice page as drawn (left) and as lettered by the same offscreen
// render_page_layers that exports use (right). Hidden below 1080px so the ledger never truncates.
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { TonboFrame } from '../components/Tonbo';
import { assetUrl } from '../lib/api';

const FRAME_PAD = 29; // TonboFrame gap + arm + margin on each side
const GUTTER = 22;

export function SampleSpread() {
  const box = useRef<HTMLDivElement>(null);
  const [area, setArea] = useState({ w: 0, h: 0 });
  const [aspect, setAspect] = useState(0); // height / width, from the rendered page
  const [failed, setFailed] = useState(false);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => {
      // clientWidth includes the stage padding; the spread may only use the content box.
      const style = getComputedStyle(el);
      const padX = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
      const padY = parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
      setArea({ w: el.clientWidth - padX, h: el.clientHeight - padY });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const probe = new Image();
    probe.onload = () => setAspect(probe.naturalHeight / Math.max(1, probe.naturalWidth));
    probe.onerror = () => setFailed(true);
    probe.src = assetUrl('/api/showcase/original.png');
  }, []);

  const ratio = aspect || 1.42;
  const byWidth = (area.w - GUTTER - FRAME_PAD * 4) / 2;
  const byHeight = (area.h - FRAME_PAD * 2 - 12) / ratio;
  const pageW = Math.max(120, Math.floor(Math.min(byWidth, byHeight, 340)));
  const pageH = Math.round(pageW * ratio);
  const ready = aspect > 0 && area.w > 0;

  return (
    <aside className="specimen screentone" aria-label="排版样张">
      <header className="spec-head">
        <span className="spec-mark">樣張</span>
        <span className="spec-en">SPECIMEN · No.01</span>
        <span className="spec-rule" />
        <span className="spec-note">本机排版引擎实时渲染</span>
      </header>

      <div ref={box} className="spec-stage">
        {failed ? (
          <p className="spec-failed">样张暂时无法渲染。工作台的其他功能不受影响。</p>
        ) : (
          ready && (
            <div className="spec-spread" style={{ gap: GUTTER }}>
              <figure className="spec-page">
                <TonboFrame width={pageW} height={pageH}>
                  <img src={assetUrl('/api/showcase/original.png')} alt="示例原图：日文对白" draggable={false} />
                </TonboFrame>
                <figcaption>
                  <span className="num">P.01</span> 原稿 <span className="cap-en">ORIGINAL</span>
                </figcaption>
              </figure>
              <figure className="spec-page">
                <TonboFrame width={pageW} height={pageH}>
                  <img src={assetUrl('/api/showcase/lettered.png')} alt="示例译图：中文嵌字" draggable={false} />
                </TonboFrame>
                <figcaption>
                  <span className="num">P.01</span> 譯稿 <span className="cap-en">LETTERED</span>
                </figcaption>
              </figure>
            </div>
          )
        )}
      </div>

      <footer className="spec-foot">
        <span>原图对白</span>
        <span className="spec-arrow" aria-hidden="true">→</span>
        <span>识别 · 翻译 · 按原气泡嵌字</span>
        <span className="spec-dot" aria-hidden="true" />
        <span>导出与预览同一引擎，所见即所得</span>
      </footer>
    </aside>
  );
}
