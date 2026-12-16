from dataclasses import dataclass, replace
from collections import defaultdict
from datetime import datetime, timezone
from functools import partial
from time import perf_counter

from font_catalog import resolve_model_font
from storage import Bubble
from translation_context import TranslationRequest, build_requests, language_key
from translation_pictures import region_pictures
from translation_provider import complete


TIERS = {"quick": "快翻", "standard": "标准", "fine": "精翻"}
SCOPES = {"selected": "选中对白", "page": "当前页", "chapter": "整章"}


@dataclass
class TranslationPlan:
    scope: str
    tier: str
    language: str
    targets: dict[int, Bubble]
    skipped: int
    requests: list[TranslationRequest]


def plan_translation(project, scope, page_id, selected_id, tier, language, redo=False, *, replace_other_languages=False):
    if scope not in SCOPES:
        raise ValueError("请选择翻译范围。")
    targets = {}
    skipped = 0
    with project.transaction():
        for page in project.pages():
            if scope != "chapter" and page.id != page_id:
                continue
            for bubble in project.bubbles(page.id):
                if scope == "selected" and bubble.id != selected_id:
                    continue
                if not bubble.source.strip() or bubble.translation_state in ("manual", "confirmed"):
                    skipped += 1
                elif bubble.translation.strip() and not redo and not (
                        replace_other_languages and bubble.translation_language and
                        language_key(bubble.translation_language) != language_key(language)):
                    skipped += 1
                else:
                    targets[bubble.id] = bubble
        requests = build_requests(project, project.translation_metadata(), list(targets), tier, language)
    return TranslationPlan(scope, tier, language.strip(), targets, skipped, requests)


