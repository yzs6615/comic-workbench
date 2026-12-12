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
AUXILIARY_IMAGE_TOKENS = frozenset({
    "contact", "contactsheet", "overview", "preview", "thumb", "thumbnail", "thumbnails",
    "debug", "mask", "masks", "inpaint", "inpainted", "temp", "tmp", "backup", "bak",
    "staging", "capture", "captures",
    "总览", "总览图", "联系表", "缩略图", "预览", "预览图", "调试", "调试图", "遮罩", "蒙版", "临时",
})
AUXILIARY_PHRASES = ("总览图", "联系表", "缩略图", "调试图", "预览图", "contact_sheet", "contactsheet")
SERIES_CONTAINER_NAMES = frozenset({"manga", "comics", "comic", "chapters", "漫画", "漫", "原稿", "生肉"})
_CHAPTER_NAME_RE = re.compile(
    r"^(?:chapter|chap|ch|ep|episode|vol|volume|part)[\s._-]*\d+"
    r"|^第\s*[0-9一二三四五六七八九十百千两零〇]+\s*[话話章回卷册冊部集]"
    r"|^\d{1,5}(?:[._-]\d+)?$",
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
    return name.startswith((".", "_")) or name.casefold() in IGNORED_FOLDERS


def is_auxiliary_image(path: Path) -> bool:
    """Detect contact sheets, debug snapshots, masks, previews and temp files."""
    name = path.name
    if name.startswith((".", "_")):
        return True
    stem_cf = path.stem.casefold()
    if any(phrase in stem_cf for phrase in AUXILIARY_PHRASES):
        return True
    tokens = re.findall(r"[a-z]+|[\u4e00-\u9fff]+", stem_cf)
    return any(tok in AUXILIARY_IMAGE_TOKENS for tok in tokens)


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


def inspect_folder(folder: Path) -> FolderInspection:
    """Inspect a dropped/selected folder: single chapter, multi-chapter series, or ambiguous candidates."""
    folder = Path(folder)
    raw_hits = _raw_subfolders_with_images(folder)
    if len(raw_hits) == 1:
        sub, pics = raw_hits[0]
        return FolderInspection(pics, sub)
    if len(raw_hits) > 1:
        return FolderInspection([], folder, candidates=raw_hits)

    own = images_directly_in(folder)
    if own:
        return FolderInspection(own, folder)

    try:
        subfolders = sorted((p for p in folder.iterdir() if p.is_dir()), key=natural_order)
    except OSError:
        return FolderInspection([], folder)

    valid_subs = [s for s in subfolders if not is_ignored_folder(s)]
    holding: list[tuple[Path, Path, list[Path], bool]] = []
    for sub in valid_subs:
        sub_raw = _raw_subfolders_with_images(sub)
        if len(sub_raw) == 1:
            holding.append((sub, sub_raw[0][0], sub_raw[0][1], True))
            continue
        if len(sub_raw) > 1:
            continue
        sub_own = images_directly_in(sub)
        if sub_own:
            holding.append((sub, sub, sub_own, False))

    if len(holding) == 1:
        _chapter_dir, src, pics, _ = holding[0]
        return FolderInspection(pics, src)

    if len(holding) >= 2:
        raw_count = sum(1 for *_, has_raw in holding if has_raw)
        named_count = sum(1 for chapter_dir, *_ in holding if _looks_like_chapter_name(chapter_dir.name))
        if raw_count >= 2 or raw_count * 2 >= len(holding) or named_count * 2 >= len(holding):
            chapters = [
                ChapterSource(name=project_name(src), source=src, chapter_dir=chapter_dir, images=pics)
                for chapter_dir, src, pics, _ in holding
            ]
            return FolderInspection([], folder, chapters=chapters, series_name=_series_name(folder))
        return FolderInspection([], folder, candidates=[(src, pics) for _, src, pics, _ in holding])

    return FolderInspection([], folder)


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
    sources = []
    for path in map(Path, paths):
        if path.is_dir():
            info = inspect_folder(path)
            if info.images:
                drop.images += info.images
                sources.append(info.source)
            elif info.chapters:
                drop.chapters.extend(info.chapters)
                if not drop.series_name:
                    drop.series_name = info.series_name
            elif info.candidates:
                drop.candidates.extend(info.candidates)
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
