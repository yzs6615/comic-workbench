export type Theme = 'light' | 'dark';
/** 校对方式: 只看异常 (only 原文疑点 wait), 全按建议 (doubts take the suggestion by themselves), 逐句定稿. */
export type ReviewMode = 'anomalies' | 'accept' | 'every';
/** The sections of 设置. */
export type SettingsSection = 'look' | 'flow' | 'translate' | 'files' | 'keys' | 'about';

/** GET /api/translate/settings, as the settings page uses it (the translation sheet reads more). */
export interface TranslateDefaults {
  language: string;
  channel: 'workbuddy' | 'api';
  endpoint: string;
  model: string;
  remember: boolean;
  hasKey: boolean;
  secure: boolean;
  languages: { label: string; value: string }[];
  providers: ModelProvider[];
}

export interface Prefs {
  theme: Theme;
  reviewMode: ReviewMode;
  autoContinue: boolean;
  autoFind: boolean;
  largeText: boolean;
  tint: boolean;
  foldRoles: boolean;
  foldLettering: boolean;
  railOpen: boolean;
  inspectorOpen: boolean;
}

export interface Progress {
  pages: number;
  scanned: number;
  regions: number;
  translated: number;
  final: number;
  doubts: number;
}

export interface Task {
  title: string;
  detail: string;
  button: string;
  action: string;
}

export interface Workflow {
  progress: Progress;
  scan: Record<string, number>;
  failedPages: { page: number; error: string }[];
  task: Task;
  steps: { name: string; done: boolean }[];
  currentStep: number | null;
  blankSources: number;
  exportUpToDate: boolean;
  actions: string[];
}

export interface PageInfo {
  id: number;
  name: string;
  index: number;
  version: number;
  scanned: boolean;
  regions: number;
  translated: number;
  final: number;
  doubts: number;
  scan_status?: string;
  scan_error?: string;
}

export interface Session {
  path: string;
  /** Which opening of the chapter this is (server/session_host.py SessionHost.open_id): edits carry
   *  it, and the server refuses one made for a chapter that is no longer open. */
  openId: string;
  name: string;
  folder: string;
  pages: PageInfo[];
  workflow: Workflow;
  modelsAvailable: boolean;
  scanning?: boolean;
  notice?: string;
  added?: number[];
  scan?: ScanState;
}

export interface Bootstrap {
  version: string;
  shell: 'browser' | 'pywebview';
  prefs: Prefs;
  folders: { projects: string; library: string };
  session: Session | null;
  fonts: number;
  modelsAvailable: boolean;
}

export interface RecentCard {
  path: string;
  name: string;
  folder: string;
  opened: number | null;
  openedLabel: string;
  exists: boolean;
  pages: number | null;
  progress: Progress | null;
  task: string | null;
  stepsDone: boolean[] | null;
  currentStep: number | null;
  needsUpgrade: boolean;
  error: string | null;
}

export interface ShelfChapter {
  id: number;
  title: string;
  path: string;
  exists: boolean;
  isRead: boolean;
}

export interface ShelfBook {
  id: number;
  title: string;
  chapterCount: number;
  readCount: number;
  chapters: ShelfChapter[];
  resume: { chapterId: number; title: string; path: string; exists: boolean; started: boolean } | null;
}

export interface Candidate {
  source: string;
  label: string;
  pages: number;
}

export interface ImportPlan {
  kind: 'project' | 'series' | 'choose' | 'pages' | 'empty';
  title: string;
  detail: string;
  name: string;
  seriesName: string;
  skipped: number;
  project: string | null;
  imageCount: number;
  candidates: Candidate[];
  chapters: { name: string; source: string; pages: number; candidates: Candidate[] }[];
  needsChoice: boolean;
  projectsHome: string;
  intoCurrent?: boolean;
}

export interface Job<T = Session> {
  id: string;
  kind: string;
  title: string;
  status: 'running' | 'done' | 'error';
  message: string;
  done: number;
  total: number;
  result: T | null;
  error: string | null;
}

// -- the editor (Phase 2)

