"""Exact-word emphasis uses half-open Python indices in the saved translation."""

from unicodedata import category

from PySide6.QtCore import QTextBoundaryFinder


def qt_offset(text, index):
    """Convert a Python character boundary to a Qt UTF-16 position."""
    if type(index) is not int or not 0 <= index <= len(text):
        raise ValueError("选区超出译文范围。")
    return len(text[:index].encode("utf-16-le")) // 2


def python_offset(text, qt_index):
    """Convert a Qt UTF-16 position, rejecting a split surrogate pair."""
    encoded = text.encode("utf-16-le")
    if type(qt_index) is not int or not 0 <= qt_index <= len(encoded) // 2:
        raise ValueError("选区超出译文范围。")
    try:
        return len(encoded[:qt_index * 2].decode("utf-16-le"))
    except UnicodeDecodeError:
        raise ValueError("选区切开了一个字符。") from None


def validate_ranges(text, ranges):
    """Return sorted, disjoint ranges bounded by complete grapheme clusters."""
    if not isinstance(ranges, (list, tuple)):
        raise ValueError("强调选区须为列表。")
    if not ranges:
        return ()
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    selected = []
    for pair in ranges:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("每个强调选区需要起点和终点。")
        start, end = pair
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
            raise ValueError("强调选区超出译文范围或为空。")
        if not text[start:end].strip():
            raise ValueError("强调选区不能只有空白。")
        for index in (start, end):
            finder.setPosition(qt_offset(text, index))
            if not finder.isAtBoundary():
                raise ValueError("请保留完整字符，包括组合音标和表情符号。")
        selected.append((start, end))
    selected.sort()
    if any(previous[1] > current[0] for previous, current in zip(selected, selected[1:])):
        raise ValueError("强调选区不能重叠。")
    return tuple(selected)


def model_ranges(text, entries):
    """Locate the numbered literal occurrences in the final, trimmed translation."""
    if not isinstance(entries, list):
        raise ValueError("emphasis 须为列表；没有重音时填 []。")
    spans = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("每个强调词需要 quote 和 occurrence。")
        quote, occurrence = entry.get("quote"), entry.get("occurrence")
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError("quote 须逐字复制译文中要强调的词。")
        if not _has_content(quote):
            raise ValueError("quote 需要包含要强调的词，不能只有标点或空白。")
        if type(occurrence) is not int or not 1 <= occurrence <= len(text):
            raise ValueError("occurrence 须填写该词在译文里从 1 开始的出现序号。")
        position = -1
        for _ in range(occurrence):
            position = text.find(quote, position + 1)
            if position < 0:
                raise ValueError(f"译文中找不到“{quote}”第 {occurrence} 次出现的位置，请核对 quote 和 occurrence。")
        spans.append((position, position + len(quote)))
    spans = validate_ranges(text, spans)
    if spans:
        # Excluding only punctuation and spaces would still bold the entire utterance.
        previous_end = 0
        for start, end in (*spans, (len(text), len(text))):
            if _has_content(text[previous_end:start]):
                return spans
            previous_end = end
        raise ValueError("请选择句内重音词；整句只有这一个词时请填 []。")
    return spans


def _has_content(text):
    return any(not c.isspace() and not category(c).startswith("P") for c in text)
