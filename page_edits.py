"""Project operations shared by the page editor and its workflow tests."""

from dataclasses import replace

from PySide6.QtCore import QBuffer, QIODevice


def store_prepared_page(project, page_id, prepared, *, expected_version=None):
    image, crop, scale = prepared.image, prepared.crop, prepared.scale
    if image.isNull() or scale < 1 or image.size() != crop.size() * scale:
        raise ValueError("处理后的尺寸与裁边范围不一致。")
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
        raise OSError("处理后的图片未能保存。")

    def transform(points):
        return [((x - crop.x()) * scale, (y - crop.y()) * scale) for x, y in points]

    def inside(points):
        return all(crop.x() <= x <= crop.x() + crop.width() and
                   crop.y() <= y <= crop.y() + crop.height() for x, y in points)

    with project.transaction():
        old_version = project.active_version(page_id)
        if expected_version is not None and old_version != expected_version:
            raise ValueError("页面版本已在其他地方改变，请重新打开裁边与超分。")
        old_scan_status, _ = project.scan_state(page_id, old_version)
        old_regions = project.bubbles(page_id)
        old_effects = project.sound_effects(page_id)
        layer_visible = project.sound_effect_layer_visible(page_id)
        new_version = project.add_version(page_id, bytes(buffer.data()))
        if not layer_visible:
            project.set_sound_effect_layer_visible(page_id, False)
        copied = 0
        bubble_map = {}
        for region in old_regions:
            if not inside(region.points):
                continue
            new = project.add_bubble(page_id, transform(region.points))
            transformed = replace(
                region, id=new.id, version_id=new.version_id, points=new.points,
                font_size=min(1000, region.font_size * scale),
                font_base_size=min(1000, region.font_base_size * scale) if region.font_base_size else None,
                erase_points=transform(region.erase_points) if region.erase_points else None,
                layout_points=transform(region.layout_points) if region.layout_points else None)
            project.update_bubble(transformed, preserve_translation_state=True)
            project.link_bubble_lineage(region.id, transformed.id)
            project.copy_translation_variants(region, transformed)
            project.copy_pending_role(region.id, transformed.id)
            project.copy_source_check(region, transformed)
            if region.gen_mode:
                # Cropping translates a fully enclosed bubble without changing its ink.
                # Upscaling changes the glyph dimensions; keep the source version intact.
                ink = region.generated_ink if scale == 1 else None
                note = ("处理版字号已改变，当前使用本地嵌字。"
                        if scale != 1 and region.gen_mode == "generated" else region.gen_note)
                project.set_generated_lettering(transformed, ink, model=region.gen_model, note=note)
            advice = project.get_translation_advice(region)
            if advice is not None:
                project.set_translation_advice(transformed, advice, base_font_size=min(1000, advice["base_font_size"] * scale))
            bubble_map[region.id] = transformed.id
            copied += 1
        project.copy_review_metadata(bubble_map)
        if copied == 0:
            new_status = "needs_rescan" if (old_scan_status != "unscanned" or scale > 1) else "unscanned"
        elif old_scan_status in ("failed", "cancelled", "needs_rescan"):
            new_status = "needs_rescan"
        else:
            new_status = "done"
        project.set_scan_state(page_id, new_status, version_id=new_version)
        for effect in old_effects:
            if (effect.x + effect.width <= crop.x() or effect.x >= crop.x() + crop.width()
                    or effect.y + effect.height <= crop.y() or effect.y >= crop.y() + crop.height()):
                continue
            # Preserve the entire box of a partially cropped effect. Shrinking the
            # box would reflow its text and change what the crop actually shows.
            project.add_sound_effect(
                page_id, (effect.x - crop.x()) * scale, (effect.y - crop.y()) * scale,
                effect.width * scale, effect.height * scale, text=effect.text,
                font_family=effect.font_family, font_size=min(1000, effect.font_size * scale),
                color=effect.color, visible=effect.visible)
        return copied, len(old_regions) - copied
