"""Review a bubble's model suggestions before changing its annotations or lettering."""

from dataclasses import replace
from unicodedata import category, name

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QRawFont, QTextLayout
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit, QVBoxLayout,
)

from font_catalog import language_group, resolve_model_font
from lettering_fonts import qt_family, register_fonts
from storage import Bubble


STYLE_NAMES = {"dialogue": "日常对白", "handwritten": "手写体", "serif": "衬线体", "display": "标题体"}
STYLE_FONTS = {
    "zh": {"dialogue": ("Noto Sans CJK SC", "ChillRoundF", "ZCOOL QingKe HuangYou", "Microsoft YaHei"),
           "handwritten": ("LXGW WenKai", "Zhi Mang Xing", "Ma Shan Zheng", "KaiTi"),
           "serif": ("Noto Serif CJK SC", "ZCOOL XiaoWei", "SimSun"),
           "display": ("Smiley Sans", "ZCOOL KuaiLe", "Ma Shan Zheng", "ZCOOL QingKe HuangYou", "SimHei")},
    "zh-tw": {"dialogue": ("Noto Sans CJK TC", "jf-openhuninn-2.1", "Microsoft JhengHei"),
              "handwritten": ("ChenYuluoyan 2.0", "Iansui", "DFKai-SB"),
              "serif": ("Noto Serif CJK TC", "Iansui", "PMingLiU"), "display": ("jf-openhuninn-2.1", "Noto Sans CJK TC")},
    "zh-hk": {"dialogue": ("Noto Sans CJK HK", "Microsoft JhengHei"), "handwritten": ("DFKai-SB",),
              "serif": ("Noto Serif CJK HK",), "display": ("Noto Sans CJK HK",)},
    "ja": {"dialogue": ("Shippori Antique", "Hachi Maru Pop", "Noto Sans CJK JP", "Yu Gothic"),
           "handwritten": ("Yomogi", "Hachi Maru Pop", "Yu Kyokasho"),
           "serif": ("Noto Serif CJK JP", "Yu Mincho"), "display": ("Dela Gothic One", "Noto Sans CJK JP", "Meiryo")},
    "ko": {"dialogue": ("Noto Sans CJK KR", "Jua", "Malgun Gothic"), "handwritten": ("Nanum Pen", "Gungsuh"),
           "serif": ("Noto Serif CJK KR", "Batang"), "display": ("Black Han Sans", "Jua", "Noto Sans CJK KR")},
    "th": {"dialogue": ("Mali", "Leelawadee UI"), "handwritten": ("Mali",),
           "serif": ("Noto Serif Thai",), "display": ("Mali",)},
    "ar": {"dialogue": ("Noto Naskh Arabic", "Segoe UI", "Aref Ruqaa"), "handwritten": ("Aref Ruqaa",),
           "serif": ("Aref Ruqaa",), "display": ("Aref Ruqaa",)},
    "other": {"dialogue": ("Comic Neue", "Balsamiq Sans", "Segoe UI", "Noto Sans", "DejaVu Sans"),
              "handwritten": ("Kalam", "Patrick Hand", "Segoe Print", "Comic Sans MS"),
              "serif": ("Georgia", "Noto Serif", "DejaVu Serif", "Special Elite"),
              "display": ("Bangers", "Creepster", "Special Elite", "Impact", "DejaVu Sans Condensed")},
}


def _font_group(language, text):
    group = language_group(language)
    if group:
        return group if group in STYLE_FONTS else "other"
    scripts = {name(char, "").split(" ", 1)[0] for char in text}
    if scripts & {"HIRAGANA", "KATAKANA"}:
        return "ja"
    if "HANGUL" in scripts:
        return "ko"
    if "THAI" in scripts:
        return "th"
    if "ARABIC" in scripts:
        return "ar"
    return "zh" if "CJK" in scripts else "other"


def _font_choices(bubble, style):
    register_fonts()
    fonts = STYLE_FONTS[_font_group(bubble.translation_language, bubble.translation)]
    installed = set(QFontDatabase.families())
    letters = {ord(char) for char in bubble.translation if category(char)[0] in ("L", "M", "N")
               and not name(char, "").startswith("VARIATION SELECTOR")}
    text = letters | {ord(char) for char in bubble.translation if category(char)[0] in ("P", "S")}
    candidates = [family for family in dict.fromkeys((*fonts[style], *fonts["dialogue"], bubble.font_family))
                  if qt_family(family) in installed]
    # Prefer one font for the whole line. For mixed-script punctuation or emoji,
    # preserve the lettering of the words and let Qt supply the missing symbols.
    complete, with_fallback = [], []
    for family in candidates:
        raw = QRawFont.fromFont(QFont(qt_family(family)))
        if raw.isValid() and all(raw.supportsCharacter(char) for char in letters):
            bucket = complete if all(raw.supportsCharacter(char) for char in text - letters) else with_fallback
            bucket.append(family)
    if complete or with_fallback:
        return complete + with_fallback
    # Ask the same shaping engine used for export which local fonts cover other scripts.
    font = QFont(qt_family(bubble.font_family))
    layout = QTextLayout(bubble.translation, font)
    layout.beginLayout()
    layout.createLine()
    layout.endLayout()
    for run in layout.glyphRuns():
        raw = run.rawFont()
        if raw.isValid() and all(raw.supportsCharacter(char) for char in text):
            return [raw.familyName()]
    return [QFontInfo(font).family()]


