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
IGNORED_FOLDERS = frozenset({
    "translated", "translations", "output", "outputs", "export", "exports",
    "result", "results", "final", "done", "masks", "mask", "inpaint", "inpainted",
    "cleaned", "clean", "debug", "temp", "tmp", "backup", "backups", "old", "archive",
    "captures", "progress_captures", "raw_assets", "translation_work",
    "original_scrambled", "scrambled", "cache", "thumbnails", "thumbs", "previews",
    "译图", "成品", "导出", "遮罩", "蒙版", "备份", "缓存", "临时",
})
# Restrict automatic exclusion to generated names, not incidental words in a page title.
_AUXILIARY = re.compile(
    r"^(?:_*(?:original_|translated_|raw_)?contact(?:[ _-]?sheet)?(?:[ _-].*)?|"
    r"_?debug[._-].*|(?:总览图|联系表|缩略图|调试图|预览图)(?:[._-].*)?|"
    r"(?:page[ _-]?)?\d+[._-](?:mask|thumbnail|thumb|preview))$", re.IGNORECASE,
)
_IGNORED_VARIANT = re.compile(
    r"^(?:tmp|temp|exports?|output|backup|debug|capture[s]?|masks?|translated)"
    r"(?:\d+|[_. -].*)$", re.IGNORECASE,
)
SERIES_CONTAINER_NAMES = frozenset({"manga", "comics", "comic", "chapters", "漫画", "漫", "原稿", "生肉"})
_CHAPTER_NAME_RE = re.compile(
    r"^(?:chapter|chap|ch|ep|episode|vol|volume|part)[\s._-]*\d+"
    r"|^第\s*[0-9一二三四五六七八九十百千两零〇]+\s*[话話章回卷册冊部集]"
    r"|^\d{1,5}(?:[._-]\d+)?(?:$|[ ._-]\D)",
    re.IGNORECASE,
)
DEFAULT_NAME = "未命名漫画"
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def natural_order(path) -> list:
    """Sort key that puts page 2 before page 10."""
    return [int(piece) if piece.isdigit() else piece.casefold() for piece in re.split(r"([0-9]+)", str(path))]


@dataclass(frozen=True)
class ChapterSource:
    name: str
    source: Path
    chapter_dir: Path
    images: list[Path]
    candidates: list[tuple[Path, list[Path]]] = field(default_factory=list)


@dataclass(frozen=True)
class FolderInspection:
    images: list[Path]
    source: Path
    chapters: list[ChapterSource] = field(default_factory=list)
    candidates: list[tuple[Path, list[Path]]] = field(default_factory=list)
    series_name: str = ""


@dataclass
class Drop:
    project: Path | None = None             # a .comicproj among the files: it is opened, nothing imported
    images: list[Path] = field(default_factory=list)
    name: str = DEFAULT_NAME                # for a project made from the images
    skipped: int = 0                        # files that are neither pictures nor projects
    chapters: list[ChapterSource] = field(default_factory=list)
    series_name: str = ""
    candidates: list[tuple[Path, list[Path]]] = field(default_factory=list)

    @property
    def usable(self) -> bool:
        return self.project is not None or bool(self.images) or bool(self.chapters)


def is_image(path: Path) -> bool:
    return path.suffix.lower() in IMAGE_SUFFIXES


def is_ignored_folder(path: Path) -> bool:
    name = path.name
    return name.startswith((".", "_")) or name.casefold() in IGNORED_FOLDERS or bool(_IGNORED_VARIANT.fullmatch(name))


def is_auxiliary_image(path: Path) -> bool:
    return path.name.startswith(".") or bool(_AUXILIARY.fullmatch(path.stem))


def images_directly_in(folder: Path, *, include_auxiliary: bool = False) -> list[Path]:
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return sorted(
        (p for p in entries
         if p.is_file() and is_image(p) and not p.name.startswith(".")
         and (include_auxiliary or not is_auxiliary_image(p))),
        key=natural_order,
    )


def _raw_subfolders_with_images(folder: Path) -> list[tuple[Path, list[Path]]]:
    try:
        subfolders = sorted((p for p in folder.iterdir() if p.is_dir()), key=natural_order)
    except OSError:
        return []
    found = []
    for sub in subfolders:
        if sub.name.startswith((".", "_")):
            continue
        if sub.name.casefold() in RAW_FOLDERS:
            pics = images_directly_in(sub)
            if pics:
                found.append((sub, pics))
    return found


def _series_name(folder: Path) -> str:
    name = folder.name
    if name.casefold() in SERIES_CONTAINER_NAMES and folder.parent.name:
        name = folder.parent.name
    name = _UNSAFE.sub("", name).strip(" .")
    return name or DEFAULT_NAME


def _looks_like_chapter_name(name: str) -> bool:
    return bool(_CHAPTER_NAME_RE.match(name.strip()))


def _chapter_order(path: Path):
    def number(match):
        digits = dict(zip("零一二三四五六七八九〇两", (*range(10), 0, 2)))
        units = {"十": 10, "百": 100, "千": 1000}
        value = part = 0
        for c in match.group():
            if c in units:
                value += (part or 1) * units[c]
                part = 0
            else:
                part = 10 * part + digits[c]
        return str(value + part)
    return natural_order(re.sub(r"(?<=第)[零一二三四五六七八九〇两十百千]+(?=[话話章回卷册冊部集])",
                                number, str(path)))


