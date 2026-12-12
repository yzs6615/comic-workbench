"""Local chapter checks and opt-in phrase suggestions shared via the shelf."""

from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3

from library_store import LibraryStore
from storage import Project
from translation_context import language_key
from variant_fit import scan_page


@dataclass(frozen=True)
class Line:
    id: int
    page_id: int
    page: int
    order: int
    source: str
    target: str
    speaker: str
    listener: str
    language: str
    issues: tuple

    @property
    def location(self):
        return f"第 {self.page} 页 · {self.order} 句"


@dataclass(frozen=True)
class Rule:
    phrase: str
    wording: str
    by_role: bool = False

    def check(self, original, target):
        if not self.phrase.strip() or self.phrase not in original.source:
            raise ValueError("请从原文中选取要记住的词句。")
        if not self.wording.strip() or self.wording not in target:
            raise ValueError("请从本句译文中选取对应译法。")
        if self.by_role and not (original.speaker.strip() and original.listener.strip()):
            raise ValueError("请先回画布填写说话人和听话人。")


@dataclass(frozen=True)
class Suggestion:
    rule: Rule
    origin: str
    speaker: str
    listener: str
    language: str

    def matches(self, line):
        if self.language and line.language and language_key(self.language) != language_key(line.language):
            return False
        if self.rule.by_role and (line.speaker, line.listener) != (self.speaker, self.listener):
            return False
        return self.rule.phrase in line.source and self.rule.wording not in line.target


def scan_lines(project, page_id, number, glossary, *, reference_language=""):
    sizes = {s.bubble_id: s for s in scan_page(project, page_id, number)}
    ref_lang = language_key(reference_language) if reference_language else ""
    for order, b in enumerate(project.bubbles(page_id), 1):
        issues = []
        if not b.source.strip():
            issues.append((0, "原文缺失"))
        if not b.translation.strip():
            issues.append((0, "漏译"))
        if b.translation_state == "machine" and b.translation.strip():
            issues.append((4, "机器稿待定稿"))
        size = sizes.get(b.id)
        if size and size.needs_review(16, 80):
            issues.append((1, "排不下" if not size.fit.complete else f"字小 {size.fit.pixels} px"))
        if b.translation.strip():
            lang_matches = (not ref_lang or not b.translation_language
                            or language_key(b.translation_language) == ref_lang)
            if lang_matches:
                for term in glossary:
                    source, target = term["source"], term["target"]
                    if source and target and source in b.source and target not in b.translation:
                        issues.append((2, f"核对译名「{source} → {target}」"))
        if not b.speaker.strip() or b.speaker.strip() in {"未知", "不明", "?", "？", "待定"}:
            issues.append((3, "说话人待核对"))
        yield Line(b.id, page_id, number, order, b.source, b.translation,
                   b.speaker, b.listener, b.translation_language, tuple(issues))


_UNSET = object()


def _active_bubble_ids(project):
    return {r[0] for r in project._connection.execute(
        "SELECT b.id FROM bubbles b JOIN pages p ON p.id=b.page_id AND b.version_id=p.active_version")}


def _rows(project, table):
    db = project._connection
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return []
    return db.execute(f"SELECT * FROM {table}").fetchall()


def _resolved_pair(project, reveal, secret):
    mapped = project.resolve_active_bubble_id(reveal)
    return (mapped if mapped is not None else reveal), secret


def settings(project):
    active = _active_bubble_ids(project)
    pairs = {}
    for r in _rows(project, "review_pairs"):
        if r["anchor"] in active:
            pairs[r["anchor"]] = _resolved_pair(project, r["reveal"], r["secret"])
    rules = {r["line"]: Rule(r["phrase"], r["wording"], bool(r["by_role"]))
             for r in _rows(project, "review_rules") if r["line"] in active}
    for bid in active:
        project.note_review_revision(bid)
    return pairs, rules


def secret_violations(project, edits: dict[int, str], *, extra_pair=None, removed_anchor=None) -> list[tuple[int, str]]:
    """Check whether any edited bubble exposes its own foreshadowing secret."""
    active = _active_bubble_ids(project)
    effective_pairs = {}
    for r in _rows(project, "review_pairs"):
        if r["anchor"] in active:
            effective_pairs[r["anchor"]] = _resolved_pair(project, r["reveal"], r["secret"])
    if removed_anchor is not None:
        effective_pairs.pop(removed_anchor, None)
    if extra_pair is not None:
        anchor_id, reveal_id, sec = extra_pair
        effective_pairs[anchor_id] = (reveal_id, sec)
    violations = []
    for bubble_id, text in edits.items():
        pair = effective_pairs.get(bubble_id)
        if pair is None:
            continue
        _reveal_id, sec = pair
        if sec and sec in text:
            violations.append((bubble_id, sec))
    return violations


