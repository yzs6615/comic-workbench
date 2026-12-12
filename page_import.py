"""What files dropped on or pasted into the workbench mean: a project to open, or pages to bring in.

Plain functions over paths, so the window only decides where the pages go.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})
# A chapter folder often keeps its raw scans in one of these, beside translated pages, masks and notes.
RAW_FOLDERS = frozenset({"original", "originals", "raw", "raws", "原图", "原稿", "生肉"})
DEFAULT_NAME = "未命名漫画"
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def natural_order(path) -> list:
    """Sort key that puts page 2 before page 10."""
    return [int(piece) if piece.isdigit() else piece.casefold() for piece in re.split(r"([0-9]+)", str(path))]


@dataclass
class Drop:
    project: Path | None = None             # a .comicproj among the files: it is opened, nothing imported
    images: list[Path] = field(default_factory=list)
    name: str = DEFAULT_NAME                # for a project made from the images
    skipped: int = 0                        # files that are neither pictures nor projects

    @property
    def usable(self) -> bool:
        return self.project is not None or bool(self.images)


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_SUFFIXES


def images_directly_in(folder: Path) -> list[Path]:
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return sorted((p for p in entries if p.is_file() and is_image(p) and not p.name.startswith(".")),
                  key=natural_order)


def folder_images(folder: Path) -> tuple[list[Path], Path]:
    """A dropped folder's pages, and the folder they are in.

    Its own pictures when it has any; otherwise those of its raw-scan subfolder (original, raw, 原图…),
    or of its only subfolder that holds pictures. A folder of several picture folders gives nothing:
    which one is meant is the user's to say.
    """
    own = images_directly_in(folder)
    if own:
        return own, folder
    try:
        subfolders = sorted((p for p in folder.iterdir() if p.is_dir()), key=natural_order)
    except OSError:
        return [], folder
    for sub in subfolders:
        if sub.name.casefold() in RAW_FOLDERS:
            found = images_directly_in(sub)
            if found:
                return found, sub
    holding = [(sub, found) for sub in subfolders if (found := images_directly_in(sub))]
    if len(holding) == 1:
        return holding[0][1], holding[0][0]
    return [], folder


def project_name(source: Path) -> str:
    """A project name for pages from this folder: the folder's own, or its parent's for a raw-scan folder."""
    name = source.name
    if name.casefold() in RAW_FOLDERS and source.parent.name:
        name = source.parent.name
    name = _UNSAFE.sub("", name).strip(" .")
    return name or DEFAULT_NAME


def read_drop(paths) -> Drop:
    """Sort dropped or copied files into a project to open and pictures to import, in page order."""
    drop = Drop()
    sources = []
    for path in map(Path, paths):
        if path.is_dir():
            found, source = folder_images(path)
            if found:
                drop.images += found
                sources.append(source)
        elif path.is_file() and path.suffix.lower() == ".comicproj":
            drop.project = drop.project or path
        elif path.is_file() and is_image(path):
            drop.images.append(path)
            sources.append(path.parent)
        else:
            drop.skipped += 1
    seen = set()
    drop.images = [p for p in drop.images if not (p in seen or seen.add(p))]
    if sources:
        drop.name = project_name(sources[0])
    return drop


def free_project_path(directory: Path, name: str) -> Path:
    """Where a new project called name can go in directory without replacing one: name, name (2), …"""
    base = _UNSAFE.sub("", name).strip(" .") or DEFAULT_NAME
    candidate = Path(directory) / f"{base}.comicproj"
    number = 2
    while candidate.exists():
        candidate = Path(directory) / f"{base} ({number}).comicproj"
        number += 1
    return candidate
