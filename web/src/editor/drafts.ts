// The words typed into the right panel, kept here for this opening of the chapter, line by line.
//
// The fields of a line come and go (another line chosen on the canvas or with the keys, another
// page, the panel folded away); what was typed into them stays here until the service holds it. A
// line whose save was refused keeps its typed words, and shows them again when it is chosen again.
//
// Every save names the words it replaces: what this page last knew the service to hold for each
// typed field. A line changed meanwhile elsewhere (another window, another tool) is refused with
// both versions, and nothing is sent over it until the user chooses. A refused save is sent again
// only when the user acts (types on, Ctrl+Enter, 重试保存, 保留我的) — never by itself.
import { ApiError } from '../lib/api';
import type { BubbleData, EditResponse } from '../lib/types';

export type Field = 'source' | 'translation' | 'speaker' | 'listener';
export type Words = Record<Field, string>;
export const FIELDS: Field[] = ['source', 'translation', 'speaker', 'listener'];
export const NO_WORDS: Words = { source: '', translation: '', speaker: '', listener: '' };
/** Saved a moment after the last key; names are saved on leaving their field. */
const SAVE_DELAY = 320;

/** Why the last save of a line was refused: ``theirs`` when the line changed elsewhere. */
export type Refusal = { theirs: Partial<Words> | null; message: string };

type Line = {
  page: number;
  id: number;
  typed: Partial<Words>;     // typed here and not yet held by the service
  due: boolean;              // typed since the last send: to be sent
  known: Words;              // what the service holds, as far as this page knows (what a save replaces)
  seen: Words;               // the line as the page data last showed it (to notice a real change)
  refusal: Refusal | null;
  sending: boolean;          // a save of this line has gone out and is not answered yet
  gone?: boolean;            // the line is gone (404): its words went to 没能写入的文字, once
  timer?: ReturnType<typeof setTimeout>;
};

type EditOptions = { select?: boolean; pageId?: number; onError?: (error: unknown) => boolean };
export type DraftIo = {
  edit: (op: string, body: Record<string, unknown>, options: EditOptions) => Promise<EditResponse | null>;
  beacon: (page: number, body: Record<string, unknown>) => void;
  /** The line is gone: its unsaved words are shown once more, so they can still be copied. */
  /** A line's typed words that have nowhere to go (the line is gone): kept for the user to copy. */
  lost: (words: string, page: number, id: number) => void;
};

const wordsOf = (b: BubbleData): Words => ({ source: b.source, translation: b.translation, speaker: b.speaker, listener: b.listener });
const keyOf = (page: number, id: number) => `${page}:${id}`;
const hasTyped = (line: Line) => Object.keys(line.typed).length > 0;

export class Drafts {
  private lines = new Map<string, Line>();
  private chain: Promise<unknown> = Promise.resolve();
  private listeners = new Set<() => void>();
  private stamp = 0;

  constructor(private io: { current: DraftIo }) {}

