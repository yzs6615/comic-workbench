"""Model-facing font choices and per-line coverage of the distributed font files."""

from functools import lru_cache
from unicodedata import category, name

from fontTools.ttLib import TTCollection, TTFont, TTLibError
from PySide6.QtCore import QLocale

from lettering_fonts import FONT_DIR, FONT_MENU


_GROUPS = {
    "zh": "简体中文", "zh-tw": "繁體中文（臺灣）", "zh-hk": "繁體中文（香港）",
    "ja": "日语", "ko": "韩语", "th": "泰语", "ar": "阿拉伯语", "latin": "西文与手写",
}
_SCRIPTS = {
    "SimplifiedHanScript": "zh", "TraditionalHanScript": "zh-tw", "JapaneseScript": "ja",
    "KoreanScript": "ko", "ThaiScript": "th", "ArabicScript": "ar",
    "LatinScript": "latin", "DevanagariScript": "hi", "CyrillicScript": "cyrl",
}
_LANGUAGE_NAMES = {
    "chinese": "zh", "中文": "zh", "chinese (simplified)": "zh", "mandarin": "zh",
    "日语": "ja", "日語": "ja", "日文": "ja", "日本語": "ja", "japanese": "ja",
    "韩语": "ko", "韓語": "ko", "韩文": "ko", "韓文": "ko", "한국어": "ko", "korean": "ko",
    "泰语": "th", "泰語": "th", "ไทย": "th", "thai": "th",
    "阿拉伯语": "ar", "阿拉伯語": "ar", "العربية": "ar", "arabic": "ar",
    "俄语": "cyrl", "俄語": "cyrl", "russian": "cyrl", "印地语": "hi", "hindi": "hi",
    **dict.fromkeys(("英语", "英語", "english", "法语", "french", "德语", "german", "西班牙语", "spanish",
                     "葡萄牙语", "portuguese", "意大利语", "italian", "印尼语", "越南语", "vietnamese"), "latin"),
}


def language_group(language):
    tag = language.strip().replace("_", "-").casefold()
    if not tag:
        return None
    if tag.endswith(("-hk", "-mo")) or any(x in tag for x in ("香港", "澳門", "澳门", "hong kong", "macao")):
        return "zh-hk"
    if any(x in tag for x in ("繁", "traditional", "hant", "zh-tw", "臺灣", "台湾")):
        return "zh-tw"
    if any(x in tag for x in ("简体", "簡體", "simplified")):
        return "zh"
    if tag in _LANGUAGE_NAMES:
        return _LANGUAGE_NAMES[tag]
    locale = QLocale(tag)
    # Qt's C locale stands for unrecognized free-text input as well as "C".
    if locale.language() != QLocale.Language.C:
        return _SCRIPTS.get(locale.script().name)
    return None


def model_font_catalog(language):
    """Offer all 29 designs once, with regional CJK faces and native-script choices first."""
    group = language_group(language)
    cjk = group if group in ("zh", "zh-tw", "zh-hk", "ja", "ko") else "zh"
    preferred = _GROUPS.get(group, _GROUPS["latin"] if group in ("hi", "cyrl") else _GROUPS[cjk])
    special_first = {"hi": "Kalam", "cyrl": "Balsamiq Sans"}.get(group)
    choices = []
    for region in dict.fromkeys([preferred, *FONT_MENU]):
        for label, family in FONT_MENU[region]:
            if family.startswith(("Noto Sans CJK ", "Noto Serif CJK ")) and region != _GROUPS[cjk]:
                continue
            script = {"Kalam": "天城文、西文", "Balsamiq Sans": "西里尔字母、西文"}.get(family, region)
            choices.append({"family": family, "use": f"{script} · {label.split(' · ')[0]}"})
    if special_first:
        choices.sort(key=lambda item: item["family"] != special_first)
    return choices


def is_allowed_font(family, language=None):
    if not isinstance(family, str):
        return False
    if language is None:
        return any(family == name for entries in FONT_MENU.values() for _, name in entries)
    return any(item["family"] == family for item in model_font_catalog(language))


@lru_cache(maxsize=1)
def _font_faces():
    """Index source faces by stable UI name. Only the sfnt name/weight tables are read."""
    allowed = {family for choices in FONT_MENU.values() for _, family in choices}
    result = {}
    for path in sorted(FONT_DIR.glob("*/*")):
        if path.suffix.lower() not in (".ttf", ".otf", ".ttc"):
            continue
        try:
            with path.open("rb") as stream:
                collection = path.suffix.lower() == ".ttc"
                faces = TTCollection(stream, lazy=True).fonts if collection else [TTFont(stream, lazy=True)]
                for index, font in enumerate(faces):
                    names = font["name"]
                    aliases = {names.getBestFamilyName(), names.getDebugName(1)}
                    bold = font["OS/2"].usWeightClass >= 700
                    for family in allowed.intersection(aliases):
                        result[(family, bold)] = (path, index)
        except (OSError, TTLibError):
            continue
    return result


@lru_cache(maxsize=64)
def _covered_codepoints(path, index):
    with TTFont(path, fontNumber=index, lazy=True) as font:
        return frozenset(codepoint for codepoint, glyph in (font.getBestCmap() or {}).items()
                         if glyph != ".notdef")


def resolve_model_font(bubble, family):
    """Return the exact family only if its distributed face can render the body text.

    A missing native bold uses the regular face, as with Qt's synthesized bold.
    Neither the file index nor cached character maps own Qt or open-file handles.
    """
    if not is_allowed_font(family, bubble.translation_language):
        return None
    faces = _font_faces()
    face = faces.get((family, bubble.font_bold)) or faces.get((family, False))
    if face is None:
        return None
    try:
        covered = _covered_codepoints(*face)
    except (OSError, TTLibError):
        return None
    required = {ord(char) for char in bubble.translation if category(char)[0] in ("L", "M", "N")
                and not name(char, "").startswith("VARIATION SELECTOR")}
    return family if required.issubset(covered) else None