export type Point = [number, number];
export type StatusKey = 'doubt' | 'overflow' | 'check' | 'todo' | 'machine' | 'done';
export const STATUS_ORDER: StatusKey[] = ['doubt', 'overflow', 'check', 'todo', 'machine', 'done'];
export const STATUS_LABELS: Record<StatusKey, string> = {
  doubt: '原文疑点', overflow: '排不下', check: '原文待核对', todo: '待翻译', machine: '机器草稿', done: '已定稿',
};
export const STATUS_HINTS: Record<StatusKey, string> = {
  doubt: '翻译时模型认为原文可能认错了，请对照图片确认。',
  overflow: '译文没能完整排进气泡，可缩短译文或扩大排版区。',
  check: '原文由程序自动识别，尚未核对或翻译。',
  todo: '还没有译文。原文是手填的，或者还没填（按 N 圈出的新对白）。',
  machine: '模型译出的草稿，可校对后确认。',
  done: '人工编辑或已确认的译文。',
};

export interface BubbleData {
  id: number;
  index: number;
  points: Point[];
  erase: Point[] | null;
  layout: Point[] | null;
  /** Lettering drawn on the artwork, left as drawn: its translation goes in `layout`, beside it. */
  beside?: boolean;
  /** The rectangle the caption is lettered in: `layout`, grown to hold the whole translation. */
  caption?: Point[] | null;
  source: string;
  translation: string;
  speaker: string;
  listener: string;
  sourceOrigin: 'ocr' | 'manual';
  state: 'empty' | 'machine' | 'manual' | 'confirmed';
  stateLabel: string;
  language: string;
  languageName: string;
  font: { family: string; label: string; size: number; bold: boolean; source: string };
  emphasis: [number, number][];
  emphasisSource: string;
  writing: 'horizontal' | 'vertical';
  writingManual: boolean;
  gen: { mode: string; model: string; note: string };
  status: StatusKey;
  fit: { pixels: number; lines: number; complete: boolean; columns?: boolean } | null;
  ink: { x: number; y: number; w: number; h: number; key: string } | null;
  /** A doubt about machine-read source: each reading's meaning in plain words, when the model gave it. */
  check: { quote: string; fix: string; reason: string; quoteMeaning?: string; fixMeaning?: string } | null;
  /** The model's note on a pun it reworked in this translation (literal sense, where the joke is). */
  punNote?: string | null;
  /** The short note for readers the model wrote, printed outside the frames by 放到框外. */
  readerNote?: string | null;
  hasAdvice: boolean;
}

export interface PageDetail {
  page: { id: number; name: string; index: number; count: number; version: number; versions: number[]; width: number; height: number };
  bubbles: BubbleData[];
  counts: Record<StatusKey, number[]>;
  effects: { visible: boolean; count: number; layer: { x: number; y: number; w: number; h: number; key: string } | null };
}

export interface Lines {
  lines: [number, number, boolean][];
  doubts: [number, number][];
  review: [number, number][];
  emptySources: [number, number][];
}

export interface UndoState {
  canUndo: boolean;
  canRedo: boolean;
  undoLabel: string;
  redoLabel: string;
}

export interface ScanState {
  running: boolean;
  message: string;
  mode?: 'find' | 'refind';
  total?: number;
  done?: number;
  found?: number;
  failed?: number;
  preserved?: number;
  pageId?: number | null;
  loading?: boolean;
  cancelled?: boolean;
  error?: string;
  queued?: number;
  /** Which run this is: a stop names it (server/runs.py). */
  token?: number;
}

/** server/translate.py: a running or finished translation (open_translation's job). */
export interface TranslateState {
  running: boolean;
  message?: string;
  done?: number;
  total?: number;
  scope?: TranslateScope;
  tier?: TierKey;
  detail?: string;
  error?: string;
  stopped?: boolean;
  continueCheck?: boolean;
  token?: number;
  landed?: boolean;
  /** The batch under way: its size, when it was sent (epoch ms), translations back so far, and
   *  whether the model is still reasoning before it writes any. */
  batchSize?: number;
  batchStarted?: number;
  received?: number;
  thinking?: boolean;
  /** The run in lines: all of them, those saved, when it began (epoch ms); the batch under way by
   *  number of all, the page numbers its lines are on, its first page's id and its line ids. */
  lines?: number;
  linesDone?: number;
  runStarted?: number;
  batchIndex?: number;
  batches?: number;
  batchPages?: number[];
  batchPageId?: number | null;
  batchPageIds?: number[];
  batchIds?: number[];
}