def check_bubble_secret_constraint(project, bubble_id: int, text: str):
    """Unified check for main editor, reader and review dialog edits."""
    violations = secret_violations(project, {bubble_id: text})
    if violations:
        _, sec = violations[0]
        raise ValueError(f"这句是跨页关联的铺垫句，译文中已出现谜底「{sec}」，请改写译文或调整检查词。")


def _check_link_cycle(project, anchor_id: int, reveal_id: int):
    if anchor_id == reveal_id or project.logical_bubble_id(anchor_id) == project.logical_bubble_id(reveal_id):
        raise ValueError("请选择另一句对白。")
    active = _active_bubble_ids(project)
    outgoing = {}
    for r in _rows(project, "review_pairs"):
        if r["anchor"] in active:
            target, _ = _resolved_pair(project, r["reveal"], r["secret"])
            outgoing[r["anchor"]] = target
    visited_ids = {anchor_id}
    visited_logical = {project.logical_bubble_id(anchor_id)}
    cur = reveal_id
    while cur in outgoing:
        nxt = outgoing[cur]
        nxt_logical = project.logical_bubble_id(nxt)
        if nxt in visited_ids or nxt_logical in visited_logical:
            raise ValueError("不能形成循环关联（铺垫与揭晓不能首尾相连）。")
        visited_ids.add(nxt)
        visited_logical.add(nxt_logical)
        cur = nxt


def _suggestions(chapter):
    with closing(Project.open(chapter.path, readonly=True)) as project, project.transaction():
        if not _rows(project, "review_rules"):
            return []
        pages = {p.id: i for i, p in enumerate(project.pages(), 1)}
        rows = project._connection.execute("""
            SELECT r.*, b.page_id, b.speaker, b.listener, b.translation_language
            FROM review_rules r JOIN bubbles b ON r.line=b.id
            JOIN pages p ON b.page_id=p.id AND b.version_id=p.active_version
            WHERE instr(b.source,r.phrase)>0 AND instr(b.translation,r.wording)>0
              AND b.speaker=r.speaker AND b.listener=r.listener AND b.translation_language=r.language
            ORDER BY r.by_role DESC, length(r.phrase) DESC""")
        return [Suggestion(Rule(r["phrase"], r["wording"], bool(r["by_role"])),
                           f"{chapter.title} · 第 {pages[r['page_id']]} 页 · B{r['line']}",
                           r["speaker"], r["listener"], r["translation_language"]) for r in rows]


def prior_suggestions(path, library_path):
    """Never infer a series from filenames, or share across ambiguous shelf entries."""
    unavailable = "加入书架同一作品后，后续章节会提示已记住的译法。"
    if not Path(library_path).exists():
        return [], unavailable
    entries = []
    try:
        with closing(LibraryStore(library_path)) as shelf:
            for book in shelf.books():
                chapters = shelf.chapters(book.id)
                for index, chapter in enumerate(chapters):
                    if chapter.path == path:
                        entries.append((book.title, chapters[:index]))
    except (OSError, sqlite3.Error, ValueError):
        return [], "书架暂时不可用，未读取前章译法。"
    if not entries:
        return [], unavailable
    if len(entries) > 1:
        return [], "本章属于多部作品，为避免混用，已暂停前章建议。"
    title, previous = entries[0]
    suggestions, skipped = [], 0
    for chapter in reversed(previous):
        try:
            suggestions.extend(_suggestions(chapter))
        except (OSError, sqlite3.Error, ValueError, KeyError):
            skipped += 1
    note = f"《{title}》 · 读取前章译法 {len(suggestions)} 条"
    if skipped:
        note += f" · {skipped} 章无法读取"
    return suggestions, note


def scan_review(project, progress, library_path):
    lines = {}
    with project.transaction():
        pages = project.pages()
        metadata = project.translation_metadata()
        glossary = metadata["glossary"]
        ref_lang = metadata.get("reference_language", "")
        for i, page in enumerate(pages, 1):
            progress(f"检查译文、角色和排版  {i} / {len(pages)}")
            lines.update((line.id, line) for line in scan_lines(project, page.id, i, glossary, reference_language=ref_lang))
    suggestions, note = prior_suggestions(project.path, library_path)
    return lines, suggestions, note


