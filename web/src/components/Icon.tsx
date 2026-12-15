// One icon language: 16×16 grid, 1.5px strokes, round caps, no fills (ui-moments line style).
import type { SVGProps } from 'react';

const paths = {
  image: (
    <>
      <rect x="2.25" y="3" width="11.5" height="10" rx="1" />
      <circle cx="5.9" cy="6.4" r="1.15" />
      <path d="M2.5 11.6 6 8.4l2.6 2.2 1.9-1.7 3 2.6" />
    </>
  ),
  folder: <path d="M2 4.6c0-.6.4-1 1-1h2.9l1.5 1.5H13c.6 0 1 .4 1 1v5.8c0 .6-.4 1-1 1H3c-.6 0-1-.4-1-1z" />,
  folderOpen: (
    <>
      <path d="M2.2 11.9V4.6c0-.6.4-1 1-1h2.7l1.5 1.5h4.2c.6 0 1 .4 1 1v1.1" />
      <path d="M2.2 11.9 3.7 7.6c.1-.3.4-.5.7-.5h9.3l-1.6 4.6c-.1.3-.4.5-.7.5H2.2z" />
    </>
  ),
  clipboard: (
    <>
      <rect x="3.25" y="3" width="9.5" height="11" rx="1" />
      <path d="M6 3V2.2h4V3M5.8 7h4.4M5.8 9.6h4.4M5.8 12h2.6" />
    </>
  ),
  filePlus: (
    <>
      <path d="M9.3 2H4.5c-.6 0-1 .4-1 1v10c0 .6.4 1 1 1h7c.6 0 1-.4 1-1V5.2z" />
      <path d="M9.3 2v3.2h3.2M8 7.6v4.2M5.9 9.7h4.2" />
    </>
  ),
  bookOpen: (
    <>
      <path d="M8 4.4C6.8 3.5 5 3 2.5 3v9.2c2.5 0 4.3.5 5.5 1.4 1.2-.9 3-1.4 5.5-1.4V3C11 3 9.2 3.5 8 4.4z" />
      <path d="M8 4.4v9.2" />
    </>
  ),
  shelf: (
    <>
      <path d="M2.6 2.8h2.6v10.4H2.6zM6.4 2.8H9v10.4H6.4z" />
      <path d="m10.2 3.6 2.4-.6 2 9.9-2.4.6z" />
    </>
  ),
  search: (
    <>
      <circle cx="7" cy="7" r="4.4" />
      <path d="m10.3 10.3 3.4 3.4" />
    </>
  ),
  sun: (
    <>
      <circle cx="8" cy="8" r="2.8" />
      <path d="M8 1.6v1.5M8 12.9v1.5M1.6 8h1.5M12.9 8h1.5M3.5 3.5l1 1M11.5 11.5l1 1M12.5 3.5l-1 1M4.5 11.5l-1 1" />
    </>
  ),
  moon: <path d="M13.2 9.6A5.6 5.6 0 0 1 6.4 2.8a5.6 5.6 0 1 0 6.8 6.8z" />,
  chevronRight: <path d="M6 3.5 10.5 8 6 12.5" />,
  chevronDown: <path d="M3.5 6 8 10.5 12.5 6" />,
  arrowRight: <path d="M2.8 8h10.2M9.2 4.2 13 8l-3.8 3.8" />,
  reveal: (
    <>
      <path d="M9.2 2.5h4.3v4.3M13.5 2.5 8 8" />
      <path d="M11.5 9.6v2.9c0 .6-.4 1-1 1h-7c-.6 0-1-.4-1-1v-7c0-.6.4-1 1-1h2.9" />
    </>
  ),
  help: (
    <>
      <circle cx="8" cy="8" r="6" />
      <path d="M6.3 6.3a1.8 1.8 0 1 1 2.5 1.7c-.5.2-.8.6-.8 1.1v.4M8 11.4v.2" />
    </>
  ),
  pages: (
    <>
      <rect x="4.5" y="2.5" width="9" height="11" rx="1" />
      <path d="M2.5 4.5v8.9c0 .6.4 1 1 1h7" />
    </>
  ),
  check: <path d="m3.2 8.4 3 3 6.6-6.6" />,
  close: <path d="m4 4 8 8M12 4l-8 8" />,
  inspect: (
    <>
      <path d="M2.5 4h2M2.5 8h2M2.5 12h2M6.5 4h7M6.5 8h7M6.5 12h4.5" />
    </>
  ),
  type: <path d="M3 4V2.8h10V4M8 2.8v10.4M6 13.2h4" />,
  alert: (
    <>
      <path d="M8 2.2 14.2 13H1.8z" />
      <path d="M8 6.6v3M8 11.4v.2" />
    </>
  ),
  chevronLeft: <path d="M10 3.5 5.5 8 10 12.5" />,
  chevronUp: <path d="M3.5 10 8 5.5l4.5 4.5" />,
  undo: <path d="M5.4 3.4 2.6 6.2 5.4 9M2.8 6.2h6.6a3.6 3.6 0 0 1 0 7.2H6.6" />,
  redo: <path d="M10.6 3.4 13.4 6.2 10.6 9M13.2 6.2H6.6a3.6 3.6 0 0 0 0 7.2h2.8" />,
  zoomIn: (
    <>
      <circle cx="7" cy="7" r="4.4" />
      <path d="m10.3 10.3 3.4 3.4M5.2 7h3.6M7 5.2v3.6" />
    </>
  ),
  zoomOut: (
    <>
      <circle cx="7" cy="7" r="4.4" />
      <path d="m10.3 10.3 3.4 3.4M5.2 7h3.6" />
    </>
  ),
  fit: <path d="M2.5 5.5v-3h3M10.5 2.5h3v3M13.5 10.5v3h-3M5.5 13.5h-3v-3" />,
  lasso: (
    <>
      <path d="M4.3 10.6C2.9 9.8 2 8.5 2 7c0-2.6 2.7-4.6 6-4.6s6 2 6 4.6-2.7 4.6-6 4.6c-.9 0-1.7-.1-2.5-.4" />
      <path d="M4.6 10.4c-.7.8-.7 1.9.1 2.4.7.5 1.6.2 1.9-.6.3-.7-.1-1.5-.9-1.7" />
    </>
  ),
  scissors: (
    <>
      <circle cx="4.2" cy="4.6" r="1.8" />
      <circle cx="4.2" cy="11.4" r="1.8" />
      <path d="M5.8 5.6 13.5 12M5.8 10.4 13.5 4" />
    </>
  ),
  trash: (
    <>
      <path d="M2.8 4.3h10.4M6.3 4.3V2.8h3.4v1.5M4.2 4.3l.6 8.9c0 .5.4.8.9.8h4.6c.5 0 .9-.3.9-.8l.6-8.9" />
      <path d="M6.8 7v4.2M9.2 7v4.2" />
    </>
  ),
  cursor: <path d="M3.5 2.5 12.6 7l-4 1.2-1.6 4.3z" />,
  plus: <path d="M8 3v10M3 8h10" />,
  eye: (
    <>
      <path d="M1.8 8S4.2 3.8 8 3.8 14.2 8 14.2 8 11.8 12.2 8 12.2 1.8 8 1.8 8z" />
      <circle cx="8" cy="8" r="2" />
    </>
  ),
  more: (
    <>
      <path d="M3.4 8h.1M8 8h.1M12.6 8h.1" strokeWidth="2.2" />
    </>
  ),
  scan: (
    <>
      <path d="M2.5 5.2V2.5h2.7M10.8 2.5h2.7v2.7M13.5 10.8v2.7h-2.7M5.2 13.5H2.5v-2.7" />
      <path d="M2.5 8h11" />
    </>
  ),
  stop: <rect x="4" y="4" width="8" height="8" rx=".8" />,
  drop: <path d="M8 2.2S3.8 6.8 3.8 9.6a4.2 4.2 0 0 0 8.4 0C12.2 6.8 8 2.2 8 2.2z" />,
  copy: (
    <>
      <rect x="5.5" y="5.5" width="8" height="8" rx="1" />
      <path d="M10.5 5.5V3.5c0-.6-.4-1-1-1h-6c-.6 0-1 .4-1 1v6c0 .6.4 1 1 1h2" />
    </>
  ),
  panelLeft: (
    <>
      <rect x="2.25" y="2.75" width="11.5" height="10.5" rx="1" />
      <path d="M6.2 2.75v10.5" />
    </>
  ),
  panelRight: (
    <>
      <rect x="2.25" y="2.75" width="11.5" height="10.5" rx="1" />
      <path d="M9.8 2.75v10.5" />
    </>
  ),
  settings: (
    <>
      <path d="M2.5 4.6h3.3M8.9 4.6h4.6M2.5 11.4h6.4M12.1 11.4h1.4" />
      <circle cx="7.35" cy="4.6" r="1.55" />
      <circle cx="10.5" cy="11.4" r="1.55" />
    </>
  ),
  keyboard: (
    <>
      <rect x="1.75" y="4" width="12.5" height="8" rx="1" />
      <path d="M4.3 6.6h.1M6.9 6.6h.1M9.5 6.6h.1M12 6.6h-.1M4.6 9.4h6.8" />
    </>
  ),
  pen: (
    <>
      <path d="M10.6 2.8 13.2 5.4 5.6 13H3v-2.6z" />
      <path d="M9.2 4.2 11.8 6.8" />
    </>
  ),
  send: <path d="M2.5 8.2 13.5 3 10 13.5 7.6 9.1zM7.6 9.1 13.5 3" />,
  translate: (
    <>
      <path d="M2.5 3.5h6M5.5 2v1.5M3.8 3.5c.4 2.2 1.8 4 4 5M7.2 3.5c-.4 2.4-2 4.4-4.4 5.4" />
      <path d="m8.6 13.8 2.4-6.3 2.5 6.3M9.4 11.8h3.3" />
    </>
  ),
  history: (
    <>
      <path d="M2.8 8a5.2 5.2 0 1 0 1.6-3.8" />
      <path d="M2.6 2.6v2.6h2.6M8 5.2V8l1.9 1.3" />
    </>
  ),
  arrowUp: <path d="M8 13V3M4.2 6.8 8 3l3.8 3.8" />,
  arrowDown: <path d="M8 3v10M4.2 9.2 8 13l3.8-3.8" />,
  layers: (
    <>
      <path d="M8 2.5 14 5.6 8 8.7 2 5.6z" />
      <path d="m2 8.6 6 3.1 6-3.1M2 11.4l6 3.1 6-3.1" />
    </>
  ),
  download: <path d="M8 2.5v8m0 0L4.9 7.4M8 10.5l3.1-3.1M3 13.5h10" />,
  arrowLeft: <path d="M13.2 8H3M6.8 4.2 3 8l3.8 3.8" />,
  bookmark: <path d="M4.25 2.5h7.5v11L8 10.6l-3.75 2.9z" />,
  bookmarkPlus: (
    <>
      <path d="M11.75 7.4v6.1L8 10.6l-3.75 2.9v-11h4.1" />
      <path d="M11.6 1.8v4M9.6 3.8h4" />
    </>
  ),
  person: (
    <>
      <circle cx="8" cy="5.4" r="2.6" />
      <path d="M3.1 13.6c.6-2.6 2.5-4 4.9-4s4.3 1.4 4.9 4" />
    </>
  ),
  pageSingle: <rect x="4.25" y="2.25" width="7.5" height="11.5" rx="0.6" />,
  /** 拟声词: the jagged, uneven burst a sound effect is drawn in. */
  burst: <path d="M8.0 0.8L9.3 5.6L13.0 4.3L10.8 7.4L15.5 9.3L10.4 9.8L11.3 13.5L8.5 11.1L6.3 15.2L6.2 10.5L2.2 11.3L5.1 8.3L1.3 5.2L6.4 5.8Z" strokeLinejoin="miter" strokeMiterlimit={8} />,
  /** 长短译文试排: a long line over a short one. */
  versions: (
    <>
      <path d="M2.5 5h11M2.5 8h7" />
      <path d="M2.5 11.5h4.5" />
      <path d="m11 10 2 2-2 2" />
    </>
  ),
  /** 页面处理: the crop marks of a manuscript sheet. */
  crop: (
    <>
      <path d="M4.5 1.5v9.5c0 .3.2.5.5.5h9.5" />
      <path d="M1.5 4.5h9.5c.3 0 .5.2.5.5v9.5" />
    </>
  ),
  /** 字太小: a small glyph beside a large one. */
  textSize: (
    <>
      <path d="M2 13 5.4 3.5h.4L9.2 13M3.3 9.8h4.4" />
      <path d="M10.2 13l1.9-5h.3L14.3 13M10.9 11.4h2.7" />
    </>
  ),
  pageScroll: (
    <>
      <path d="M4.25 1.5v4.2c0 .3.2.5.5.5h6.5c.3 0 .5-.2.5-.5V1.5" />
      <path d="M4.25 14.5v-5.2c0-.3.2-.5.5-.5h6.5c.3 0 .5.2.5.5v5.2" />
    </>
  ),
} as const;

export type IconName = keyof typeof paths;

export function Icon({ name, size = 16, ...rest }: { name: IconName; size?: number } & SVGProps<SVGSVGElement>) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {paths[name]}
    </svg>
  );
}