def _subfolders(folder: Path):
    try:
        return sorted((p for p in folder.iterdir() if p.is_dir() and not is_ignored_folder(p)
                       and not p.is_symlink() and not p.is_junction()), key=_chapter_order)
    except OSError:
        return []


def _children(folder: Path, *, volumes=True) -> list[ChapterSource]:
    chapters = []
    for sub in _subfolders(folder):
        raw = _raw_subfolders_with_images(sub)
        if raw:
            if len(raw) == 1:
                source, pages = raw[0]
                chapters.append(ChapterSource(project_name(sub), source, sub, pages))
            else:
                chapters.append(ChapterSource(project_name(sub), sub, sub, [], candidates=raw))
            continue
        # Bounded descent covers series / volume / chapter / original. Include
        # volume names so two different "第一话" projects stay distinguishable.
        pages = images_directly_in(sub)
        if volumes and (not pages or re.match(r"^(?:vol|第.+[卷册冊])", sub.name, re.I)):
            nested = _children(sub, volumes=False)
            if nested and all(_chapter_like(ch) for ch in nested):
                chapters.extend(ChapterSource(f"{project_name(sub)} {ch.name}", ch.source,
                                              ch.chapter_dir, ch.images, ch.candidates) for ch in nested)
                continue
        if pages:
            chapters.append(ChapterSource(project_name(sub), sub, sub, pages))
    return chapters


def _chapter_like(ch):
    return bool(ch.candidates or ch.source != ch.chapter_dir or _looks_like_chapter_name(ch.chapter_dir.name))


def inspect_folder(folder: Path) -> FolderInspection:
    """Recognize chapters before treating a series cover as a standalone page."""
    folder = Path(folder)
    raw_hits = _raw_subfolders_with_images(folder)
    if len(raw_hits) == 1:
        sub, pics = raw_hits[0]
        return FolderInspection(pics, sub)
    if raw_hits:
        return FolderInspection([], folder, candidates=raw_hits)
    own = images_directly_in(folder)
    chapters = _children(folder)
    if len(chapters) >= 2 and (sum(map(_chapter_like, chapters)) * 2 >= len(chapters)
                               or any(ch.candidates for ch in chapters)):
        return FolderInspection([], folder, chapters=chapters, series_name=_series_name(folder))
    if len(chapters) == 1 and (not own or _chapter_like(chapters[0])):
        ch = chapters[0]
        return FolderInspection(ch.images, ch.source, candidates=ch.candidates)
    if own:
        return FolderInspection(own, folder)
    return FolderInspection([], folder, candidates=[(ch.source, ch.images) for ch in chapters])


def folder_images(folder: Path) -> tuple[list[Path], Path]:
    """A dropped chapter folder's raw page images and the folder they live in.

    Prefers raw-scan subfolders (original, originals, raw, raws, 原图, 原稿, 生肉) over
    stray contact sheets/previews in the chapter root, filters out auxiliary files, and
    returns ([], folder) for ambiguous folders or multi-chapter series roots.
    """
    info = inspect_folder(folder)
    return info.images, info.source


def discover_chapters(folder: Path) -> tuple[str, list[ChapterSource]]:
    """Discover all independent chapters inside a manga series folder in natural order."""
    info = inspect_folder(folder)
    if info.chapters:
        return info.series_name, info.chapters
    if info.images:
        return project_name(info.source), [ChapterSource(project_name(info.source), info.source, Path(folder), info.images)]
    return "", []


def project_name(source: Path) -> str:
    """A project name for pages from this folder: the folder's own, or its parent's for a raw-scan folder."""
    name = source.name
    if name.casefold() in RAW_FOLDERS and source.parent.name:
        name = source.parent.name
    name = _UNSAFE.sub("", name).strip(" .")
    return name or DEFAULT_NAME


def read_drop(paths) -> Drop:
    """Sort dropped or copied files into a project to open, pages to import, or chapters of a series."""
    drop = Drop()
    sources, folders = [], []
    for path in dict.fromkeys(map(Path, paths)):
        if path.is_dir():
            info = inspect_folder(path)
            if info.chapters:
                drop.chapters.extend(info.chapters)
                drop.series_name = drop.series_name or info.series_name
            elif info.images or info.candidates:
                folders.append(ChapterSource(project_name(info.source), info.source, path, info.images, info.candidates))
        elif path.is_file() and path.suffix.lower() == ".comicproj":
            drop.project = drop.project or path
        elif path.is_file() and is_image(path):
            drop.images.append(path)
            sources.append(path.parent)
        else:
            drop.skipped += 1
    if len(folders) > 1 or drop.chapters:
        drop.chapters.extend(folders)
        drop.chapters.sort(key=lambda ch: _chapter_order(ch.chapter_dir))
        if not drop.series_name:
            first = drop.chapters[0].chapter_dir
            parent = first.parent.parent if first.name.casefold() in RAW_FOLDERS else first.parent
            drop.series_name = _series_name(parent)
        if drop.images:
            drop.chapters.append(ChapterSource(project_name(sources[0]), sources[0], sources[0],
                                               list(dict.fromkeys(drop.images))))
            drop.images = []
            sources.clear()
    elif folders:
        ch = folders[0]
        drop.candidates = ch.candidates
        drop.images.extend(ch.images)
        sources.append(ch.source)
    seen = set()
    drop.images = [p for p in drop.images if not (p in seen or seen.add(p))]
    if sources:
        drop.name = project_name(sources[0])
    elif drop.series_name:
        drop.name = drop.series_name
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