def save_review(project, original, target, rule, *, partner=None, other_text="", secret="", preserve_link=False,
                confirm=False, expected_rule=_UNSET, expected_pair=_UNSET):
    """Commit a linked edit and its opt-in settings together, with full concurrency & chain checks."""
    if rule:
        rule.check(original, target)
    if partner and partner.id == original.id:
        raise ValueError("请选择另一句对白。")
    secret = secret.strip()
    db = project._connection
    with project.transaction():
        for bubble in (original, partner):
            if bubble is not None:
                project._check_active_bubble(bubble)
        project.check_review_revision(original.id)
        db.execute("""CREATE TABLE IF NOT EXISTS review_rules (
            line INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            phrase TEXT NOT NULL, wording TEXT NOT NULL, by_role INTEGER NOT NULL,
            speaker TEXT NOT NULL, listener TEXT NOT NULL, language TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS review_pairs (
            anchor INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            reveal INTEGER NOT NULL, secret TEXT NOT NULL)""")
        rule_row = db.execute("SELECT * FROM review_rules WHERE line=?", (original.id,)).fetchone()
        db_rule = Rule(rule_row["phrase"], rule_row["wording"], bool(rule_row["by_role"])) if rule_row else None
        pair_row = db.execute("SELECT reveal, secret FROM review_pairs WHERE anchor=?", (original.id,)).fetchone()
        db_pair_raw = (pair_row["reveal"], pair_row["secret"]) if pair_row else None
        db_pair_resolved = _resolved_pair(project, *db_pair_raw) if db_pair_raw else None
        if expected_rule is not _UNSET and db_rule != expected_rule:
            raise ValueError("该对白的记忆规则已在其他窗口变更，请重新载入后再保存。")
        if expected_pair is not _UNSET and expected_pair not in (db_pair_raw, db_pair_resolved):
            raise ValueError("该对白的跨页关联或谜底已在其他窗口变更，请重新载入后再保存。")

        if partner is not None:
            _check_link_cycle(project, original.id, partner.id)
            desired_pair = (partner.id, secret)
        elif preserve_link:
            desired_pair = db_pair_raw
        else:
            desired_pair = None

        edits = {original.id: target}
        if partner is not None:
            edits[partner.id] = other_text
        extra_pair = (original.id, desired_pair[0], desired_pair[1]) if desired_pair is not None else None
        removed_anchor = original.id if desired_pair is None else None
        violations = secret_violations(project, edits, extra_pair=extra_pair, removed_anchor=removed_anchor)
        if violations:
            bad_id, bad_secret = violations[0]
            if bad_id == original.id:
                raise ValueError(f"铺垫中已出现谜底「{bad_secret}」，请改写铺垫或调整检查词。")
            raise ValueError(f"关联对白本身作为铺垫句，其译文中已出现谜底「{bad_secret}」，请改写后再保存。")

        for bubble, text in ((original, target), (partner, other_text)):
            if bubble is None:
                continue
            if confirm and bubble is original and text.strip() and bubble.translation_state == "machine" and text == bubble.translation:
                project.set_translation(bubble, text, "confirmed", bubble.translation_language)
            elif text != bubble.translation:
                project.update_bubble(replace(bubble, translation=text), expected=bubble)

        meta_changed = False
        if rule != db_rule:
            meta_changed = True
            if rule is None:
                db.execute("DELETE FROM review_rules WHERE line=?", (original.id,))
            else:
                db.execute("""INSERT INTO review_rules(line, phrase, wording, by_role, speaker, listener, language)
                    VALUES (?,?,?,?,?,?,?) ON CONFLICT(line) DO UPDATE SET
                      phrase=excluded.phrase, wording=excluded.wording, by_role=excluded.by_role,
                      speaker=excluded.speaker, listener=excluded.listener, language=excluded.language""",
                    (original.id, rule.phrase, rule.wording, rule.by_role, original.speaker,
                     original.listener, original.translation_language))
        pair_unchanged = desired_pair in (db_pair_raw, db_pair_resolved)
        if not pair_unchanged:
            meta_changed = True
            if desired_pair is None:
                db.execute("DELETE FROM review_pairs WHERE anchor=?", (original.id,))
            else:
                db.execute("""INSERT INTO review_pairs(anchor, reveal, secret) VALUES (?,?,?)
                    ON CONFLICT(anchor) DO UPDATE SET reveal=excluded.reveal, secret=excluded.secret""",
                    (original.id, desired_pair[0], desired_pair[1]))
        if meta_changed:
            project.bump_review_revision(original.id)
