from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter

from canvas import render_effect_layer, render_page, render_page_layers
from page_import import natural_order
from storage import Project


def _check_target(project: Project, target: Path, extensions: tuple[str, ...]) -> None:
    source = Path(project.path)
    if target.resolve() == source.resolve() or (target.exists() and target.samefile(source)):
        raise ValueError("不能将导出文件写到工程文件上。")
    if target.suffix.lower() not in extensions:
        raise ValueError(f"请使用以下扩展名之一：{', '.join(extensions)}")


def file_signature(path) -> str | None:
    """What a file was when the user agreed to replace it (None: there is no file)."""
    try:
        stat = os.stat(path)
    except FileNotFoundError:
        return None
    return f"{stat.st_mtime_ns}:{stat.st_size}"


class TargetAppeared(FileExistsError):
    """The file to write is there now, and replacing it was never agreed to (or it changed since)."""


def _put_in_place(temporary: Path, target: Path, *, replace: bool, expect: str | None) -> None:
    """Put the finished file in place. ``replace``: the user agreed to replace ``target`` as it was
    then (``expect``, its file_signature); a file there now that was not agreed to is never replaced."""
    if replace:
        now = file_signature(target)
        if expect is not None and now is not None and now != expect:
            raise TargetAppeared(f"「{target.name}」在确认替换之后又被改过，没有覆盖它。请重新导出。")
        os.replace(temporary, target)
        return
    appeared = TargetAppeared(f"「{target.name}」在导出期间出现了同名文件，没有覆盖它。请换个名字，或确认替换后重新导出。")
    try:
        os.link(temporary, target)  # refuses an existing target on every platform, atomically
    except FileExistsError:
        raise appeared from None
    except OSError:
        # No hard links on this volume: a rename never replaces on Windows; elsewhere, check first.
        if os.name != "nt" and target.exists():
            raise appeared from None
        try:
            os.rename(temporary, target)
        except FileExistsError:
            raise appeared from None
        return
    temporary.unlink(missing_ok=True)


@contextmanager
def _temporary_output(target: Path, *, replace: bool = True, expect: str | None = None):
    # Keep both paths on the same filesystem so the final replacement is atomic.
    with NamedTemporaryFile(dir=target.parent, prefix=".comic-export-", delete=False) as file:
        temporary = Path(file.name)
    try:
        yield temporary
        _put_in_place(temporary, target, replace=replace, expect=expect)
    finally:
        temporary.unlink(missing_ok=True)


def _source_image(project, page_id):
    source = QImage.fromData(project.image_bytes(page_id))
    if source.isNull():
        raise ValueError("无法读取工程内的原图。")
    return source


def _page_effects(project, page_id):
    return project.sound_effects(page_id) if project.sound_effect_layer_visible(page_id) else ()


def _render(project: Project, page_id: int) -> QImage:
    return render_page(_source_image(project, page_id), project.bubbles(page_id), _page_effects(project, page_id))


def export_effect_layer(project: Project, page_id: int, target: Path, *, replace: bool = True,
                        expect: str | None = None) -> None:
    """Export visible sound effects on a page-sized transparent canvas."""
    target = Path(target)
    _check_target(project, target, (".png",))
    with project.transaction():
        size = _source_image(project, page_id).size()
        image = render_effect_layer(size, _page_effects(project, page_id))
    with _temporary_output(target, replace=replace, expect=expect) as temporary:
        if not image.save(str(temporary), "PNG"):
            raise OSError("写入拟声词图层失败，请检查目标目录和可用空间。")


def export_page(project: Project, page_id: int, target: Path, *, replace: bool = True,
                expect: str | None = None) -> None:
    """Render a page at the resolution of the active version."""
    target = Path(target)
    _check_target(project, target, (".png", ".jpg", ".jpeg", ".webp", ".psd"))
    with _temporary_output(target, replace=replace, expect=expect) as temporary, project.transaction():
        _write_image(project, page_id, temporary, target.suffix.lower())


def _write_image(project, page_id, temporary, extension):
    if extension == ".psd":
        from export_formats import write_psd
        source = _source_image(project, page_id)
        image, overlay = render_page_layers(source, project.bubbles(page_id), _page_effects(project, page_id))
        write_psd(temporary, source, image, overlay=overlay)
        return
    image = _render(project, page_id)
    jpeg = extension in (".jpg", ".jpeg")
    if jpeg and image.hasAlphaChannel():
        background = QImage(image.size(), QImage.Format.Format_RGB32)
        background.fill(Qt.GlobalColor.white)
        with QPainter(background) as painter:
            painter.drawImage(0, 0, image)
        image = background
    codec = "JPEG" if jpeg else extension[1:].upper()
    if not image.save(str(temporary), codec, 95 if jpeg else 100 if codec == "WEBP" else -1):
        raise OSError("写入图片失败，请检查目标目录和可用空间。")


