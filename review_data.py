"""Local chapter checks and opt-in phrase suggestions shared via the shelf."""

from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
import sqlite3

from library_store import LibraryStore
from storage import Project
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
        if self.language and line.language and self.language != line.language:
            return False
        if self.rule.by_role and (line.speaker, line.listener) != (self.speaker, self.listener):
            return False
        return self.rule.phrase in line.source and self.rule.wording not in line.target


def scan_lines(project, page_id, number, glossary):
    sizes = {s.bubble_id: s for s in scan_page(project, page_id, number)}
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
            for term in glossary:
                source, target = term["source"], term["target"]
                if source and target and source in b.source and target not in b.translation:
                    issues.append((2, f"核对译名「{source} → {target}」"))
        if not b.speaker.strip() or b.speaker.strip() in {"未知", "不明", "?", "？", "待定"}:
            issues.append((3, "说话人待核对"))
        yield Line(b.id, page_id, number, order, b.source, b.translation,
                   b.speaker, b.listener, b.translation_language, tuple(issues))


def _rows(project, table):
    db = project._connection
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return []
    return db.execute(f"SELECT * FROM {table}").fetchall()


def settings(project):
    pairs = {r["anchor"]: (r["reveal"], r["secret"]) for r in _rows(project, "review_pairs")}
    rules = {r["line"]: Rule(r["phrase"], r["wording"], bool(r["by_role"]))
             for r in _rows(project, "review_rules")}
    return pairs, rules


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
        glossary = project.translation_metadata()["glossary"]
        for i, page in enumerate(pages, 1):
            progress(f"检查译文、角色和排版  {i} / {len(pages)}")
            lines.update((line.id, line) for line in scan_lines(project, page.id, i, glossary))
    suggestions, note = prior_suggestions(project.path, library_path)
    return lines, suggestions, note


def save_review(project, original, target, rule, *, partner=None, other_text="", secret="", preserve_link=False, confirm=False):
    """Commit a linked edit and its opt-in settings together, including stale-write checks."""
    if rule:
        rule.check(original, target)
    if partner and partner.id == original.id:
        raise ValueError("请选择另一句对白。")
    secret = secret.strip()
    if partner and secret and secret in target:
        raise ValueError("铺垫中已出现谜底，请改写铺垫或调整检查词。")
    db = project._connection
    with project.transaction():
        for bubble, text in ((original, target), (partner, other_text)):
            if bubble is None:
                continue
            project._check_active_bubble(bubble)
            if confirm and bubble is original and text.strip() and bubble.translation_state == "machine" and text == bubble.translation:
                project.set_translation(bubble, text, "confirmed", bubble.translation_language)
            elif text != bubble.translation:
                project.update_bubble(replace(bubble, translation=text), expected=bubble)
        db.execute("""CREATE TABLE IF NOT EXISTS review_rules (
            line INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            phrase TEXT NOT NULL, wording TEXT NOT NULL, by_role INTEGER NOT NULL,
            speaker TEXT NOT NULL, listener TEXT NOT NULL, language TEXT NOT NULL)""")
        # Only the anchor owns the link. A deleted reveal disappears from the active index
        # until its original AUTOINCREMENT ID is restored by undo.
        db.execute("""CREATE TABLE IF NOT EXISTS review_pairs (
            anchor INTEGER PRIMARY KEY REFERENCES bubbles(id) ON DELETE CASCADE,
            reveal INTEGER NOT NULL, secret TEXT NOT NULL)""")
        db.execute("DELETE FROM review_rules WHERE line=?", (original.id,))
        if not preserve_link or partner:
            db.execute("DELETE FROM review_pairs WHERE anchor=?", (original.id,))
        if rule:
            db.execute("INSERT INTO review_rules VALUES (?,?,?,?,?,?,?)",
                       (original.id, rule.phrase, rule.wording, rule.by_role, original.speaker,
                        original.listener, original.translation_language))
        if partner:
            db.execute("INSERT INTO review_pairs VALUES (?,?,?)", (original.id, partner.id, secret))
