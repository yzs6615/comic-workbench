"""Fresh, isolated data for the browser tests and design screenshots.

Copies a few sample chapters into web/e2e/.data/projects (copies only: opening upgrades old
schemas in place, and the originals under 样例/ must stay untouched) and lays out a raw
three-chapter series folder that the tests import through the real API to fill the shelf.
Nothing here touches the user's own settings, recent list or library.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from storage import Project  # noqa: E402

SAMPLES = [
    # (source, copy name)
    (ROOT.parent / "第42话-本地识别试用.comicproj", "第42话 雨夜的约定.comicproj"),
    (ROOT / "样例" / "WorkBuddy第二组" / "义演之夜.comicproj", "义演之夜.comicproj"),
    (ROOT / "样例" / "修锁铺的一天.comicproj", "修锁铺的一天.comicproj"),
    (ROOT / "样例" / "看图校对" / "排练场-校正后.comicproj", "排练场（校对稿）.comicproj"),
    (ROOT / "样例" / "不规则气泡排版" / "排练场的两句对白.comicproj", "排练场的两句对白.comicproj"),
]

SERIES = "灯下的修锁铺"
SERIES_SOURCES = [
    ("第01话 开张", ROOT / "样例" / "修锁铺的一天.comicproj"),
    ("第02话 义演之夜", ROOT / "样例" / "WorkBuddy第二组" / "义演之夜.comicproj"),
    ("第03话 排练场", ROOT / "样例" / "不规则气泡排版" / "排练场的两句对白.comicproj"),
]


def main(data: Path) -> None:
    if data.exists():
        shutil.rmtree(data)
    projects, library, settings, raw = (data / name for name in ("projects", "library", "settings", "raw"))
    for folder in (projects, library, settings, raw):
        folder.mkdir(parents=True)

    for source, name in SAMPLES:
        if source.exists():
            shutil.copy2(source, projects / name)

    for chapter, source in SERIES_SOURCES:
        folder = raw / SERIES / chapter
        folder.mkdir(parents=True)
        project = Project.open(source, readonly=True)
        try:
            for index, page in enumerate(project.pages(), 1):
                data_bytes = project.image_bytes(page.id, original=True)
                suffix = ".jpg" if data_bytes[:3] == b"\xff\xd8\xff" else ".png"
                (folder / f"{index:03d}{suffix}").write_bytes(data_bytes)
        finally:
            project.close()

    print(str(data))


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).with_name(".data"))