export type TierKey = 'quick' | 'standard' | 'fine' | 'generative';
export type TranslateScope = 'selected' | 'page' | 'chapter' | 'roles';
export type Channel = 'workbuddy' | 'api';

/** A common model service for the 模型 API channel (server/model_catalog.py). */
export interface ModelProvider {
  id: string;
  name: string;
  region: '国内' | '海外' | '本机';
  endpoint: string;
  /** Where its API keys are made, shown as plain text. Empty for a service on this computer. */
  keySite: string;
  note: string;
  /** Suggested chat models, newest first; empty when the service's own list is the only guide. */
  models: { id: string; note: string }[];
  local: boolean;
}

export interface TranslateSettings {
  language: string;
  tier: TierKey;
  channel: Channel;
  endpoint: string;
  model: string;
  imageEndpoint: string;
  imageModel: string;
  remember: boolean;
  known: boolean;
  secure: boolean;
  hasKey: boolean;
  hasImageKey: boolean;
  languages: { label: string; value: string }[];
  tiers: { key: TierKey; name: string; note: string; label: string; description: string }[];
  scopes: { key: TranslateScope; label: string }[];
  providers: ModelProvider[];
}

/** TranslationDialog.refresh/update_delivery: everything the dialog says about a choice. */
export interface TranslatePlan {
  planId: string | null;
  /** What sending it would send (lines, batches, context, pictures), in a few characters: two plans
   *  with the same contents send the same. */
  contents?: string;
  scope: TranslateScope;
  count: string;
  description: string;
  summary: string;
  ok: string;
  okEnabled: boolean;
  destination: string;
  issue: string;
  invalid: 'endpoint' | 'model' | 'key' | 'imageEndpoint' | 'imageModel' | 'imageKey' | null;
  preview: boolean;
  needText: boolean;
  showChannel: boolean;
  showApi: boolean;
  showImage: boolean;
  ready: boolean;
  workbuddy: boolean;
  redoLabel: string;
  batches: number;
  targets: number;
  /** Close-ups of lines outside balloons that an API run sends with the text (at most). */
  pictures: number;
  /** Whether this plan could send any picture at all: 只发文字 is offered only then. */
  canPicture?: boolean;
  textOnly?: boolean;
  hasKey: boolean;
  hasImageKey: boolean;
}

export interface TranslateRun {
  started: string;
  tier: string;
  model: string;
  language: string;
  saved: string;
  requests: number;
  seconds: number | null;
  inputTokens: number | null;
  outputTokens: number | null;
  result: string;
  status: string;
  note: string;
}

export interface EditorState {
  session: Session;
  lines: Lines;
  undo: UndoState;
  scan: ScanState;
  translate?: TranslateState;
  clipboard: boolean;
}

export interface EditResponse extends EditorState {
  page: PageDetail | null;
  pageId: number | null;
  selected: number | null;
  message: string;
  changed: boolean;
  reloadPages?: boolean;
  confirmed?: number;
  text?: string;
}

export interface FontMenu {
  menu: { group: string; items: { label: string; family: string; available: boolean }[] }[];
  system: string[];
}

// -- 整章校对 (Phase 3b, chapter_review.ReviewDialog)

export interface ReviewHint {
  phrase: string;
  wording: string;
  byRole: boolean;
  text: string;
}

export interface ReviewRule {
  phrase: string;
  wording: string;
  byRole: boolean;
}

export interface ReviewLine {
  id: number;
  pageId: number;
  page: number;
  order: number;
  location: string;
  source: string;
  target: string;
  speaker: string;
  listener: string;
  state: string;
  issues: string[];
  rank: number;
  pair: { reveal: number; secret: string; hidden: boolean } | null;
  rule: ReviewRule | null;
  hints: ReviewHint[];
  base: string;
}

export interface ReviewData {
  lines: ReviewLine[];
  note: string;
  pending: number;
}

