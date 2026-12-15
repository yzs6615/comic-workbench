"""Correct previously saved dialogue groups in a single project transaction."""

from dataclasses import replace
from math import isfinite

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel, QPushButton, QVBoxLayout,
)

from canvas import ComicCanvas
from ocr_review import path_area, polygon_path


def _validate_part(region, parts, points):
    if len(points) < 3 or not all(isfinite(x) and isfinite(y) for x, y in points):
        raise ValueError("请重新沿有效的对白边缘圈选。")
    path = polygon_path(points)
    if path_area(path.intersected(polygon_path(region.points))) <= 0:
        raise ValueError("新区域需要包含原对白的一部分，请重新圈选。")
    if any(path_area(path.intersected(polygon_path(other))) > 0 for other in parts):
        raise ValueError("两个新区域的内部不能重叠，请重新圈选。")


def _merged_outline(first, second):
    union = polygon_path(first).united(polygon_path(second)).simplified()
    contours = union.toSubpathPolygons()
    if len(contours) == 1:
        points = [(p.x(), p.y()) for p in contours[0]]
        if points and points[0] == points[-1]:
            points.pop()
        if len(points) >= 3 and len(set(points)) == len(points) and path_area(union) > 0:
            return points
    raise ValueError("只能合并重叠或共享边缘的区域，且合并后须为没有空洞的连续轮廓。")


def _merged_bubble(first, second):
    if first.id == second.id or (first.page_id, first.version_id) != (second.page_id, second.version_id):
        raise ValueError("请选择同一页面版本中的另一条对白。")
    for key, label in (("speaker", "说话人"), ("listener", "听话人")):
        a, b = getattr(first, key), getattr(second, key)
        if a.strip() and b.strip() and a.strip() != b.strip():
            raise ValueError(f"两条对白的{label}不同，请先核对角色再合并。")

    def combined(key):
        values = (getattr(first, key), getattr(second, key))
        return "\n".join(v for v in values if v.strip())

    sources = [b.source_origin for b in (first, second) if b.source.strip()]
    translated = [b for b in (first, second) if b.translation.strip()]
    languages = {b.translation_language for b in translated if b.translation_language}
    if len(languages) > 1:
        raise ValueError("两段译文的目标语言不同，请先核对后再合并。")
    states = {b.translation_state for b in translated}
    if not translated:
        merged_state = "empty"
    elif len(states) == 1:
        merged_state = states.pop()
    else:
        # A mixture containing an edited or approved line must stay protected.
        merged_state = "manual"
    ranges = []
    offset = 0
    for part in translated:
        ranges.extend((start + offset, end + offset) for start, end in part.emphasis)
        offset += len(part.translation) + 1
    sources_of_emphasis = {part.emphasis_source for part in translated}
    emphasis_source = next((s for s in ("manual", "model") if s in sources_of_emphasis), "default")
    return replace(
        first, points=_merged_outline(first.points, second.points),
        source=combined("source"), translation=combined("translation"),
        speaker=first.speaker if first.speaker.strip() else second.speaker,
        listener=first.listener if first.listener.strip() else second.listener,
        source_origin="ocr" if sources and all(v == "ocr" for v in sources) else "manual",
        translation_state=merged_state,
        emphasis=tuple(ranges), emphasis_source=emphasis_source,
        translation_language=next(iter(languages)) if languages and all(b.translation_language for b in translated) else "",
        erase_points=None, layout_points=None,
    )


def _current_regions(project, primary):
    current = {b.id: b for b in project.bubbles(primary.page_id)}
    if current.get(primary.id) != primary:
        raise ValueError("页面版本或所选对白已变更，请重新打开页面后再试。")
    return current


def split_region_with_undo(project, region, parts):
    """Split one dialogue region into two and return (primary_id, undo_entry)."""
    if len(parts) != 2:
        raise ValueError("拆分需要两个新的对白区域。")
    with project.transaction():
        current = _current_regions(project, region)
        order = list(current)
        _validate_part(region, [], parts[0])
        _validate_part(region, parts[:1], parts[1])
        version = project.active_version(region.page_id)
        before_snapshot = project.snapshot_regions(region.page_id, [region.id], version_id=version)
        project.update_bubble(replace(region, points=parts[0], erase_points=None, layout_points=None))
        second = project.add_bubble(region.page_id, parts[1], writing=region.writing)
        project.set_shape_manual(second.id, True)
        if region.gen_mode:
            project.set_generated_lettering(second, None, model=region.gen_model, note="拆分后使用本地嵌字。")
        new_order = list(order)
        new_order.insert(new_order.index(region.id) + 1, second.id)
        project.set_reading_order(region.page_id, new_order)
        after_ids = [region.id, second.id]
        after_snapshot = project.snapshot_regions(region.page_id, after_ids, version_id=version)
        undo_entry = {
            "kind": "group_edit",
            "page": region.page_id,
            "version": version,
            "label": "拆分对白",
            "before_snapshot": before_snapshot,
            "before_order": order,
            "before_selected": region.id,
            "after_ids": after_ids,
            "after_snapshot": after_snapshot,
            "after_order": new_order,
            "after_selected": region.id,
        }
    return region.id, undo_entry


def split_region(project, region, parts):
    return split_region_with_undo(project, region, parts)[0]


