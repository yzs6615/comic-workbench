"""Additional chapter formats. Encoders run on the export worker, one page at a time."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import json
import re
from struct import pack
from uuid import uuid4
from xml.sax.saxutils import escape
from zipfile import ZIP_STORED, ZIP_DEFLATED, ZipFile

import numpy as np
from PySide6.QtCore import QFile, QIODevice, QMarginsF, QSizeF
from PySide6.QtGui import QPageLayout, QPageSize, QPainter, QPdfWriter

from generated_pixels import png_bytes, rgba


_BCP47_ALIASES = {
    "简体中文": "zh-Hans", "简中": "zh-Hans", "中文": "zh-Hans", "汉语": "zh-Hans",
    "zh": "zh-Hans", "zh-cn": "zh-Hans", "zh-sg": "zh-Hans", "zh-hans": "zh-Hans", "zh-hans-cn": "zh-Hans",
    "繁體中文": "zh-Hant", "繁体中文": "zh-Hant", "繁中": "zh-Hant",
    "zh-tw": "zh-Hant", "zh-hk": "zh-Hant", "zh-mo": "zh-Hant", "zh-hant": "zh-Hant", "zh-hant-tw": "zh-Hant",
    "粤语": "yue", "粵語": "yue", "yue": "yue",
    "日语": "ja", "日文": "ja", "日本語": "ja", "japanese": "ja", "ja": "ja", "jp": "ja", "ja-jp": "ja",
    "英语": "en", "英文": "en", "english": "en", "en": "en", "en-us": "en-US", "en-gb": "en-GB",
    "韩语": "ko", "韩文": "ko", "한국어": "ko", "korean": "ko", "ko": "ko", "ko-kr": "ko",
    "法语": "fr", "french": "fr", "fr": "fr",
    "德语": "de", "german": "de", "de": "de",
    "西班牙语": "es", "spanish": "es", "es": "es",
    "葡萄牙语": "pt", "portuguese": "pt", "pt": "pt",
    "意大利语": "it", "italian": "it", "it": "it",
    "俄语": "ru", "russian": "ru", "ru": "ru",
    "泰语": "th", "thai": "th", "th": "th",
    "印尼语": "id", "indonesian": "id", "id": "id",
    "越南语": "vi", "vietnamese": "vi", "vi": "vi",
    "阿拉伯语": "ar", "arabic": "ar", "ar": "ar",
}
_BCP47_RE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|\d{3}))?(?:-[A-Za-z0-9]{5,8})*$")
_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff\uff66-\uff9f]")
_HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff]")
_HAN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_ARABIC_RE = re.compile(r"[\u0600-\u06ff]")
_THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
_CYRILLIC_RE = re.compile(r"[\u0400-\u04ff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def normalize_bcp47(value: str) -> str:
    """Normalize a project language name or tag to a valid BCP 47 language tag."""
    cleaned = (value or "").strip().replace("_", "-")
    if not cleaned:
        return ""
    key = cleaned.casefold()
    if key in _BCP47_ALIASES:
        return _BCP47_ALIASES[key]
    if _BCP47_RE.match(cleaned):
        parts = cleaned.split("-")
        out = [parts[0].lower()]
        for part in parts[1:]:
            if len(part) == 4 and part.isalpha():
                out.append(part.title())
            elif len(part) == 2 and part.isalpha():
                out.append(part.upper())
            else:
                out.append(part.lower())
        return "-".join(out)
    return ""


def _infer_script_language(texts: list[str]) -> str:
    joined = "\n".join(t for t in texts if t and t.strip())
    if not joined:
        return ""
    if _KANA_RE.search(joined) and not (set(_KANA_RE.findall(joined)) == {"の"} and _HAN_RE.search(joined)):
        return "ja"
    if _HANGUL_RE.search(joined):
        return "ko"
    if _ARABIC_RE.search(joined):
        return "ar"
    if _THAI_RE.search(joined):
        return "th"
    if _CYRILLIC_RE.search(joined):
        return "ru"
    if _HAN_RE.search(joined):
        return "zh-Hans"
    if _LATIN_RE.search(joined):
        return "en"
    return ""


def detect_epub_metadata(project, pages) -> tuple[list[str], str]:
    """Return (bcp47_languages, page_progression_direction) for EPUB packaging."""
    lang_counts: Counter[str] = Counter()
    final_counts: Counter[str] = Counter()
    translations: list[str] = []
    sources: list[str] = []
    for page in pages:
        for bubble in project.bubbles(page.id):
            if bubble.source.strip():
                sources.append(bubble.source)
            if bubble.translation.strip():
                translations.append(bubble.translation)
                tag = normalize_bcp47(bubble.translation_language) or _infer_script_language([bubble.translation])
                if tag:
                    lang_counts[tag] += 1
                    if bubble.translation_state in ("confirmed", "manual"):
                        final_counts[tag] += 1

    if lang_counts:
        languages = sorted(lang_counts, key=lambda t: (-final_counts[t], -lang_counts[t], t))
    else:
        inferred = _infer_script_language(translations)
        ref_lang = normalize_bcp47(project.translation_metadata().get("reference_language", ""))
        if not translations:
            inferred = _infer_script_language(sources) or ref_lang
        elif not inferred:
            inferred = ref_lang
        languages = [inferred or "und"]

    primary = languages[0]
    src_joined = "\n".join(sources)
    if _infer_script_language(sources) == "ja":
        direction = "rtl"
    elif primary.split("-", 1)[0] in ("ar", "he", "fa", "ur"):
        direction = "rtl"
    elif not src_joined:
        direction = "rtl"
    else:
        direction = "ltr"
    return languages, direction


def write_chapter(project, pages, target, extension, render, *, epub_direction="auto"):
    title = project.path.stem
    if extension == ".pdf":
        _pdf(target, title, pages, render)
    elif extension == ".epub":
        languages, direction = detect_epub_metadata(project, pages)
        if epub_direction not in ("auto", "rtl", "ltr"):
            raise ValueError("阅读方向必须为 auto、rtl 或 ltr。")
        _epub(target, title, pages, render, languages=languages,
              direction=direction if epub_direction == "auto" else epub_direction)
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
                item.pop("review_revision", None)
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


def _epub_labels(primary_lang: str):
    base = primary_lang.split("-", 1)[0].lower()
    if base in ("zh", "yue"):
        return "目录", lambda i: f"第 {i} 页"
    if base == "ja":
        return "目次", lambda i: f"{i} ページ"
    if base == "ko":
        return "목차", lambda i: f"{i}페이지"
    return "Contents", lambda i: f"Page {i}"


def _epub(target, title, pages, render, *, languages=("zh-Hans",), direction="rtl"):
    languages = [lang for lang in languages if lang] or ["und"]
    primary_lang = languages[0]
    toc_title, page_label = _epub_labels(primary_lang)
    manifest, spine, links = [], [], []
    lang_attr = escape(primary_lang)
    xhtml = (f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
             f'xml:lang="{lang_attr}" lang="{lang_attr}">')
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml",
                         '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                         '<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>'
                         '</rootfiles></container>')
        for index, page in enumerate(pages, 1):
            image = render(index, page)
            key = f"p{index:04}"
            label = page_label(index)
            archive.writestr(f"{key}.png", png_bytes(image), compress_type=ZIP_STORED)
            archive.writestr(f"{key}.xhtml", f'{xhtml}<head><title>{escape(label)}</title>'
                             f'<meta name="viewport" content="width={image.width()},height={image.height()}"/>'
                             f'</head><body style="margin:0"><img src="{key}.png" alt="{escape(label)}"/></body></html>')
            manifest.append(f'<item id="{key}" href="{key}.xhtml" media-type="application/xhtml+xml"/>'
                            f'<item id="img{key}" href="{key}.png" media-type="image/png"/>')
            spine.append(f'<itemref idref="{key}"/>')
            links.append(f'<li><a href="{key}.xhtml">{escape(label)}</a></li>')
        modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        archive.writestr("nav.xhtml", f'{xhtml}<head><title>{escape(toc_title)}</title></head><body>'
                         f'<nav epub:type="toc"><ol>{"".join(links)}</ol></nav></body></html>')
        dc_languages = "".join(f"<dc:language>{escape(lang)}</dc:language>" for lang in languages)
        progression = "rtl" if direction == "rtl" else "ltr"
        archive.writestr("book.opf",
                         '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="book">'
                         '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                         f'<dc:identifier id="book">urn:uuid:{uuid4()}</dc:identifier>'
                         f'<dc:title>{escape(title)}</dc:title>{dc_languages}'
                         f'<meta property="dcterms:modified">{modified}</meta>'
                         '<meta property="rendition:layout">pre-paginated</meta></metadata><manifest>'
                         '<item id="nav" properties="nav" href="nav.xhtml" media-type="application/xhtml+xml"/>'
                         f'{"".join(manifest)}</manifest>'
                         f'<spine page-progression-direction="{progression}">{"".join(spine)}</spine></package>')


def _recover_overlay(original: np.ndarray, composite: np.ndarray) -> np.ndarray:
    """Invert Porter-Duff source-over when a caller supplies only (source, composite)."""
    changed = (original != composite).any(axis=2)
    overlay = np.zeros_like(composite)
    if not changed.any():
        return overlay
    opaque = changed & (original[:, :, 3] == 255)
    overlay[opaque] = composite[opaque]
    translucent = changed & (original[:, :, 3] < 255)
    if translucent.any():
        da = original[:, :, 3][translucent].astype(np.float64) / 255.0
        oa = composite[:, :, 3][translucent].astype(np.float64) / 255.0
        denom = np.maximum(1.0 - da, 1e-12)
        sa = np.clip((oa - da) / denom, 0.0, 1.0)
        comp_rgb = composite[:, :, :3][translucent].astype(np.float64)
        orig_rgb = original[:, :, :3][translucent].astype(np.float64)
        out_rgb = np.zeros_like(comp_rgb)
        visible = sa > 1e-6
        if visible.any():
            sa_v = sa[visible, None]
            oa_v = oa[visible, None]
            da_v = da[visible, None]
            out_rgb[visible] = np.clip((comp_rgb[visible] * oa_v - orig_rgb[visible] * da_v * (1.0 - sa_v)) / sa_v, 0.0, 255.0)
        recovered = np.zeros((int(translucent.sum()), 4), dtype=np.uint8)
        recovered[:, :3] = np.round(out_rgb).astype(np.uint8)
        recovered[:, 3] = np.round(sa * 255.0).astype(np.uint8)
        recovered[recovered[:, 3] == 0, :3] = 0
        overlay[translucent] = recovered
    return overlay


def write_psd(path, source, image, overlay=None):
    """PSD v1, 8-bit RGB. Store pure Artwork and an independent straight-alpha Lettering layer."""
    width, height = image.width(), image.height()
    if max(width, height) > 30000:
        raise ValueError("PSD 单边不能超过 30000 像素。")
    original, composite = rgba(source), rgba(image)
    if overlay is not None and not overlay.isNull():
        lettering = rgba(overlay)
        lettering[lettering[:, :, 3] == 0, :3] = 0
    else:
        lettering = _recover_overlay(original, composite)
    layers = [(b"Artwork", original), (b"Lettering", lettering)]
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
