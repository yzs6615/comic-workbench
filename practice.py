"""A local, editable first chapter made from the workbench's own cover illustration."""
from dataclasses import replace
import math

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QPainter

from home_view import BUBBLE_LOW, BUBBLE_TOP, PAGE_H, PAGE_W, PALETTES, _draw_page
from page_import import free_project_path
from storage import Project


def practice_chapter(folder):
    scale = 4
    image = QImage(int(PAGE_W * scale), int(PAGE_H * scale), QImage.Format.Format_RGB32)
    image.fill("white")
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(scale, scale)
        _draw_page(painter, PALETTES["day"], False)
    data = QBuffer()
    data.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(data, "PNG"):
        raise ValueError("练习页生成失败，请重新打开工作台再试。")

    folder.mkdir(parents=True, exist_ok=True)
    path = free_project_path(folder, "初次练习")
    project = Project.create(path)
    try:
        with project.transaction():
            page = project.add_page("出发.png", bytes(data.data()))
            for box, source, target in ((BUBBLE_TOP, "行こうか！", "我们\n走吧！"),
                                        (BUBBLE_LOW, "まだ終わってない", "还没\n结束呢")):
                # Stay just inside the ink stroke, leaving the balloon and tail intact.
                points = [(scale * (box.center().x() + (box.width()/2 - 3) * math.cos(angle)),
                           scale * (box.center().y() + (box.height()/2 - 3) * math.sin(angle)))
                          for angle in (i * math.tau / 16 for i in range(16))]
                b = project.add_bubble(page.id, points)
                project.update_bubble(replace(b, source=source, translation=target, font_size=62,
                                              translation_language="zh-Hans", translation_state="machine"),
                                      preserve_translation_state=True)
            project.mark_scanned(page.id)
    except BaseException:
        project.close()
        path.unlink(missing_ok=True)
        raise
    return project