export interface ReviewDraft {
  ink: { x: number; y: number; w: number; h: number; key: string } | null;
  info: string;
  overflow: boolean;
}

// -- 导出 (Phase 3c)

export interface ExportFormat {
  group: string;
  name: string;
  extension: string;
  description: string;
  target: string;
  perPage: boolean;
  exists: boolean;
  /** The file there now (modified time and size); 替换 sends it back so only that file is replaced. */
  seen: string;
  summary: string;
}

export interface ExportPlan {
  folder: string;
  default: string;
  stem: string;
  pages: number;
  heading: string;
  formats: ExportFormat[];
  directions: { value: string; label: string }[];
  lastOutput: string | null;
}

export interface ExportResult {
  folder: string;
  files: string[];
  message: string;
  extension: string;
  name: string;
}

export type ExportKind = 'page' | 'effects' | 'book';

// -- 作品书架与双语阅读 (Phase 4a, shelf_dialog / reader_dialog / reader_edit)

export type ReadingMode = 'paged' | 'continuous';

export interface ReaderPage {
  id: number;
  name: string;
  width: number;
  height: number;
  stamp: string;
}

export interface ReaderBookmark {
  id: number;
  pageId: number;
  offset: number;
  page: number | null;
  label: string;
}

export interface ReaderData {
  /** This opening of the chapter: sent with everything asked of it (X-Reading-Id, ?r= on images). */
  reading: string;
  book: { id: number; title: string };
  chapters: { id: number; title: string; isRead: boolean; exists: boolean }[];
  chapter: { id: number; title: string; isRead: boolean; path: string; current: boolean } | null;
  pages: ReaderPage[];
  message: string;
  position: { pageId: number; offset: number; mode: ReadingMode } | null;
  bookmarks: ReaderBookmark[];
}

export interface ReaderPageDetail {
  regions: { id: number; points: [number, number][] }[];
  lines: { id: number; number: number; source: string; translation: string }[];
}

export interface ReaderDraft {
  preview: { key: string; x: number; y: number; w: number; h: number };
  info: string;
  overflow: boolean;
  changed: boolean;
}

export interface ReaderEditData extends ReaderDraft {
  pageId: number;
  id: number;
  source: string;
  translation: string;
  speaker: string;
  listener: string;
  base: string;
}

// -- 看图校对说话人与听话人, 角色与字体建议, 章节资料 (Phase 4b, role_dialog / translation_advice_dialog /
//    translation_notes_dialog)

export interface RoleChoice {
  name: string;
  confidence: 'high' | 'low' | 'unknown';
  level: string;
  evidence: string;
}

export interface RoleAnswer {
  speaker: RoleChoice;
  listener: RoleChoice;
  offscreen: boolean;
}

export interface RoleLine {
  id: number;
  order: number;
  source: string;
  translation: string;
  speaker: string;
  listener: string;
  points: Point[];
}

export interface RoleView {
  pageId: number;
  pageNo: number;
  pages: number;
  image: { key: string; width: number; height: number };
  size: [number, number];
  bubbles: RoleLine[];
  names: string[];
  anchors: { name: string; x: number; y: number }[];
  answers: Record<string, RoleAnswer>;
  asking: boolean;
  service: { endpoint: string; model: string; hasKey: boolean };
  folder: string;
  message?: string;
  error?: string;
  dropped?: boolean;
}

export interface RoleConfirmed extends EditResponse {
  count: number;
  affected: number[];
  language: string;
}

export interface AdviceView {
  id: number;
  base: string;
  translation: string;
  rows: { label: string; value: string; warn?: boolean }[];
  families: string[];
  bold: boolean;
  pixels: number;
  weight: string;
  size: string;
  rolesEnabled: boolean;
}

export interface NotesValues {
  synopsis: string;
  chapter_summary: string;
  reference_language: string;
  characters: { name: string; voice: string }[];
  relationships: { speaker: string; listener: string; relationship: string; address: string }[];
  glossary: { source: string; target: string }[];
}

export interface NotesView {
  values: NotesValues;
  language: string;
  languages: { label: string; value: string }[];
  message?: string;
}

