"""整章校对 for the web UI: chapter_review.ReviewDialog's checks, linked rewrites and phrase memory.

The scan, the foreshadowing checks and every save are review_data's. This module keeps what the
dialog kept between clicks (the scanned lines, the earlier chapters' wording suggestions, the
pairs and rules) and answers in the dialog's own words. A line is saved against the exact
snapshot the page was shown: ``base`` is that snapshot's fingerprint, so a line changed
elsewhere is refused like the desktop dialog refuses it.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from review_data import Rule, save_review, scan_lines, scan_review, settings
from .prefs import Preferences
from variant_fit import preview_bubble

EMPTY = "本章还没有对白。请先识别文字或手动画框。"
GONE = "对白已删除或已切换页面版本。请先复制需要的草稿，再重新打开整章校对。"
STALE = "整章校对已过期，请重新打开。"
CHANGED = "对白或排字已经变化，请刷新后重试。"


def fingerprint(bubble) -> str:
    """The snapshot a save is checked against (Project._check_active_bubble compares it whole)."""
    return hashlib.sha1(repr(bubble).encode("utf-8")).hexdigest()[:16]


def _same_text(line, bubble) -> bool:
    """Whether a scanned line still shows what the bubble holds."""
    return (line.source, line.target, line.speaker, line.listener) == (
        bubble.source, bubble.translation, bubble.speaker, bubble.listener)


def _rule(raw) -> Rule | None:
    if not raw:
        return None
    return Rule(str(raw.get("phrase", "")), str(raw.get("wording", "")), bool(raw.get("byRole")))


def _pair(raw) -> tuple | None:
    if not raw:
        return None
    return int(raw["reveal"]), str(raw.get("secret", ""))


class Review:
    def __init__(self, host, editor, folders):
        self.host = host
        self.editor = editor
        self.folders = folders
        self._path: Path | None = None
        self.lines: dict = {}
        self.suggestions: list = []
        self.note = ""
        self.pairs: dict = {}
        self.rules: dict = {}
        self.hints: dict = {}
        self.issues: dict = {}

    @property
    def project(self):
        return self.editor.project

    def _check(self):
        if self._path is None or self.host.session is None or self.project.path != self._path:
            raise LookupError(STALE)

    # -- opening

    def ready(self):
        if not self.project.pages():
            raise ValueError("请先导入漫画，再开始整章校对。")

    def scan(self, job) -> dict:
        """open_review: scan_review with its progress, then the dialog's first state."""
        project = self.project
        total = len(project.pages())
        job.report("正在检查整章…", done=0, total=total)
        seen = [0]

        def progress(message: str):
            job.report(message.strip(), done=seen[0])
            seen[0] += 1

        lines, suggestions, note = scan_review(project, progress, self.folders.library)
        job.report(done=total)
        if not lines:
            self._path = None
            return {"empty": True, "message": EMPTY}
        self._path = project.path
        self.lines, self.suggestions, self.note = lines, suggestions, note
        self.pairs, self.rules = settings(project)
        self.collect()
        return self.payload()

    def close(self):
        self._path = None
        self.lines, self.suggestions, self.hints, self.issues = {}, [], {}, {}

    # -- ReviewDialog.collect / filter_list

    def collect(self):
        self.hints = {line.id: [s for s in self.suggestions if s.matches(line)] for line in self.lines.values()}
        self.issues = {}
        # 只看异常 / 全按建议: an untouched machine draft needs no 定稿, so it is not something to check.
        every = Preferences().snapshot()["reviewMode"] == "every"
        for line in self.lines.values():
            issues = [i for i in line.issues if every or i[1] != "机器稿待定稿"]
            if line.id in self.pairs:
                reveal, secret = self.pairs[line.id]
                if reveal in self.lines and secret and secret in line.target:
                    issues.append((1, f"铺垫出现谜底「{secret}」"))
            if self.hints[line.id]:
                issues.append((4, "有前章建议"))
            self.issues[line.id] = [text for _, text in sorted(issues)]

    def _bubbles(self) -> dict:
        project = self.project
        bubbles = {}
        for page_id in {line.page_id for line in self.lines.values()}:
            for bubble in project.bubbles(page_id):
                bubbles[bubble.id] = bubble
        return bubbles

    def payload(self) -> dict:
        """Every line as the page shows it. A line's ``base`` (what a save is checked against) and its
        text always come from the same read: a line changed elsewhere since the scan is read again
        first, so the page shows the newer text, and a draft typed over the older one is refused as a
        conflict instead of silently replacing it."""
        bubbles = self._bubbles()
        stale = {line.id for line in self.lines.values()
                 if line.id in bubbles and not _same_text(line, bubbles[line.id])}
        if stale:
            self._rescan(*stale)
            self.collect()
            bubbles = self._bubbles()
        rows = []
        for line in self.lines.values():
            bubble = bubbles.get(line.id)
            issues = self.issues[line.id]
            pair = self.pairs.get(line.id)
            rule = self.rules.get(line.id)
            rows.append({
                "id": line.id,
                "pageId": line.page_id,
                "page": line.page,
                "order": line.order,
                "location": line.location,
                "source": line.source,
                "target": line.target,
                "speaker": line.speaker,
                "listener": line.listener,
                "state": bubble.translation_state if bubble else "",
                "issues": issues,
                "rank": min((p for p, text in line.issues if text in issues), default=4 if issues else 5),
                "pair": None if pair is None else {"reveal": pair[0], "secret": pair[1],
                                                   "hidden": pair[0] not in self.lines},
                "rule": None if rule is None else {"phrase": rule.phrase, "wording": rule.wording,
                                                   "byRole": rule.by_role},
                "hints": [{
                    "phrase": h.rule.phrase, "wording": h.rule.wording, "byRole": h.rule.by_role,
                    "text": (f"{h.rule.phrase} → {h.rule.wording}   ·   "
                             f"{f'{h.speaker} → {h.listener}' if h.rule.by_role else '全作品'}   ·   {h.origin}"),
                } for h in self.hints[line.id]],
                # Changed again between the two reads: no base, so a save asks to reload first.
                "base": fingerprint(bubble) if bubble and _same_text(line, bubble) else "",
            })
        return {"lines": rows, "note": self.note,
                "pending": sum(bool(items) for items in self.issues.values())}

    # -- one line's panes

    def draft(self, page_id: int, bubble_id: int, text: str) -> dict:
        """Pane.render: the lettering this draft would export, and the fit line under it."""
        editor = self.editor
        bubble = editor._bubble(page_id, bubble_id)
        changed = text != bubble.translation
        shown = preview_bubble(bubble, text) if changed else bubble
        image = editor.image(page_id)
        key, entry = editor._ink_for(shown, image, self.project.active_version(page_id))
        fit = entry[5] if entry else None
        info = "待翻译" if not text.strip() else "生成字层"
        if fit:
            info = f"{fit.pixels} px · {fit.lines} 行" if fit.complete else "排不下，请精简译文"
        if changed and bubble.gen_mode == "generated":
            info += " · 保存会改用本地嵌字"
        return {"ink": None if entry is None else {"x": entry[0], "y": entry[1], "w": entry[2], "h": entry[3],
                                                   "key": key},
                "info": info, "overflow": bool(fit and not fit.complete)}

    def draft_png(self, bubble_id: int, key: str) -> bytes:
        entry = self.editor._ink.get((str(self.project.path), bubble_id, key))
        if entry is None:
            raise LookupError("预览已更新，请稍候。")
        return entry[4]

    # -- saving and reloading

    def _active(self, bubble_id: int):
        line = self.lines.get(bubble_id)
        if line is None:
            raise LookupError(GONE)
        bubble = next((b for b in self.project.bubbles(line.page_id) if b.id == bubble_id), None)
        if bubble is None:
            raise ValueError(GONE)
        return bubble

    def _rescan(self, *ids):
        project = self.project
        metadata = project.translation_metadata()
        glossary = metadata["glossary"]
        reference = metadata.get("reference_language", "")
        pages = {self.lines[k].page_id: self.lines[k].page for k in ids if k and k in self.lines}
        for page_id, number in pages.items():
            for line in scan_lines(project, page_id, number, glossary, reference_language=reference):
                self.lines[line.id] = line

    def save(self, body: dict) -> dict:
        """ReviewDialog.save: one linked edit and its remembered wording, saved together."""
        self._check()
        project = self.project
        ident = int(body["id"])
        partner_id = body.get("partner")
        with project.transaction():
            original = self._active(ident)
            if fingerprint(original) != body.get("base"):
                raise ValueError(CHANGED)
            partner = None
            if partner_id:
                partner = self._active(int(partner_id))
                if fingerprint(partner) != body.get("partnerBase"):
                    raise ValueError(CHANGED)
            scope = int(body.get("scope") or 0)
            if scope not in (0, 1, 2):
                raise ValueError("未知的记忆范围。")
            rule = Rule(str(body.get("phrase", "")).strip(), str(body.get("wording", "")).strip(),
                        scope == 1) if scope else None
            save_review(project, original, str(body.get("text", "")), rule,
                        partner=partner, other_text=str(body.get("otherText", "")),
                        secret=str(body.get("secret", "")), preserve_link=bool(body.get("preserveLink")),
                        confirm=True, expected_rule=_rule(body.get("expectedRule")),
                        expected_pair=_pair(body.get("expectedPair")))
        self.pairs, self.rules = settings(project)
        self._rescan(ident, partner_id and int(partner_id))
        self.collect()
        return self.payload()

    def reload(self, ident: int, partner_id: int | None) -> dict:
        """reload_current: the latest lines, pairs and rules; the page keeps or drops its drafts."""
        self._check()
        active = {bubble for _, bubble, _ in self.project.line_order()}
        if ident not in active or (partner_id and partner_id not in active):
            raise ValueError(GONE)
        self.pairs, self.rules = settings(self.project)
        self._rescan(ident, partner_id)
        self.collect()
        return self.payload()