  // -- for React (useSyncExternalStore)

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };

  version = () => this.stamp;

  private changed() {
    this.stamp += 1;
    this.listeners.forEach((listener) => listener());
  }

  // -- reading

  /** The words to show for a line, taking in the page data first: a field not typed here follows
   *  the service; a typed one keeps what it replaces. Idempotent, so it may run while rendering. */
  view(page: number, bubble: BubbleData): { words: Words; refusal: Refusal | null; unsaved: boolean } {
    const line = this.take(page, bubble);
    const words = { ...line.known, ...line.typed };
    return { words, refusal: line.refusal, unsaved: hasTyped(line) };
  }

  private take(page: number, bubble: BubbleData): Line {
    const now = wordsOf(bubble);
    const key = keyOf(page, bubble.id);
    let line = this.lines.get(key);
    if (!line) {
      line = { page, id: bubble.id, typed: {}, due: false, known: { ...now }, seen: { ...now }, refusal: null, sending: false };
      this.lines.set(key, line);
      return line;
    }
    for (const field of FIELDS) {
      if (line.seen[field] === now[field]) continue;   // the same data again: nothing new to learn
      line.seen[field] = now[field];
      if (!(field in line.typed)) line.known[field] = now[field];
    }
    return line;
  }

  /** Lines with words typed and not held by the service, in the order they were first shown;
   *  ``sending`` while a save of the line has gone out and is not answered yet. */
  unsaved(): { page: number; id: number; refusal: Refusal | null; sending: boolean }[] {
    return [...this.lines.values()].filter(hasTyped).map(({ page, id, refusal, sending }) => ({ page, id, refusal, sending }));
  }

  /** The wording the service holds for a line, as far as this page knows (null: never shown here). */
  saved(page: number, id: number): Words | null {
    const line = this.lines.get(keyOf(page, id));
    return line ? { ...line.known } : null;
  }

  isUnsaved(page: number, id: number) {
    const line = this.lines.get(keyOf(page, id));
    return Boolean(line && hasTyped(line));
  }

  // -- typing

  type(page: number, bubble: BubbleData, field: Field, value: string) {
    const line = this.take(page, bubble);
    line.typed[field] = value;
    line.due = true;
    // Typed on after a refusal by a rule: the new words are sent as usual. A line changed
    // elsewhere still waits for the user's choice (send() holds it).
    if (line.refusal && !line.refusal.theirs) line.refusal = null;
    clearTimeout(line.timer);
    if (field === 'source' || field === 'translation') line.timer = setTimeout(() => void this.flushLine(page, bubble.id), SAVE_DELAY);
    this.changed();
  }

  // -- saving

  private send(line: Line): Promise<boolean> {
    const run = this.chain.then(async () => {
      if (line.gone) return false;                     // its line is gone: its words were kept once
      if (line.refusal?.theirs) return false;          // the user chooses first
      const fields = { ...line.typed };
      line.due = false;
      const names = Object.keys(fields) as Field[];
      if (!names.length) return true;
      const expect = Object.fromEntries(names.map((f) => [f, line.known[f]]));
      let refusal: Refusal = { theirs: null, message: '' };
      let gone = false;
      line.sending = true;
      this.changed();
      const response = await this.io.current.edit('update', { id: line.id, fields, expect }, {
        select: false,
        pageId: line.page,
        onError: (error) => {
          refusal = { theirs: null, message: error instanceof Error ? error.message : String(error) };
          if (error instanceof ApiError && error.conflict) {
            refusal.theirs = error.conflict as Partial<Words>;
            return true;                               // shown beside the field, not as a notice
          }
          gone = error instanceof ApiError && error.status === 404;
          return false;
        },
      }).finally(() => { line.sending = false; });
      if (response) {
        Object.assign(line.known, fields);
        for (const f of names) if (line.typed[f] === fields[f]) delete line.typed[f];
        line.refusal = null;
        this.changed();
        return true;
      }
      if (gone) {
        // The line itself is gone (deleted, split or merged here or elsewhere): there is nothing to
        // save it into. Its words are said once more, to be copied into the line that took its place.
        clearTimeout(line.timer);
        line.gone = true;
        this.lines.delete(keyOf(line.page, line.id));
        const words = Object.values(line.typed).filter((w) => w && w.trim()).join(' / ');
        if (words) this.io.current.lost(words, line.page, line.id);
      } else {
        line.refusal = refusal;
      }
      this.changed();
      return false;
    });
    this.chain = run.catch(() => undefined);
    return run;
  }

  private settled(lines: Line[]) {
    return this.chain.then(() => lines.every((line) => !hasTyped(line)));
  }

  /** Save what is typed in this line now; true once the service holds all of it. */
  flushLine(page: number, id: number): Promise<boolean> {
    const line = this.lines.get(keyOf(page, id));
    if (!line) return this.chain.then(() => true);
    clearTimeout(line.timer);
    if (line.due) void this.send(line);
    return this.settled([line]);
  }

  /** Asked for (Ctrl+Enter, 重试保存): a refused change of this line is sent once more. */
  retryLine(page: number, id: number): Promise<boolean> {
    const line = this.lines.get(keyOf(page, id));
    if (line && hasTyped(line) && !line.refusal?.theirs) {
      line.refusal = null;
      line.due = true;
    }
    return this.flushLine(page, id);
  }

  /** Save everything typed anywhere, and wait for it; false while any line keeps unsaved words. */
  flushAll(): Promise<boolean> {
    const all = [...this.lines.values()];
    for (const line of all) {
      clearTimeout(line.timer);
      if (line.due) void this.send(line);
    }
    return this.settled(all);
  }

  /** 重试保存 on leaving: every refused change is sent once more (a line changed elsewhere waits). */
  retryAll(): Promise<boolean> {
    for (const line of this.lines.values()) {
      if (hasTyped(line) && !line.refusal?.theirs) {
        line.refusal = null;
        line.due = true;
      }
    }
    return this.flushAll();
  }

  /** 保留我的: the line changed elsewhere; save the typed words over it, knowingly. */
  keepMine(page: number, id: number): Promise<boolean> {
    const line = this.lines.get(keyOf(page, id));
    if (!line?.refusal?.theirs) return Promise.resolve(false);
    // The refusal was the service's word, newer than the page last read: later reads are told
    // apart from it (a change back to what the page showed before is a change, too).
    Object.assign(line.known, line.refusal.theirs);
    Object.assign(line.seen, line.refusal.theirs);
    line.refusal = null;
    line.due = true;
    this.changed();
    return this.flushLine(page, id);
  }

  /** 改用这一版: the fields changed elsewhere take their words; nothing typed in them is kept. */
  takeTheirs(page: number, id: number): Promise<boolean> {
    const line = this.lines.get(keyOf(page, id));
    if (!line?.refusal?.theirs) return Promise.resolve(true);
    const theirs = line.refusal.theirs;
    Object.assign(line.known, theirs);
    Object.assign(line.seen, theirs);                  // as in keepMine: the page read next is compared with it
    for (const f of Object.keys(theirs) as Field[]) delete line.typed[f];
    line.refusal = null;
    line.due = hasTyped(line);
    this.changed();
    return this.flushLine(page, id);
  }

  /** The user chose to leave without what is unsaved. */
  discardAll() {
    for (const line of this.lines.values()) {
      clearTimeout(line.timer);
      line.typed = {};
      line.due = false;
      line.refusal = null;
    }
    this.changed();
  }

  /** The page is going away: words still waiting for their typing delay leave in requests that
   *  outlive it. Called only on the way out (pagehide), never while the user may still stay. A
   *  refused change, or one typed while an earlier save of its line is unanswered (its request
   *  names words the service may no longer hold), is asked about before the page goes. */
  beacon() {
    for (const line of this.lines.values()) {
      if (!line.due || !hasTyped(line) || line.refusal?.theirs) continue;
      clearTimeout(line.timer);
      line.due = false;
      const fields = { ...line.typed };
      const expect = Object.fromEntries(Object.keys(fields).map((f) => [f, line.known[f as Field]]));
      this.io.current.beacon(line.page, { op: 'update', id: line.id, fields, expect });
    }
  }
}