// -- Phase 4c: 长短译文试排 · 字太小 · 拟声词图层

export interface InkLayer { x: number; y: number; w: number; h: number; key: string }

/** variant_dialog.VariantDialog's snapshot of one line: both versions and where they stand. */
export interface VariantView {
  pageId: number;
  bubbleId: number;
  order: number;
  full: string;
  short: string;
  active: 'full' | 'short';
  shortManual: boolean;
  shortStale: boolean;
  translation: string;
  state: string;
  generated: boolean;
  source: string;
  parties: string;
  crop: { x: number; y: number; w: number; h: number };
  base: string;
  service: { endpoint: string; model: string; hasKey: boolean };
  message?: string;
}

export interface VariantProof { ink: InkLayer | null; fit: string; overflow: boolean }
export interface VariantDraft { full: VariantProof; short: VariantProof; risks: string[] }

/** variant_fit.SizeCheck, one lettered line of the chapter as the exporter would set it. */
export interface SizeRow {
  pageId: number;
  versionId: number;
  bubbleId: number;
  page: number;
  order: number;
  speaker: string;
  text: string;
  requested: number;
  fit: { pixels: number; lines: number; complete: boolean } | null;
}

/** 按原文定字号: one changed line and what it was before, so it can be put back. */
export interface OriginalSizeChange {
  pageId: number;
  bubbleId: number;
  size: number;
  before: { size: number; base: number | null; adviceBase: number | null };
}

export interface OriginalSizePage {
  pageId: number;
  page: number;
  changed: OriginalSizeChange[];
  kept: number;
  missed: number;
  same: number;
}

/** storage.SoundEffect, in the dialog's words. */
export interface EffectItem {
  id: number;
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
  family: string;
  size: number;
  color: string;
  visible: boolean;
}

export interface EffectsView {
  pageId: number;
  version: number;
  visible: boolean;
  effects: EffectItem[];
  fonts: { family: string; label: string }[];
}

/** 裁边与超分 (preprocess_dialog): four margins in source pixels, as preprocessing.suggest_crop gives them. */
export interface CropMargins { left: number; top: number; right: number; bottom: number }
export interface CropSuggestion extends CropMargins { found: boolean; error: string }
export interface PrepareProgress {
  running: boolean; pageId?: number; scale?: number; done?: number; total?: number; cancelling?: boolean; run?: string;
}

/** ocr_review: one line Windows OCR read on the page; blocked when it lies over an existing region. */
export interface OcrCandidate { id: number; points: [number, number][]; text: string; blocked: boolean; checked: boolean }
export interface PageOcrFound { pageId: number; version: number; candidates: OcrCandidate[]; ltr: number[]; rtl: number[] }

/** The answer to 停止 (a picture of the run as it was then) never brings back a run that has ended
 *  since, nor replaces a newer run's state: what was taken in after it stands. */
/** The answer to 开始 (the run as it was when it began): what has been heard of this run since, or
 *  of a later one (another window's, say, already ended), is newer and stands. */
export function afterStart(prev: TranslateState, reply: TranslateState): TranslateState {
  if (prev.token !== undefined && reply.token !== undefined && reply.token <= prev.token) return prev;
  return reply;
}

export function afterStop(prev: TranslateState, reply: TranslateState): TranslateState {
  return laterRun(prev, reply);
}

/** Two views of numbered runs (a translation, a dialogue scan), the one shown and one just heard
 *  (an answer, a chapter summary, an event): an earlier run never replaces a later one, and a run
 *  seen ended is never shown running again by a view taken before it ended. */
export function laterRun<T extends { running: boolean; token?: number; done?: number; linesDone?: number }>(prev: T, next: T): T {
  if (prev.token !== undefined && next.token !== undefined) {
    if (next.token < prev.token) return prev;
    if (next.token === prev.token && !prev.running && next.running) return prev;
    // The same run still going: its count only grows, so one with less done was taken earlier.
    if (next.token === prev.token && prev.running && next.running
      && ((next.done ?? 0) < (prev.done ?? 0) || (next.linesDone ?? 0) < (prev.linesDone ?? 0))) return prev;
  }
  return next;
}
