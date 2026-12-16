"""Run the fourth tier on saved translations, one independently recoverable bubble at a time."""

import re
import unicodedata

from PySide6.QtGui import QImage

from canvas import lettering_reference, normalize_generated_ink
from gen_provider import ImageConfigurationError, ImageRefusal, ImageServiceError, build_ink_prompt, generate_ink
from generated_pixels import png_bytes
from ocr_engine import available_languages, recognize
from translation_context import language_key


def plan_ink(project, scope, page_id, selected_id, text_plan, redo=False):
    targets = []
    for page in project.pages():
        if scope != "chapter" and page.id != page_id:
            continue
        for bubble in project.bubbles(page.id):
            if scope == "selected" and bubble.id != selected_id:
                continue
            if bubble.id not in text_plan.targets:
                if not bubble.translation.strip() or (bubble.translation_language and
                        language_key(bubble.translation_language) != language_key(text_plan.language)):
                    continue
                if bubble.gen_mode == "generated" and not redo:
                    continue
            targets.append(bubble)
    return targets


def _ocr_language(target):
    tag = language_key(target)
    by_tag = {language_key(k): k for k in available_languages()}
    if tag in by_tag:
        return by_tag[tag]
    for candidate, installed in by_tag.items():
        if candidate.startswith(tag + "-"):
            return installed
    return None


def _text_key(text):
    # Windows OCR inserts spaces between Han characters and punctuation.
    text = unicodedata.normalize("NFC", text).strip()
    text = text.translate({i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)})
    text = " ".join(text.split())
    return re.sub(r"(?<=[\u3000-\u9fff]) | (?=[\u3000-\u9fff,.!?;:])", "", text)


def verify_ink(ink, expected, language):
    """Check the normalized, final-sized ink on white paper. Keep meaningful words and punctuation."""
    image = QImage.fromData(ink, "PNG")
    if image.isNull():
        raise ValueError("无法复核生成字层。")
    lines = recognize(image, language)
    if _text_key(" ".join(line.text for line in lines)) != _text_key(expected):
        raise ValueError("生成字稿的识别结果与译文不一致。")


def run_ink(project, targets, text_plan, image_config, progress, *, generate=None, verify=None, prompts=None):
    """prompts: the image prompt confirmed (previewed) for each balloon whose translation this run
    does not make; one asked differently now (the chapter's notes or the line's advice changed since)
    is skipped, never sent unseen."""
    generate = generate or generate_ink
    verify = verify or verify_ink
    counts = dict(generated=0, local=0, skipped=0, errors=[])
    pages = {}
    for original in targets:
        pages.setdefault(original.page_id, []).append(original)
    index = 0
    service_block = ""
    for page_id, originals in pages.items():
        with project.transaction():
            source = QImage.fromData(project.image_bytes(page_id))
            current = {b.id: b for b in project.bubbles(page_id)}
            metadata = project.translation_metadata()
        for original in originals:
            index += 1
            progress(f"生成式嵌字 · {index}/{len(targets)}")
            bubble = current.get(original.id)
            if (bubble is None or bubble.version_id != original.version_id or not bubble.translation.strip()
                    or (bubble != original and original.id not in text_plan.targets)):
                counts["skipped"] += 1
                counts["errors"].append(f"对白 {original.id} 已变化，已跳过。")
                continue
            if original.id in text_plan.targets and (bubble.translation_state != "machine"
                    or language_key(bubble.translation_language) != language_key(text_plan.language)):
                counts["skipped"] += 1
                counts["errors"].append(f"对白 {original.id} 译文已更改，已跳过。")
                continue
            asked = None
            if prompts is not None and original.id not in text_plan.targets:
                with project.transaction():
                    asked = build_ink_prompt(bubble, project.translation_metadata(),
                                             project.get_translation_advice(bubble), target_language=text_plan.language)
                if prompts.get(original.id) != asked:
                    counts["skipped"] += 1
                    counts["errors"].append(f"对白 {original.id} 的图像提示在确认后变了（章节资料或这句的建议改过），已跳过。")
                    continue
            ink = None
            keep_existing_ink = False
            try:
                if service_block:
                    raise ImageConfigurationError(service_block)
                language = _ocr_language(bubble.translation_language or text_plan.language)
                if not language:
                    raise ValueError("本机未安装目标语言的文字识别包。")
                reference = lettering_reference(bubble, source.rect())
                prompt = asked if asked is not None else build_ink_prompt(
                    bubble, metadata, project.get_translation_advice(bubble), target_language=text_plan.language)
                result = generate(image_config, prompt, png_bytes(reference))
                candidate = normalize_generated_ink(result, bubble, source.rect())
                verify(candidate, bubble.translation, language)
                ink = candidate
                note = "生成字稿已核对译文。"
            except ImageRefusal as exc:
                note = f"模型拒绝，已回退本地。{exc}"
            except ImageConfigurationError as exc:
                service_block = str(exc)
                note = f"本次任务暂停图像请求，已回退本地。{service_block}"
                if bubble.gen_mode == "generated" and bubble.generated_ink is not None:
                    keep_existing_ink = True
                    counts["errors"].append(f"对白 {bubble.id} 图像服务配置或额度异常，已保留原生成字层：{service_block}")
            except ImageServiceError as exc:
                note = f"图像服务未完成，已回退本地。{exc}"
                if bubble.gen_mode == "generated" and bubble.generated_ink is not None:
                    keep_existing_ink = True
                    counts["errors"].append(f"对白 {bubble.id} 图像服务失败，已保留原生成字层：{exc}")
            except (ValueError, RuntimeError, OSError) as exc:
                note = f"文字图层未通过检查，已回退本地。{exc}"
            if keep_existing_ink:
                counts["skipped"] += 1
                continue
            try:
                project.set_generated_lettering(bubble, ink, model=image_config.model, note=note)
            except (ValueError, KeyError) as exc:
                counts["skipped"] += 1
                counts["errors"].append(f"对白 {bubble.id} 写入前已变化：{exc}")
                continue
            counts["generated" if ink is not None else "local"] += 1
    return counts
