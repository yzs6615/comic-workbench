"""Subset Noto Serif CJK SC (from the bundled TTC) to the given characters as a WOFF file.

With --common the characters are instead every GB2312 hanzi (6763) plus kana, CJK symbols and
full-width forms: the face that project, chapter and book names fall back to.
"""
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTCollection

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "fonts" / "noto-serif-cjk" / "NotoSerifCJK-Regular.ttc"


def common_text() -> str:
    chars = {chr(c) for c in range(0x20, 0x7F)}
    for hi in range(0xB0, 0xF8):
        for lo in range(0xA1, 0xFF):
            try:
                chars.add(bytes([hi, lo]).decode("gb2312"))
            except UnicodeDecodeError:
                pass
    for start, end in ((0x3000, 0x3040), (0x3040, 0x3100), (0xFF00, 0xFFF0), (0x2010, 0x2070)):
        chars.update(chr(c) for c in range(start, end))
    return "".join(sorted(chars))


def main(chars_file: str, out_file: str, family: str = "CW Serif"):
    text = common_text() if chars_file == "--common" else Path(chars_file).read_text(encoding="utf-8")
    collection = TTCollection(str(SOURCE), lazy=True)
    index = next(i for i, font in enumerate(collection.fonts)
                 if "Noto Serif CJK SC" in font["name"].getDebugName(1))
    options = subset.Options()
    options.flavor = "woff"
    options.layout_features = ["kern", "palt", "vert", "vrt2", "locl"]
    options.name_IDs = [0, 1, 2, 3, 4, 5, 6]
    options.hinting = False
    options.desubroutinize = True
    options.font_number = index
    font = subset.load_font(str(SOURCE), options, lazy=False)
    subsetter = subset.Subsetter(options)
    subsetter.populate(text=text)
    subsetter.subset(font)
    font["name"].setName(family, 1, 3, 1, 0x409)
    subset.save_font(font, out_file, options)
    print(f"{family}: {len(set(text))} characters -> {Path(out_file).stat().st_size // 1024} KB")


if __name__ == "__main__":
    main(*sys.argv[1:4])