def _suggested_family(bubble, style):
    return _font_choices(bubble, style)[0]


class TranslationAdviceDialog(QDialog):
    def __init__(self, parent, bubble: Bubble, advice: dict):
        super().__init__(parent)
        self.bubble = bubble
        self.advice = advice
        self.setWindowTitle("角色与字体建议")
        self.setMinimumWidth(360)
        root = QVBoxLayout(self)
        fields = QFormLayout()
        root.addLayout(fields)
        translated = QPlainTextEdit()
        translated.setPlainText(bubble.translation)
        translated.setReadOnly(True)
        translated.setMaximumHeight(64)
        fields.addRow("当前译文", translated)

        def row(label, value):
            display = QLabel()
            display.setTextFormat(Qt.TextFormat.PlainText)
            display.setWordWrap(True)
            display.setText(value)
            fields.addRow(label, display)

        for key, label in (("speaker", "说话人"), ("listener", "听话人")):
            current = getattr(bubble, key)
            proposed = advice[key]
            value = proposed or "无法判断"
            if current.strip():
                value += "（已标注）" if current == proposed else f"（当前标注为 {current}）"
            row(label, value)
        lettering = advice["lettering"]
        self.family_choice = QComboBox()
        self.bold = lettering["weight"] == "bold"
        percent = lettering["size_percent"]
        self.pixels = max(1, min(1000, (advice["base_font_size"] * percent + 50) // 100))
        row("语气", lettering["tone"])
        row("字体风格", STYLE_NAMES[lettering["style"]])
        choices = _font_choices(bubble, lettering["style"])
        proposed_family = lettering.get("family")
        if proposed_family:
            row("模型所选字体", proposed_family)
            row("选字理由", lettering["font_reason"])
            row("画布当前字体", bubble.font_family)
            usable = resolve_model_font(replace(bubble, font_bold=self.bold), proposed_family)
            if not usable:
                row("字形核验", "所选字体缺少本句正文用字，或字体文件不可用；画布保留当前字体。")
                choices = [item for item in choices if item != proposed_family]
            if bubble.font_source == "manual":
                row("人工排字", "画布保留了已手选的排字；可在下方试排并重新确认。")
            preferred = [bubble.font_family] if not usable or bubble.font_source == "manual" else []
            if usable:
                preferred.append(usable)
            choices = list(dict.fromkeys([*preferred, *choices]))
        self.family_choice.addItems(choices)
        fields.addRow("试排字体", self.family_choice)
        def preview(family):
            font = QFont(qt_family(family))
            font.setBold(self.bold)
            font.setPixelSize(22)
            translated.setFont(font)
        self.family_choice.currentTextChanged.connect(preview)
        preview(self.family_choice.currentText())
        row("字重", "粗体" if self.bold else "常规")
        row("建议字号", f'{self.pixels} 像素（翻译时字号 {advice["base_font_size"]} 像素的 {percent}%）')

        self.roles = QCheckBox("将建议填入空白角色")
        self.roles.setEnabled(any(advice[key] and not getattr(bubble, key).strip()
                                  for key in ("speaker", "listener")))
        self.lettering = QCheckBox("应用字体、字重和字号")
        root.addWidget(self.roles)
        root.addWidget(self.lettering)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        apply = buttons.button(QDialogButtonBox.StandardButton.Ok)
        apply.setText("采纳所选建议")
        apply.setEnabled(False)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("关闭")

        def selection_changed():
            apply.setEnabled(self.roles.isChecked() or self.lettering.isChecked())

        self.roles.toggled.connect(selection_changed)
        self.lettering.toggled.connect(selection_changed)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def edited_bubble(self):
        changes = {}
        if self.roles.isChecked():
            for key in ("speaker", "listener"):
                if not getattr(self.bubble, key).strip() and self.advice[key]:
                    changes[key] = self.advice[key]
        if self.lettering.isChecked():
            changes.update(font_family=self.family_choice.currentText(), font_size=self.pixels,
                           font_bold=self.bold, font_source="manual", font_base_size=None)
        return replace(self.bubble, **changes)


def review_advice(parent, bubble: Bubble, advice: dict) -> Bubble | None:
    dialog = TranslationAdviceDialog(parent, bubble, advice)
    return dialog.edited_bubble() if dialog.exec() == QDialog.DialogCode.Accepted else None
