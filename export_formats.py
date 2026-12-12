"""Additional chapter formats. Encoders run on the export worker, one page at a time."""

from dataclasses import asdict
from datetime import datetime, timezone
import json
from struct import pack
from uuid import uuid4
from xml.sax.saxutils import escape
from zipfile import ZIP_STORED, ZIP_DEFLATED, ZipFile

from PySide6.QtCore import QFile, QIODevice, QMarginsF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter

from generated_pixels import png_bytes, rgba


def write_chapter(project, pages, target, extension, render):
    title = project.path.stem
    if extension == ".pdf":
        _pdf(target, title, pages, render)
    elif extension == ".epub":
        _epub(target, title, pages, render)
    elif extension == ".txt":
        with target.open("w", encoding="utf-8-sig") as stream:
            for index, page in enumerate(pages, 1):
                print(f"第 {index} 页　{page.name}", file=stream)
                for number, bubble in enumerate(project.bubbles(page.id), 1):
                    print(f"{number}. {bubble.speaker} → {bubble.listener}" if bubble.speaker or bubble.listener
                          else f"{number}.", bubble.source, bubble.translation, "", sep="\n", file=stream)
                print(file=stream)
    elif extension == ".json":
        result = dict(title=title, pages=[])
        for page in pages:
            bubbles = []
            for bubble in project.bubbles(page.id):
                # Pixel caches belong in the project, not the text interchange file.
                item = asdict(bubble)
                item.pop("generated_ink")
                item["variants"] = asdict(project.translation_variants(bubble))
                bubbles.append(item)
            result["pages"].append(dict(**asdict(page), version_id=project.active_version(page.id),
                                        bubbles=bubbles, effects_visible=project.sound_effect_layer_visible(page.id),
                                        effects=[asdict(e) for e in project.sound_effects(page.id)]))
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        raise ValueError("未知的整章文件格式。")


def _pdf(target, title, pages, render):
    device = QFile(str(target))
    if not device.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(device.errorString())
    writer = QPdfWriter(device)
    writer.setTitle(title)
    # Use integer PDF points so odd pixel widths never acquire a white edge.
    writer.setResolution(72)
    painter = QPainter()
    try:
        for number, page in enumerate(pages, 1):
            image = render(number, page)
            size = QPageSize(QSizeF(image.size()), QPageSize.Unit.Point, "",
                             QPageSize.SizeMatchPolicy.ExactMatch)
            layout = QPageLayout(size, QPageLayout.Orientation.Portrait, QMarginsF(), QPageLayout.Unit.Point)
            layout.setMode(QPageLayout.Mode.FullPageMode)
            if not writer.setPageLayout(layout):
                raise OSError(f"无法设置 PDF 第 {number} 页尺寸。")
            if not (painter.begin(writer) if number == 1 else writer.newPage()):
                raise OSError(f"创建 PDF 第 {number} 页失败。")
            painter.drawImage(0, 0, image)
    finally:
        if painter.isActive():
            painter.end()
        del writer
        device.close()
    if device.error() != QFile.FileError.NoError:
        raise OSError(device.errorString())


def _epub(target, title, pages, render):
    manifest, spine, links = [], [], []
    xhtml = '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml",
                         '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                         '<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>'
                         '</rootfiles></container>')
        for index, page in enumerate(pages, 1):
            image = render(index, page)
            key = f"p{index:04}"
            label = f"第 {index} 页"
            archive.writestr(f"{key}.png", png_bytes(image), compress_type=ZIP_STORED)
            archive.writestr(f"{key}.xhtml", f'{xhtml}<head><title>{label}</title>'
                             f'<meta name="viewport" content="width={image.width()},height={image.height()}"/>'
                             f'</head><body style="margin:0"><img src="{key}.png" alt="{label}"/></body></html>')
            manifest.append(f'<item id="{key}" href="{key}.xhtml" media-type="application/xhtml+xml"/>'
                            f'<item id="img{key}" href="{key}.png" media-type="image/png"/>')
            spine.append(f'<itemref idref="{key}"/>')
            links.append(f'<li><a href="{key}.xhtml">{label}</a></li>')
        modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        archive.writestr("nav.xhtml", f'{xhtml}<head><title>目录</title></head><body>'
                         f'<nav epub:type="toc"><ol>{"".join(links)}</ol></nav></body></html>')
        archive.writestr("book.opf",
                         '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book">'
                         '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                         f'<dc:identifier id="book">urn:uuid:{uuid4()}</dc:identifier>'
                         f'<dc:title>{escape(title)}</dc:title><dc:language>zh</dc:language>'
                         f'<meta property="dcterms:modified">{modified}</meta>'
                         '<meta property="rendition:layout">pre-paginated</meta></metadata><manifest>'
                         '<item id="nav" properties="nav" href="nav.xhtml" media-type="application/xhtml+xml"/>'
                         f'{"".join(manifest)}</manifest><spine>{"".join(spine)}</spine></package>')


def write_psd(path, source, image):
    """PSD v1, 8-bit RGB. Store the original and a raster overlay of all changed pixels."""
    width, height = image.width(), image.height()
    if max(width, height) > 30000:
        raise ValueError("PSD 单边不能超过 30000 像素。")
    original, composite = rgba(source), rgba(image)
    overlay = composite.copy()
    overlay[(original == composite).all(axis=2)] = 0
    layers = [(b"Artwork", original), (b"Lettering", overlay)]
    # Planar data is stored raw to allow writing one channel at a time.
    records = bytearray()
    for name, _ in layers:
        records.extend(pack(">4iH", 0, 0, height, width, 4))
        for channel in (0, 1, 2, -1):
            records.extend(pack(">hI", channel, 2 + width * height))
        records.extend(b"8BIMnorm\xff\0\0\0")
        pascal = bytes([len(name)]) + name
        extra = bytes(8) + pascal + bytes(-len(pascal) % 4)
        records.extend(pack(">I", len(extra)) + extra)
    length = 2 + len(records) + len(layers) * 4 * (2 + width * height)
    with path.open("wb") as stream:
        # Negative layer count indicates the fourth composite channel is merged transparency.
        stream.write(pack(">4sH6xHIIHH", b"8BPS", 1, 4, height, width, 8, 3))
        stream.write(pack(">IIIIh", 0, 0, length + 8, length, -len(layers)))
        stream.write(records)
        for _, pixels in layers:
            for channel in range(4):
                stream.write(b"\0\0")
                stream.write(pixels[:, :, channel].tobytes())
        stream.write(bytes(6))  # No global mask, no composite compression.
        for channel in range(4):
            stream.write(composite[:, :, channel].tobytes())
