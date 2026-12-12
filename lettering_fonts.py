"""Fonts distributed with the workbench, registered privately in the Qt process."""

from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QFontDatabase, QGuiApplication


FONT_DIR = Path(__file__).with_name("fonts")
_qt_family_aliases: dict[str, str] = {}


@lru_cache(maxsize=1)
def register_fonts() -> frozenset[str]:
    if QGuiApplication.instance() is None:
        raise RuntimeError("需要先初始化桌面应用才能加载字体。")
    families = set()
    for file in sorted(FONT_DIR.glob("*/*")):
        if file.suffix.lower() in (".ttf", ".ttc", ".otf"):
            handle = QFontDatabase.addApplicationFont(str(file))
            if handle >= 0:
                names = QFontDatabase.applicationFontFamilies(handle)
                families.update(names)
                # Some Qt backends expose only the localized name of this original TTF.
                # Keep the project and the font menu portable across those backends.
                if file.name == "ZCOOLXiaoWei-Regular.ttf" and names and "ZCOOL XiaoWei" not in names:
                    _qt_family_aliases["ZCOOL XiaoWei"] = names[0]
                    families.add("ZCOOL XiaoWei")
    return frozenset(families)


def qt_family(family):
    return _qt_family_aliases.get(family, family)


def project_family(family):
    return next((canonical for canonical, name in _qt_family_aliases.items() if name == family), family)


# Menu labels describe a use case; the stored value is Qt's actual family name.
FONT_MENU = {
    "简体中文": (("日常对白 · 黑体", "Noto Sans CJK SC"), ("旁白 · 宋体", "Noto Serif CJK SC"),
                ("圆润对白 · 寒蝉全圆体", "ChillRoundF"), ("手写 · 霞鹜文楷", "LXGW WenKai"),
                ("强调 · 得意黑", "Smiley Sans"),
                ("俏皮对白 · 站酷快乐体", "ZCOOL KuaiLe"), ("圆角窄字 · 庆科黄油体", "ZCOOL QingKe HuangYou"),
                ("抒情旁白 · 站酷小薇体", "ZCOOL XiaoWei"), ("毛笔题字 · 马善政", "Ma Shan Zheng"),
                ("急写字条 · 志莽行书", "Zhi Mang Xing")),
    "繁體中文（臺灣）": (("日常對白 · 黑體", "Noto Sans CJK TC"), ("旁白 · 宋體", "Noto Serif CJK TC"),
                     ("圓潤對白 · 粉圓", "jf-openhuninn-2.1"), ("鋼筆手寫 · 辰宇落雁體", "ChenYuluoyan 2.0"),
                     ("書信旁白 · 芫荽", "Iansui")),
    "繁體中文（香港）": (("日常對白 · 黑體", "Noto Sans CJK HK"), ("旁白 · 宋體", "Noto Serif CJK HK")),
    "日语": (("漫画对白 · Shippori Antique", "Shippori Antique"), ("黑体", "Noto Sans CJK JP"),
            ("旁白 · 明朝体", "Noto Serif CJK JP"), ("轻声手写 · Yomogi", "Yomogi"),
            ("俏皮圆字 · Hachi Maru Pop", "Hachi Maru Pop"), ("粗重拟声 · Dela Gothic One", "Dela Gothic One")),
    "韩语": (("日常对白 · 黑体", "Noto Sans CJK KR"), ("旁白 · 明朝体", "Noto Serif CJK KR"),
            ("圆润对白 · Jua", "Jua"), ("手写独白 · Nanum Pen", "Nanum Pen"),
            ("爆发喊话 · Black Han Sans", "Black Han Sans")),
    "西文与手写": (("对白 · Comic Neue", "Comic Neue"), ("手写 · Kalam", "Kalam"),
                 ("喊话、拟声 · Bangers", "Bangers"), ("圆笔对白 · Balsamiq Sans", "Balsamiq Sans"),
                 ("随手字条 · Patrick Hand", "Patrick Hand"), ("怪诞标题 · Creepster", "Creepster"),
                 ("打字机旁白 · Special Elite", "Special Elite")),
    "泰语": (("手写对白 · Mali", "Mali"),),
    "阿拉伯语": (("手写书法 · Aref Ruqaa", "Aref Ruqaa"),),
}
