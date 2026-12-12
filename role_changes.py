"""Apply explicit role decisions and plan translations only for their outstanding dialogue."""

from translation_context import build_requests, language_key
from translation_jobs import TranslationPlan


def confirm_roles(project, originals, choices):
    """Save a reviewed selection atomically; an omitted ID makes no change."""
    by_id = {b.id: b for b in originals}
    if not choices.keys() <= by_id.keys():
        raise ValueError("角色选择中有不属于本次校对的气泡。")
    changed = []
    with project.transaction():
        for key, before in by_id.items():
            if key not in choices:
                continue
            pair = choices[key]
            if (not isinstance(pair, (tuple, list)) or len(pair) != 2 or
                    any(not isinstance(name, str) for name in pair)):
                raise ValueError("请分别确认该句的说话人与听话人。")
            speaker, listener = (name.strip() for name in pair)
            if (speaker, listener) != (before.speaker, before.listener):
                changed.append(project.change_reviewed_roles(before, speaker, listener))
    return changed


def pending_roles(project, page_id=None):
    return project.pending_role_bubbles(page_id)


def plan_role_translation(project, changed, tier, language):
    """Retryable intersection of the selected corrections, outstanding work and requested language."""
    requested = {b.id: b for b in changed}
    targets = {}
    with project.transaction():
        for bubble in pending_roles(project):
            if bubble.id not in requested:
                continue
            if bubble.translation_state not in ("empty", "machine") or not bubble.source.strip():
                continue
            if bubble.translation.strip() and language_key(bubble.translation_language) != language_key(language):
                continue
            if bubble != requested[bubble.id]:
                raise ValueError("这句待重译对白已经改变，请刷新待译列表。")
            targets[bubble.id] = bubble
        requests = build_requests(project, project.translation_metadata(), list(targets), tier, language,
                                  confirmed_roles=True)
    return TranslationPlan("roles", tier, language.strip(), targets, len(requested) - len(targets), requests)
