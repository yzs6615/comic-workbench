// — / □ / × in 1px hairlines. Hover is instant; only the close button turns vermilion.
import { shell } from '../lib/shell';
import { useWorkbench } from '../store';

export function WindowControls({ maximized }: { maximized: boolean }) {
  const wb = useWorkbench();
  return (
    <div className="window-controls" data-no-drag>
      <button type="button" className="wc" aria-label="最小化" title="最小化" onClick={() => void shell.minimize()}>
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M0 5.5h10" stroke="currentColor" strokeWidth="1" shapeRendering="crispEdges" />
        </svg>
      </button>
      <button
        type="button"
        className="wc"
        aria-label={maximized ? '还原' : '最大化'}
        title={maximized ? '还原' : '最大化'}
        onClick={() => void shell.toggleMaximize()}
      >
        {maximized ? (
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
            <path d="M2.5 2.5V.5h7v7h-2" stroke="currentColor" strokeWidth="1" shapeRendering="crispEdges" />
            <rect x=".5" y="2.5" width="7" height="7" stroke="currentColor" strokeWidth="1" shapeRendering="crispEdges" />
          </svg>
        ) : (
          <svg width="10" height="10" viewBox="0 0 10 10" fill="none" aria-hidden="true">
            <rect x=".5" y=".5" width="9" height="9" stroke="currentColor" strokeWidth="1" shapeRendering="crispEdges" />
          </svg>
        )}
      </button>
      <button type="button" className="wc close" aria-label="关闭" title="关闭" onClick={() => void wb.closeWindow()}>
        <svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
          <path d="M.5.5l9 9M9.5.5l-9 9" stroke="currentColor" strokeWidth="1" />
        </svg>
      </button>
    </div>
  );
}

const EDGES = ['top', 'bottom', 'left', 'right', 'topleft', 'topright', 'bottomleft', 'bottomright'] as const;

/** Invisible grips on the frameless edges hand resizing to the system's own size loop. */
export function ResizeGrips() {
  return (
    <>
      {EDGES.map((edge) => (
        <div
          key={edge}
          className={`grip grip-${edge}`}
          aria-hidden="true"
          onMouseDown={(event) => {
            if (event.button !== 0) return;
            event.preventDefault();
            void shell.startResize(edge);
          }}
        />
      ))}
    </>
  );
}
