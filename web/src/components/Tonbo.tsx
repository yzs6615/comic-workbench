// 工艺 1 — 原稿裁切十字标（トンボ）: 1px double right-angle corner marks and centre crosses
// just outside the trim. By day, two pale non-photo-blue reference frames sit inside the page;
// by night, millimetre rulers run along the top and left instead.
import type { ReactNode } from 'react';

const GAP = 7; // distance between trim and mark
const ARM = 16; // corner arm length

function Corner({ x, y, sx, sy }: { x: number; y: number; sx: 1 | -1; sy: 1 | -1 }) {
  // Two nested right angles: trim mark and bleed mark (3mm apart in print; 4px here).
  const d = [
    `M${x - sx * GAP} ${y}h${-sx * ARM}`,
    `M${x} ${y - sy * GAP}v${-sy * ARM}`,
    `M${x - sx * GAP} ${y + sy * 4}h${-sx * ARM}`,
    `M${x + sx * 4} ${y - sy * GAP}v${-sy * ARM}`,
  ].join('');
  return <path d={d} />;
}

function Cross({ x, y, horizontal }: { x: number; y: number; horizontal: boolean }) {
  const len = 12;
  return horizontal ? (
    <g>
      <path d={`M${x - len} ${y}h${len * 2}M${x} ${y - 5}v10`} />
      <circle cx={x} cy={y} r={3.2} />
    </g>
  ) : (
    <g>
      <path d={`M${x} ${y - len}v${len * 2}M${x - 5} ${y}h10`} />
      <circle cx={x} cy={y} r={3.2} />
    </g>
  );
}

export function TonboFrame({
  width,
  height,
  children,
  rulers = true,
  className = '',
}: {
  width: number;
  height: number;
  children: ReactNode;
  rulers?: boolean;
  className?: string;
}) {
  const pad = GAP + ARM + 6;
  const W = width + pad * 2;
  const H = height + pad * 2;
  const L = pad;
  const T = pad;
  const R = pad + width;
  const B = pad + height;
  const ticks: string[] = [];
  if (rulers) {
    for (let x = 0; x <= width; x += 4) ticks.push(`M${L + x} ${T - 2}v${x % 40 === 0 ? -9 : x % 20 === 0 ? -6 : -3}`);
    for (let y = 0; y <= height; y += 4) ticks.push(`M${L - 2} ${T + y}h${y % 40 === 0 ? -9 : y % 20 === 0 ? -6 : -3}`);
  }
  return (
    <div className={`tonbo ${className}`} style={{ position: 'relative', width: W, height: H }}>
      <div style={{ position: 'absolute', left: L, top: T, width, height }}>{children}</div>
      <svg
        width={W}
        height={H}
        viewBox={`0 0 ${W} ${H}`}
        fill="none"
        aria-hidden="true"
        style={{ position: 'absolute', inset: 0, pointerEvents: 'none', overflow: 'visible' }}
      >
        <g stroke="var(--tonbo)" strokeWidth="1" shapeRendering="crispEdges">
          <Corner x={L} y={T} sx={1} sy={1} />
          <Corner x={R} y={T} sx={-1} sy={1} />
          <Corner x={L} y={B} sx={1} sy={-1} />
          <Corner x={R} y={B} sx={-1} sy={-1} />
        </g>
        <g stroke="var(--tonbo)" strokeWidth="1">
          <Cross x={(L + R) / 2} y={T - GAP - 8} horizontal />
          <Cross x={(L + R) / 2} y={B + GAP + 8} horizontal />
          <Cross x={L - GAP - 8} y={(T + B) / 2} horizontal={false} />
          <Cross x={R + GAP + 8} y={(T + B) / 2} horizontal={false} />
        </g>
        {/* day: non-photo-blue inner reference frames */}
        <g className="tonbo-guides" stroke="var(--guide-line)" strokeWidth="1" shapeRendering="crispEdges">
          <rect x={L + 10.5} y={T + 10.5} width={width - 21} height={height - 21} />
          <rect x={L + 22.5} y={T + 22.5} width={width - 45} height={height - 45} strokeDasharray="2 3" />
        </g>
        {/* night: millimetre rulers on the top and left edges */}
        {rulers && (
          <g className="tonbo-rulers" stroke="var(--guide-line)" strokeWidth="1" shapeRendering="crispEdges">
            <path d={ticks.join('')} />
          </g>
        )}
      </svg>
    </div>
  );
}