def _adopt_emphasis(project, targets, ids, details):
    """Choose sparse new accents without moving any marks outside this transaction."""
    by_page = defaultdict(set)
    for key in ids:
        by_page[targets[key].page_id].add(key)
    chosen = set()
    for page_id, batch in by_page.items():
        lines = project.bubbles(page_id)
        page_size = sum(bool(b.source.strip() or b.translation.strip()) for b in lines)
        capacity = max(1, page_size // 5)
        ranked = defaultdict(list)
        for b in lines:
            if b.id not in batch or b.emphasis_source == "manual":
                capacity -= bool(b.emphasis)
                continue
            lettering = details[b.id]["lettering"]
            if lettering.get("emphasis") and lettering.get("emphasis_cue") in ("correction", "contrast", "urgent"):
                ranked[lettering["emphasis_rank"]].append(b.id)
        # A large page may arrive in batches; leave room for the remaining dialogue.
        capacity = min(capacity, max(1, len(batch) // 5))
        for rank in sorted(ranked):
            candidates = ranked[rank]
            if len(candidates) > capacity:
                # A tie at the limit gives no basis to favor the first speaker.
                break
            chosen.update(candidates)
            capacity -= len(candidates)
    return chosen


def run_translation(project, plan, config, progress, *, desktop_replies=None, started=None, on_reply=None,
                    pictures=False):
    """Save each complete batch independently; a failed batch may be retried from the editor.

    on_reply(batch_size, received, thinking): how far the model's reply to the current batch has come.
    pictures: show the model the page round each batch's lines found outside balloons (see
    TranslationRequest.pictures); a service that cannot take pictures is sent the text alone.
    """
    if not plan.targets:
        raise ValueError("范围内没有可翻译的原文。")
    start = perf_counter() if started is None else started
    record = dict(created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  tier=plan.tier, scope=plan.scope, model=config.model, target_language=plan.language,
                  target_count=len(plan.targets), skipped_count=plan.skipped, completed_count=0,
                  requests=0, input_tokens=0, output_tokens=0, status="success", error="",
                  lettered_count=0, manual_font_count=0, uncovered_font_count=0, source_check_count=0)
    def check_context(request):
        if plan.scope == "roles" and not project.roles_still_pending(request.ids):
            raise ValueError("部分角色校对的待译对白已经处理，请刷新待译列表。")
        current = build_requests(project, project.translation_metadata(), request.ids, plan.tier, plan.language,
                                 confirmed_roles=plan.scope == "roles")
        if current != [request]:
            raise ValueError("工程中的上下文已变化，请重新发起翻译。")
        # The pictures are cut from the page as it is now: only the lines, pages and outlines they
        # were planned (and previewed) with may go out.
        if pictures and desktop_replies is None and current[0].outlines != request.outlines:
            raise ValueError("要附的截图对应的框或页面已经变了，请重新预览后再发送。")

    try:
        for index, request in enumerate(plan.requests, 1):
            with project.transaction():
                check_context(request)
            progress(f"{TIERS[plan.tier]} · 第 {index}/{len(plan.requests)} 批 · {len(request.ids)} 处对白")
            record["requests"] += 1
            try:
                heard = None if on_reply is None else partial(on_reply, len(request.ids))
                shown = region_pictures(project, request.pictures) if pictures and desktop_replies is None else []
                reply = (complete(config, request.messages, request.ids, language=plan.language, on_reply=heard,
                                  **({"pictures": shown} if shown else {}))
                         if desktop_replies is None
                         else desktop_replies[request.ids[0]])
            except Exception as exc:
                for field in ("input_tokens", "output_tokens"):
                    value = getattr(exc, field, None)
                    record[field] = None if value is None or record[field] is None else record[field] + value
                raise
            for field in ("input_tokens", "output_tokens"):
                value = getattr(reply, field)
                record[field] = None if value is None or record[field] is None else record[field] + value
            verified_families = {}
            for key in request.ids:
                if plan.scope == "roles":
                    target = plan.targets[key]
                    for role in ("speaker", "listener"):
                        assigned = getattr(target, role).strip()
                        if reply.details[key][role].strip() != assigned:
                            raise ValueError("模型回复与该句已确认的说话人或听话人不符，请重试。")
                lettering = reply.details[key]["lettering"]
                draft = replace(plan.targets[key], translation=reply.texts[key], translation_language=plan.language,
                                font_bold=lettering["weight"] == "bold")
                verified_families[key] = resolve_model_font(draft, lettering["family"])
            batch_counts = {"lettered_count": 0, "manual_font_count": 0, "uncovered_font_count": 0,
                            "source_check_count": 0}
            with project.transaction():
                check_context(request)
                emphasized = _adopt_emphasis(project, plan.targets, request.ids, reply.details)
                for key in request.ids:
                    bubble = project.set_translation(plan.targets[key], reply.texts[key], "machine", plan.language)
                    details = reply.details[key]
                    # A doubt holds only for machine-read text that still contains the quoted stretch.
                    check = details.get("source_check")
                    if not (check and bubble.source_origin == "ocr" and check["quote"] in bubble.source):
                        check = None
                    batch_counts["source_check_count"] += project.set_source_check(bubble, check)
                    lettering = details["lettering"]
                    base = bubble.font_base_size or bubble.font_size
                    project.set_translation_advice(bubble, details, base_font_size=base)
                    project.set_translation_note(bubble, details.get("pun_note"), details.get("reader_note"))
                    if "emphasis" in lettering or bubble.emphasis:
                        bubble = project.apply_model_emphasis(bubble, lettering["emphasis"] if key in emphasized else ())
                    if bubble.font_source == "manual":
                        batch_counts["manual_font_count"] += 1
                    elif verified_families[key] is None:
                        batch_counts["uncovered_font_count"] += 1
                    else:
                        size = max(1, min(1000, (base * lettering["size_percent"] + 50) // 100))
                        project.apply_model_lettering(bubble, verified_families[key], lettering["weight"] == "bold", size)
                        batch_counts["lettered_count"] += 1
            for field, count in batch_counts.items():
                record[field] += count
            record["completed_count"] += len(request.ids)
    except Exception as exc:
        record["status"] = "partial" if record["completed_count"] else "failed"
        record["error"] = str(exc)
    record["elapsed_ms"] = round((perf_counter() - start) * 1000)
    project.record_translation_run(record)
    return record
