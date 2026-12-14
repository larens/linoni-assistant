"""Decide when Today should fall back to its own relevant-news recommendations."""

from __future__ import annotations

from typing import Any

_MAX_CRON_NEWS_AGE_SECONDS = 36 * 60 * 60
_CRON_NEWS_NAME_HINTS = ("新闻", "资讯", "信号")
_CRON_NEWS_FAILURE_MARKERS = (
    "执行失败",
    "调用失败",
    "任务执行失败",
    "模型调用失败",
    "超时",
    "未完成",
    "尚未产出",
    "没有拿到",
)
DEFAULT_NEWS_QUERIES = ("AI Agent 工具", "FinOps 云成本", "产品经理 AI")


def cron_news_is_usable(
    summary: str | None,
    *,
    updated_at: int | None,
    now: int,
    max_age_seconds: int = _MAX_CRON_NEWS_AGE_SECONDS,
) -> bool:
    """A cron briefing only owns Today's news section while it is recent and useful."""
    if updated_at is None or now - int(updated_at) > max_age_seconds:
        return False
    text = " ".join(str(summary or "").split())
    if not text:
        return False
    return not any(marker in text for marker in _CRON_NEWS_FAILURE_MARKERS)


def has_usable_news_cron_card(
    db: Any,
    *,
    agent_id: str,
    user_id: int,
    now: int,
) -> bool:
    hints = " OR ".join("j.name LIKE ?" for _ in _CRON_NEWS_NAME_HINTS)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT c.summary, COALESCE(c.occurred_at, c.updated_at) AS run_at "
            "FROM today_cards c "
            "JOIN cron_jobs j ON j.agent_id = c.agent_id AND j.user_id = c.user_id "
            "AND (c.dedupe_key = 'cron:' || j.cron_id "
            "OR c.dedupe_key = 'agent:cron:' || j.cron_id) "
            "WHERE c.agent_id = ? AND c.user_id = ? AND c.kind = 'briefing' "
            "AND j.enabled = 1 AND (" + hints + ") "
            "AND EXISTS (SELECT 1 FROM today_card_evidence e "
            "WHERE e.agent_id = c.agent_id AND e.card_id = c.card_id "
            "AND e.source_type = 'web_search' AND e.url IS NOT NULL AND e.url != '') "
            "ORDER BY run_at DESC LIMIT 1",
            (
                agent_id,
                user_id,
                *(f"%{hint}%" for hint in _CRON_NEWS_NAME_HINTS),
            ),
        ).fetchone()
    if row is None:
        return False
    return cron_news_is_usable(
        str(row["summary"]) if row["summary"] is not None else None,
        updated_at=int(row["run_at"]) if row["run_at"] is not None else None,
        now=now,
    )


__all__ = [
    "DEFAULT_NEWS_QUERIES",
    "cron_news_is_usable",
    "has_usable_news_cron_card",
]