def export_chapter(project: Project, target: Path, progress=None, *, epub_direction="auto",
                   replace: bool = True, expect: str | None = None) -> None:
    """Export one chapter file in the project's reading order. ``replace``/``expect``: see _put_in_place."""
    target = Path(target)
    _check_target(project, target, (".cbz", ".pdf", ".epub", ".json", ".txt"))
    with _temporary_output(target, replace=replace, expect=expect) as temporary, project.transaction():
        pages = project.pages()
        if not pages:
            raise ValueError("工程内没有可以导出的页面。")
        def render(number, page):
            if progress:
                progress(f"正在导出 {number}/{len(pages)}　{page.name}")
            return _render(project, page.id)
        if target.suffix.lower() != ".cbz":
            from export_formats import write_chapter
            write_chapter(project, pages, temporary, target.suffix.lower(), render, epub_direction=epub_direction)
            return
        digits = max(4, len(str(len(pages))))
        with ZipFile(temporary, "w", compression=ZIP_STORED) as archive:
            for number, page in enumerate(pages, start=1):
                try:
                    image = render(number, page)
                    buffer = QBuffer()
                    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
                        raise OSError("无法编码为 PNG。")
                    archive.writestr(f"{number:0{digits}d}.png", bytes(buffer.data()))
                except (ValueError, OSError) as error:
                    raise OSError(f"导出第 {number} 页「{page.name}」失败：{error}") from error


def export_folder(project_path) -> Path:
    """Where the chapter goes by default: a folder beside the project, named after it."""
    path = Path(project_path)
    return path.parent / f"{path.stem} 导出"


def page_file_names(names: list[str]) -> list[str]:
    """PNG names for the pages in reading order.

    The pages keep their own names while those already sort into reading order; otherwise each name
    gets its page number in front, so a file browser still shows them in order.
    """
    stems = []
    for i, name in enumerate(names, 1):
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", Path(name).stem).strip(" .") or str(i)
        stems.append("_" + stem if Path(stem).is_reserved() else stem)
    if len(set(s.casefold() for s in stems)) == len(stems) and sorted(stems, key=natural_order) == stems:
        return [f"{stem}.png" for stem in stems]
    digits = max(2, len(str(len(stems))))
    return [f"{i:0{digits}d} {stem}.png" for i, stem in enumerate(stems, 1)]


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _output_set(project, folder, extension, owner):
    # Only replace files known to be our own unchanged output. Keep old exports
    # without a manifest and manually edited artwork apart from the fresh set.
    for index in range(100):
        candidate = folder if not index else folder / (f"最新 {extension[1:].upper()}" + (f" {index}" if index > 1 else ""))
        manifest = candidate.with_name(f".{candidate.name}{extension}.comic-export.json")
        if (candidate.is_symlink() or manifest.is_symlink()
                or candidate.is_junction() or (manifest.exists() and not manifest.is_file())):
            continue
        files = {}
        if manifest.exists():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if data["project"] != owner:
                    continue
                files = data["files"]
                if not isinstance(files, dict):
                    continue
            except (ValueError, TypeError, KeyError):
                continue
        candidate.mkdir(parents=True, exist_ok=True)
        existing = [p for p in candidate.iterdir() if p.suffix.lower() == extension]
        if all(not p.is_symlink() and p.is_file() and p.name in files and _digest(p) == files[p.name]
               for p in existing):
            for path in existing:
                _check_target(project, path, (extension,))
            return candidate, manifest, {p: p.stat() for p in existing}
    raise OSError("导出目录已有多份手动修改的图片，请另选目录。")


def _publish(staging, folder, names, manifest, existing):
    # Nothing in the current set is touched until every page encoded successfully.
    if (any(path.stat() != before for path, before in existing.items())
            or any(p.exists() and p not in existing for p in (folder / name for name in names))):
        raise OSError("导出期间文件夹内容有变化，为保留修改，请重试。")
    backup = staging / "previous"
    backup.mkdir()
    moved, published = [], []
    try:
        for path in existing:
            os.replace(path, backup / path.name)
            moved.append(path)
        for name in names:
            target = folder / name
            os.replace(staging / name, target)
            published.append(target)
        os.replace(staging / "manifest", manifest)
    except OSError:
        for target in published:
            target.unlink(missing_ok=True)
        for path in moved:
            os.replace(backup / path.name, path)
        raise
    return published


def export_pages(project: Project, folder: Path, progress=None, *, extension=".png") -> list[Path]:
    """Stage a whole image set, then replace the previous set for this format."""
    if extension not in (".png", ".jpg", ".webp", ".psd"):
        raise ValueError("不支持该图片格式。")
    with project.transaction():
        pages = project.pages()
        if not pages:
            raise ValueError("工程内没有可以导出的页面。")
        names = [Path(name).with_suffix(extension).name for name in page_file_names([p.name for p in pages])]
        folder = Path(folder).absolute()
        if not folder.name:
            folder = folder / (project.path.stem + " 导出")
        owner = hashlib.sha256(os.fsencode(project.path.resolve())).hexdigest()
        folder, manifest, existing = _output_set(project, folder, extension, owner)
        with TemporaryDirectory(dir=folder, prefix=".comic-export-") as stage:
            staging = Path(stage)
            files = {}
            for number, (page, name) in enumerate(zip(pages, names), start=1):
                if progress:
                    progress(f"正在导出 {number}/{len(pages)}　{page.name}")
                _check_target(project, folder / name, (extension,))
                try:
                    _write_image(project, page.id, staging / name, extension)
                    files[name] = _digest(staging / name)
                except (ValueError, OSError) as error:
                    raise OSError(f"导出第 {number} 页「{page.name}」失败：{error}") from error
            data = dict(project=owner, files=files)
            (staging / "manifest").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            return _publish(staging, folder, names, manifest, existing)