def merge_regions_with_undo(project, region, other_id):
    """Merge two dialogue regions into one and return (primary_id, undo_entry)."""
    with project.transaction():
        current = _current_regions(project, region)
        if other_id not in current:
            raise ValueError("第二条对白已改变或不在当前页面版本，请重新选择。")
        other = current[other_id]
        order = list(current)
        version = project.active_version(region.page_id)
        before_snapshot = project.snapshot_regions(region.page_id, [region.id, other.id], version_id=version)
        merged = _merged_bubble(region, other)
        project.merge_variant_texts(region, other, merged, _merged_bubble)
        project.set_shape_manual(region.id, True)
        if region.gen_mode or other.gen_mode:
            project.set_generated_lettering(merged, None, model=region.gen_model or other.gen_model,
                                            note="合并后使用本地嵌字。")
        project.delete_bubble(other_id)
        new_order = [b.id for b in project.bubbles(region.page_id)]
        after_snapshot = project.snapshot_regions(region.page_id, [region.id], version_id=version)
        undo_entry = {
            "kind": "group_edit",
            "page": region.page_id,
            "version": version,
            "label": "合并对白",
            "before_snapshot": before_snapshot,
            "before_order": order,
            "before_selected": region.id,
            "after_ids": [region.id],
            "after_snapshot": after_snapshot,
            "after_order": new_order,
            "after_selected": region.id,
        }
    return region.id, undo_entry


def merge_regions(project, region, other_id):
    return merge_regions_with_undo(project, region, other_id)[0]


def _dialog(parent, title, image, regions, description):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.resize(820, 640)
    layout = QVBoxLayout(dialog)
    note = QLabel(description)
    note.setWordWrap(True)
    layout.addWidget(note)
    canvas = ComicCanvas()
    canvas.set_page(image, [replace(r, translation="") for r in regions])
    layout.addWidget(canvas, 1)
    status = QLabel()
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    confirm = buttons.button(QDialogButtonBox.StandardButton.Ok)
    confirm.setText(title)
    confirm.setEnabled(False)
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog, canvas, status, confirm


def split_dialog(parent, image, region):
    dialog, canvas, status, confirm = _dialog(
        parent, "拆分对白", image, [region],
        "依次圈出两条对白。第一条继承原文、译文和角色，第二条留空。新轮廓将用于消字和文字排版。",
    )
    restart = QPushButton("重新圈选")
    dialog.layout().insertWidget(3, restart)
    parts = []

    def refresh():
        outlines = [replace(region, translation="")]
        for idx, points in enumerate(parts, 1):
            outlines.append(replace(region, translation="", id=-idx, points=points))
        canvas.set_bubbles(outlines)
        canvas.select_bubble(-len(parts) if parts else region.id)
        status.setText(("请按住鼠标圈选第一条对白。", "请圈选第二条对白。", "两个区域已圈好，可以确认拆分。")[len(parts)])
        confirm.setEnabled(len(parts) == 2)
        canvas.set_draw_mode(len(parts) < 2)

    def add_part(points):
        try:
            _validate_part(region, parts, points)
        except ValueError as exc:
            status.setText(str(exc))
            canvas.set_draw_mode(True)
            return
        parts.append(points)
        refresh()

    def reset():
        parts.clear()
        refresh()

    restart.clicked.connect(reset)
    canvas.regionCreated.connect(add_part)
    canvas.drawCancelled.connect(refresh)
    refresh()
    try:
        return parts if dialog.exec() == QDialog.DialogCode.Accepted and len(parts) == 2 else None
    finally:
        dialog.deleteLater()


def merge_dialog(parent, image, region, other_regions):
    options = [r for r in other_regions if r.id != region.id and
               (r.page_id, r.version_id) == (region.page_id, region.version_id)]
    dialog, canvas, status, confirm = _dialog(
        parent, "合并对白", image, [region, *options],
        "选择要接在当前对白之后的区域。两段原文与译文按此顺序换行拼接，沿用当前对白的字体，消字与排版改用合并轮廓。",
    )
    combo = QComboBox()
    combo.addItem("请选择另一条对白", None)
    for other in options:
        snippet = " ".join((other.source or other.translation or "空白对白").split())
        combo.addItem(f"区域 {other.id}　{snippet[:40]}", other.id)
    dialog.layout().insertWidget(1, combo)
    by_id = {r.id: r for r in options}

    def preview():
        other = by_id.get(combo.currentData())
        canvas.select_bubble(other.id if other else region.id)
        confirm.setEnabled(False)
        if other is None:
            status.setText("可点击图上的区域，也可从列表选择。" if options else "本页没有其他可合并的区域。")
            return
        try:
            _merged_bubble(region, other)
        except ValueError as exc:
            status.setText(str(exc))
            return
        status.setText("可合并，原图中两区域以外的部分会保留。")
        confirm.setEnabled(True)

    def select(region_id):
        combo.setCurrentIndex(max(0, combo.findData(region_id)))

    combo.currentIndexChanged.connect(preview)
    canvas.regionSelected.connect(select)
    preview()
    try:
        return combo.currentData() if dialog.exec() == QDialog.DialogCode.Accepted and confirm.isEnabled() else None
    finally:
        dialog.deleteLater()
