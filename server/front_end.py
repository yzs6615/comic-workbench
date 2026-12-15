"""Whether the built web interface (web/dist) still matches its sources.

The launcher asks this before opening the window, so a change under ``web/`` is built once on the
next start instead of silently showing the previous build.
"""
from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"

# Everything vite reads to produce web/dist. Tests, screenshots and the Playwright config are not.
SOURCES = ("src", "public", "index.html", "package.json", "package-lock.json", "vite.config.ts", "tsconfig.json")

READY, BUILD, INSTALL = "ready", "build", "install"
EXIT_CODES = {READY: 0, BUILD: 1, INSTALL: 2}


def _newest(path: Path) -> float:
    if path.is_file():
        return path.stat().st_mtime
    if path.is_dir():
        return max((f.stat().st_mtime for f in path.rglob("*") if f.is_file()), default=0.0)
    return 0.0


_ASSET = re.compile(r'(?:src|href)="(?:\./|/)?(assets/[^"?#]+)')


def _assets_present(dist: Path) -> bool:
    """Every script and style index.html loads is really there (a half-copied or cleaned dist is
    rebuilt instead of opening a blank window)."""
    try:
        page = (dist / "index.html").read_text(encoding="utf-8")
    except OSError:
        return False
    return all((dist / name).is_file() for name in _ASSET.findall(page))


def state(web: Path = WEB) -> str:
    """READY when web/dist is newer than every source and complete. Otherwise BUILD, or INSTALL first
    when the packages are missing or older than the lock file."""
    built = web / "dist" / "index.html"
    if (built.is_file() and max(_newest(web / name) for name in SOURCES) <= built.stat().st_mtime
            and _assets_present(web / "dist")):
        return READY
    installed = web / "node_modules" / ".package-lock.json"
    lock = web / "package-lock.json"
    if not installed.is_file() or (lock.is_file() and lock.stat().st_mtime > installed.stat().st_mtime):
        return INSTALL
    return BUILD
