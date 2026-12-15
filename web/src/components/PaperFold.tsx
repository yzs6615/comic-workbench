// ui-moments · paper-fold (gallery/loaders/originals.mjs L5-50): vermilion by day, champagne gold by night.
export function PaperFold({ size = 28, label = '处理中' }: { size?: number; label?: string }) {
  return (
    <span className="paper-fold" role="img" aria-label={label} style={{ '--size': `${size}px` } as React.CSSProperties}>
      <span className="pf-leaf pf-back" />
      <span className="pf-leaf pf-middle" />
      <span className="pf-leaf pf-front" />
    </span>
  );
}
