"""Stopping work that runs in the background (找对白, 翻译, 超分) follows one rule.

A stop names the chapter opening it was made in (X-Open-Id) and the run it means (that run's token,
as the page last saw it). It is checked when the stop is carried out, against the run itself, so a
stop that arrives late can neither stop the run of a chapter opened after it nor a newer run of the
same chapter.
"""
from __future__ import annotations

from .core import EXPECTED_OPEN

NO_TOKEN = "请求没有说明要停止哪一轮任务，没有停止。请刷新页面后再试。"
ANOTHER_RUN = "要停止的那一轮已经结束了；现在进行的是新的一轮，没有停止它。"


def may_stop(host, run_open: str | None, run_token, token) -> bool:
    """Whether the run in hand is the one this stop means.

    ``run_open`` is the opening the run was started in (None: nothing is running). Refused (409)
    when the request names no opening or an earlier one, or names another run of this chapter;
    False when the run belongs to a chapter already closed (closing stopped it)."""
    host.check_open(EXPECTED_OPEN.get(), required=True)
    if run_open is None or run_open != host.open_id:
        return False
    if token is None or token == "":
        raise ValueError(NO_TOKEN)
    if token != run_token:
        raise RuntimeError(ANOTHER_RUN)
    return True
