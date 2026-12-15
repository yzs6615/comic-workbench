"""Preferences and folders shared with the desktop workbench.

Recent projects, the projects folder, the shelf database, "auto find after import" and the
large-text switch use the very same QSettings keys and locations as ``app.py``, so both front
ends see one list of recent work. The web theme has its own key: the new UI always starts in
Manuscript Light until the user switches it, whatever the old window was set to.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6 import QtCore

THEMES = ("light", "dark")
THEME_KEY = "web/theme"
AUTO_CONTINUE_KEY = "web/auto_continue"
AUTO_FIND_KEY = "auto/after_import"      # shared with the desktop window's import menu
LARGE_TEXT_KEY = "ui/largeEditor"        # shared with the desktop window's Ctrl+Shift+L
TINT_KEY = "ui/tint"                     # shared with the desktop canvas's 着色 (T)
FOLD_KEYS = {"foldRoles": "ui/fold_roles", "foldLettering": "ui/fold_lettering"}   # shared inspector folds
PANEL_KEYS = {"railOpen": "web/rail_open", "inspectorOpen": "web/inspector_open"}
REVIEW_KEY = "web/review_mode"           # 校对方式, the web window's only (workflow_service.REVIEW_MODES)
REVIEW_MODES = ("anomalies", "accept", "every")

THEME_BACKGROUND = {"light": "#F5F2EB", "dark": "#111113"}
THEME_BORDER = {"light": "#D8D3C8", "dark": "#2A2A2E"}


def _settings():
    # Looked up on every call so the isolated test runner's QSettings patch applies.
    return QtCore.QSettings("ComicWorkbench", "Workbench")


def _bool(settings, key, default):
    return bool(settings.value(key, default, type=bool))


class Preferences:
    def snapshot(self) -> dict:
        s = _settings()
        theme = str(s.value(THEME_KEY, "light") or "light")
        review = str(s.value(REVIEW_KEY, "anomalies") or "anomalies")
        return {
            "reviewMode": review if review in REVIEW_MODES else "anomalies",
            "theme": theme if theme in THEMES else "light",
            "autoContinue": _bool(s, AUTO_CONTINUE_KEY, False),
            "autoFind": _bool(s, AUTO_FIND_KEY, True),
            "largeText": _bool(s, LARGE_TEXT_KEY, False),
            "tint": _bool(s, TINT_KEY, True),
            **{name: _bool(s, key, False) for name, key in FOLD_KEYS.items()},
            **{name: _bool(s, key, True) for name, key in PANEL_KEYS.items()},
        }

    def update(self, values: dict) -> dict:
        s = _settings()
        if "theme" in values:
            if values["theme"] not in THEMES:
                raise ValueError("未知主题。")
            s.setValue(THEME_KEY, values["theme"])
        if "reviewMode" in values:
            if values["reviewMode"] not in REVIEW_MODES:
                raise ValueError("未知校对方式。")
            s.setValue(REVIEW_KEY, values["reviewMode"])
        for name, key in (("autoContinue", AUTO_CONTINUE_KEY), ("autoFind", AUTO_FIND_KEY),
                          ("largeText", LARGE_TEXT_KEY), ("tint", TINT_KEY), *FOLD_KEYS.items(),
                          *PANEL_KEYS.items()):
            if name in values:
                s.setValue(key, bool(values[name]))
        s.sync()
        return self.snapshot()

    @property
    def theme(self) -> str:
        return self.snapshot()["theme"]


@dataclass(frozen=True)
class Folders:
    projects_home: Path
    library: Path

    @classmethod
    def default(cls) -> "Folders":
        """The desktop workbench's own locations (app.py project_home / library_store_path)."""
        locations = QtCore.QStandardPaths
        documents = locations.writableLocation(locations.StandardLocation.DocumentsLocation)
        data = locations.writableLocation(locations.StandardLocation.GenericDataLocation)
        return cls(Path(documents) / "漫译工作台", Path(data) / "漫译工作台" / "library.sqlite3")
