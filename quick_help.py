"""Searchable help for the active window. No network or external documentation required."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

# Keep the group in the search index as well as the action and the keystroke.
TOPICS = (
    ("开始", (
        ("导入图片，自动建工程", "Ctrl+I"),
        ("导入文件夹，每章单独保存", "Ctrl+Shift+I"),
        ("继续编辑已保存的工程", "Ctrl+O"),
        ("在首页粘贴截图，或在画布添加一页", "Ctrl+V"),
        ("自动打开翻译设置，发送前需确认", "勾选「自动接续」"),
        ("搜索命令、页码、对白", "Ctrl+K"),
        ("打开本机示例，练习校对与导出", "首页 → 试用示例"),
        ("把键盘焦点移到当前任务按钮", "F6"),
        ("打开这份帮助", "F1 或 ?"),
    )),
    ("画布", (
        ("上一页 / 下一页", "← / → 或 PgUp / PgDn"),
        ("翻页，放大后先滚动到页边", "滚轮"),
        ("缩放画面 / 移动画面", "Ctrl+滚轮 / 拖动"),
        ("整页适应窗口 / 原始大小", "F / Ctrl+1"),
        ("对照翻译前的画面", "按住空格"),
        ("看气泡操作菜单，如拆分、合并", "右键点击气泡"),
        ("补上漏掉的对白框", "按 N，沿气泡拖动"),
        ("选择 / 切割 / 删除模式", "V / C / D"),
        ("退出绘制或操作模式", "Esc"),
        ("复制 / 粘贴对白和样式", "Ctrl+C / Ctrl+V"),
        ("直接复制一份选中的对白", "Ctrl+D"),
        ("撤销 / 重做，识别中请先停止", "Ctrl+Z / Ctrl+Y"),
    )),
    ("校对", (
        ("单句重译会沿用上次设置，可能直接发送", "右侧「重译这句」"),
        ("修改译文，画面随输入更新", "双击气泡或选中后按 Enter"),
        ("在画布上选上句 / 下句", "[ / ]"),
        ("切换到上一句 / 下一句译文", "Alt+↑ / Alt+↓"),
        ("确认这句，跳到下句未定稿的对白", "Ctrl+Enter"),
        ("在输入框复制 / 粘贴文字", "Ctrl+C / Ctrl+V"),
        ("从输入框回到画布", "Esc"),
        ("识别失败，手工核对后继续", "找对白菜单 → 本页已人工核对"),
    )),
    ("导出", (
        ("选格式，图片选 PNG，电子书选 EPUB", "Ctrl+Alt+E"),
        ("快速导出整章图片 / 当前页", "Ctrl+Shift+E / Ctrl+E"),
        ("查找导出结果", "导出菜单 → 打开导出文件夹"),
    )),
    ("其他", (
        ("放大操作提示、原文和译文", "Ctrl+Shift+L"),
        ("切换白昼与夜间", "Ctrl+Shift+T"),
        ("切换控件 / 展开顶部步骤菜单", "Tab 或 Shift+Tab / ↓"),
        ("阅读器翻页 / 切换章节", "← / → 或 Ctrl+← / Ctrl+→"),
        ("在阅读区选择本页对白 / 还原缩放", "Enter / Ctrl+0"),
    )),
)


def normalized(text):
    return "".join(text.lower().split()).replace("＋", "+").replace("control", "ctrl")


class QuickHelp(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("操作指南与快捷键")
        self.resize(720, 570)
        outer = QVBoxLayout(self)
        outer.setSpacing(10)
        outer.setContentsMargins(20, 18, 20, 16)
        current = window.chapter_task() if window.adds_to_current() else None
        heading = QLabel(current.title if current else "第一次用？从一页漫画开始")
        heading.setStyleSheet("font-size: 19px; font-weight: 700;")
        outer.addWidget(heading)
        description = QLabel(current.detail if current else
                             "选择图片或文件夹，工作台会自动保存。没有素材时，点首页的「试用示例」练习改译文和导出。")
        description.setWordWrap(True)
        outer.addWidget(description)
        self.search = QLineEdit()
        self.search.setAccessibleName("搜索操作或快捷键")
        self.search.setPlaceholderText("搜索操作或按键，例如 翻页、复制、Ctrl+V")
        self.search.setClearButtonEnabled(True)
        outer.addWidget(self.search)
        self.rows = QTreeWidget()
        self.rows.setAccessibleName("常用操作与快捷键")
        self.rows.setHeaderLabels(["位置", "要做什么", "怎么操作"])
        self.rows.setRootIsDecorated(False)
        self.rows.setItemsExpandable(False)
        self.rows.setUniformRowHeights(True)
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.rows.setStyleSheet("QTreeWidget::item {padding: 6px 3px;}")
        header = self.rows.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        outer.addWidget(self.rows, 1)
        self.entries = []
        for topic, commands in TOPICS:
            for action, key in commands:
                entry = QTreeWidgetItem(self.rows, [topic, action, key])
                for i, text in enumerate((topic, action, key)):
                    entry.setToolTip(i, text)
                self.entries.append((entry, normalized(topic + action + key)))
        self.empty = QLabel("没找到匹配的操作。试试更短的词，或清空搜索框查看全部。")
        self.empty.setWordWrap(True)
        self.empty.hide()
        outer.addWidget(self.empty)
        footer = QHBoxLayout()
        footer.addWidget(QLabel("按 Esc 关闭帮助，返回刚才的位置。"))
        footer.addStretch()
        close = QPushButton("返回工作台")
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        footer.addWidget(close)
        outer.addLayout(footer)
        self.search.textChanged.connect(self.filter_rows)
        self.search.returnPressed.connect(self.rows.setFocus)
        self.search.setFocus()

    def filter_rows(self, text):
        query = normalized(text)
        first = None
        for item, contents in self.entries:
            visible = query in contents
            item.setHidden(not visible)
            if visible and first is None:
                first = item
        self.empty.setVisible(first is None)
        self.rows.setVisible(first is not None)
        if first is not None:
            self.rows.setCurrentItem(first)
            self.rows.scrollToTop()
