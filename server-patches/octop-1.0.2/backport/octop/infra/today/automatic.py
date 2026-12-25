"""Deterministic Today aggregation for connected read-only sources."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from octop.infra.connectors.crypto import decrypt_credentials
from octop.infra.connectors.gateway.registry import call_gateway_tool
from octop.infra.db.pool import DatabasePool
from octop.infra.db.repos.connectors import ConnectorRepo
from octop.infra.db.repos.secrets import SecretRepo
from octop.infra.today.cron_cards import cron_result_has_new_information, has_cron_card_kind
from octop.infra.today.recommendations import has_usable_news_cron_card
from octop.infra.today.github_work import (
    compute_project_pulse,
    fetch_github_snapshot,
)

logger = logging.getLogger(__name__)

_REFRESH_TTL_SECONDS = 20 * 60
_CONVERSATION_WINDOW_SECONDS = 2 * 24 * 60 * 60
_MAX_CONVERSATIONS = 3
_MAX_MAIL = 8
_MAX_NEWS = 8
_DEFAULT_NEWS_QUERIES = ("AI Agent 工具", "FinOps 云成本", "产品经理 AI")
_LOW_VALUE_MAIL = re.compile(
    r"(newsletter|promotion|promo|marketing|1[- ]for[- ]1|payday|discount|"
    r"sale|coupon|unsubscribe|优惠|促销|限时|折扣|广告)",
    re.IGNORECASE,
)
_LOCKS: dict[tuple[str, int], asyncio.Lock] = {}


@dataclass(frozen=True)
class _Evidence:
    source_type: str
    source_record_id: str
    event_type: str
    occurred_at: int
    privacy_class: str
    title: str | None
    excerpt: str | None = None
    url: str | None = None
    image_url: str | None = None


@dataclass(frozen=True)
class _Card:
    dedupe_key: str
    kind: str
    title: str
    summary: str
    why_now: str
    action_prompt: str
    occurred_at: int
    evidence: tuple[_Evidence, ...]
    risk_level: str = "A2"
    confidence: float = 0.9


@dataclass(frozen=True)
class _SourceResult:
    cards: tuple[_Card, ...]
    loaded: bool


def _compact(value: Any, limit: int = 280) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _timestamp_ms(value: Any, *, fallback: int) -> int:
    try:
        raw = int(value)
    except (TypeError, ValueError):
        return fallback * 1000
    if raw <= 0:
        return fallback * 1000
    return raw if raw > 100_000_000_000 else raw * 1000


def _mail_timestamp(value: Any, *, fallback: int) -> int:
    try:
        parsed = parsedate_to_datetime(str(value or ""))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    except (TypeError, ValueError, OverflowError):
        return fallback


def _card_id(agent_id: str, dedupe_key: str) -> str:
    digest = hashlib.sha256(f"{agent_id}|{dedupe_key}".encode()).hexdigest()[:24]
    return f"today-auto-{digest}"


def _evidence_id(item: _Evidence) -> str:
    identity = "|".join(
        (
            item.source_type,
            item.source_record_id,
            item.event_type,
            item.url or "",
            item.title or "",
            item.image_url or "",
        )
    )
    return hashlib.sha256(identity.encode()).hexdigest()


def _today_key(now: int) -> str:
    return datetime.fromtimestamp(now, tz=timezone.utc).astimezone().date().isoformat()


def _is_fresh(
    existing: dict[str, int],
    *,
    kind: str,
    now: int,
) -> bool:
    updated_at = existing.get(kind)
    return updated_at is not None and now - updated_at < _REFRESH_TTL_SECONDS


def _existing_auto_cards(db: DatabasePool, *, agent_id: str, user_id: int) -> dict[str, int]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT kind, MAX(updated_at) AS updated_at FROM today_cards "
            "WHERE agent_id = ? AND user_id = ? AND dedupe_key LIKE 'auto:%' "
            "GROUP BY kind",
            (agent_id, user_id),
        ).fetchall()
    return {str(row["kind"]): int(row["updated_at"]) for row in rows}


def _message_content(message_json: str) -> str:
    try:
        payload = json.loads(message_json)
    except (TypeError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    if isinstance(data, dict):
        content = data.get("content")
        if isinstance(content, str):
            return _compact(content, 220)
    content = payload.get("content")
    return _compact(content, 220) if isinstance(content, str) else ""


def _conversation_card(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    now: int,
) -> _SourceResult:
    since = now - _CONVERSATION_WINDOW_SECONDS
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT t.thread_id, t.title, t.last_active FROM threads t "
            "WHERE t.agent_id = ? AND t.user_id = ? AND t.last_active >= ? "
            "AND COALESCE(t.session_key, '') NOT LIKE '%cron%' "
            "AND NOT EXISTS ("
            "SELECT 1 FROM today_cards c WHERE c.agent_id = t.agent_id "
            "AND c.user_id = t.user_id AND c.execution_thread_id = t.thread_id"
            ") AND EXISTS ("
            "SELECT 1 FROM thread_messages m "
            "WHERE m.thread_id = t.thread_id AND m.role = 'ai'"
            ") ORDER BY t.last_active DESC LIMIT ?",
            (agent_id, user_id, since, _MAX_CONVERSATIONS * 3),
        ).fetchall()
        evidence: list[_Evidence] = []
        titles: list[str] = []
        last_active = 0
        for row in rows:
            thread_id = str(row["thread_id"])
            message = conn.execute(
                "SELECT message_json FROM thread_messages "
                "WHERE thread_id = ? AND role = 'ai' "
                "ORDER BY created_at DESC, seq DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
            excerpt = _message_content(str(message["message_json"])) if message else ""
            if not cron_result_has_new_information(
                excerpt,
                task_kind="conversation",
            ):
                continue
            title = _compact(row["title"] or "未命名会话", 96)
            titles.append(title)
            last_active = max(last_active, int(row["last_active"]))
            evidence.append(
                _Evidence(
                    source_type="conversation",
                    source_record_id=thread_id,
                    event_type="conversation.context",
                    occurred_at=int(row["last_active"]),
                    privacy_class="private_user_content",
                    title=title,
                    excerpt=excerpt,
                )
            )
            if len(evidence) >= _MAX_CONVERSATIONS:
                break

    if not evidence:
        return _SourceResult(cards=(), loaded=True)

    count = len(evidence)
    card = _Card(
        dedupe_key=f"auto:conversation:{_today_key(now)}",
        kind="conversation",
        title=f"{count} 个会话仍待收尾" if count > 1 else "一个会话仍待收尾",
        summary="最近 2 天有真实对话但还没有明确收尾，优先从最近一轮继续。",
        why_now="这些会话仍未形成明确结论或下一步，继续跟进可以减少上下文散落。",
        action_prompt=(
            "请帮我继续处理这些尚未收尾的会话："
            + "；".join(titles)
            + "。先给出每个会话当前最重要的结论和下一步；写操作前先征得我的确认。"
        ),
        occurred_at=last_active or now,
        evidence=tuple(evidence),
        confidence=0.86,
    )
    return _SourceResult(cards=(card,), loaded=True)


def _connector_credentials(
    db: DatabasePool,
    *,
    user_id: int,
    kind: str,
) -> dict[str, Any] | None:
    repo = ConnectorRepo(db)
    row = repo.get_by_user_kind(user_id, kind)
    if row is None or row.status != "active" or not row.credential_blob:
        return None
    return decrypt_credentials(SecretRepo(db), row.credential_blob)


def _github_token(db: DatabasePool, *, user_id: int) -> str:
    creds = _connector_credentials(db, user_id=user_id, kind="github")
    if creds is not None:
        token = str(creds.get("token") or "").strip()
        if token:
            return token
    return (
        os.environ.get("OCTOP_GITHUB_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
        or ""
    ).strip()


async def _load_github(
    db: DatabasePool,
    *,
    user_id: int,
    now: int,
) -> _SourceResult:
    token = _github_token(db, user_id=user_id)
    if not token:
        return _SourceResult(cards=(), loaded=False)
    try:
        snapshot = await fetch_github_snapshot(token, now=now)
    except Exception:
        logger.warning("Today GitHub refresh failed; preserving other sources")
        return _SourceResult(cards=(), loaded=False)
    if snapshot is None:
        return _SourceResult(cards=(), loaded=False)
    pulse = compute_project_pulse(snapshot, now=now)
    if pulse is None:
        return _SourceResult(cards=(), loaded=True)
    evidence = tuple(
        _Evidence(
            source_type="github",
            source_record_id=item.source_record_id,
            event_type="github.project_activity",
            occurred_at=item.occurred_at,
            privacy_class="private_user_content",
            title=item.title,
            excerpt=item.excerpt,
            url=item.url,
        )
        for item in pulse.evidence
    )
    card = _Card(
        dedupe_key=f"auto:project:{_today_key(now)}",
        kind="project",
        title=pulse.title,
        summary=pulse.summary,
        why_now=pulse.why_now,
        action_prompt=pulse.action_prompt,
        occurred_at=pulse.occurred_at,
        evidence=evidence,
        risk_level="A2",
        confidence=0.9,
    )
    return _SourceResult(cards=(card,), loaded=True)


async def _load_mail(db: DatabasePool, *, user_id: int, now: int) -> _SourceResult:
    creds = _connector_credentials(db, user_id=user_id, kind="qq-mail")
    if creds is None:
        return _SourceResult(cards=(), loaded=False)
    try:
        raw = await asyncio.wait_for(
            asyncio.to_thread(
                call_gateway_tool,
                "qq-mail",
                creds,
                "search_emails",
                {"query": "UNSEEN", "limit": _MAX_MAIL},
            ),
            timeout=12,
        )
        messages = json.loads(raw)
    except Exception:
        logger.warning("Today mail refresh failed; preserving other sources")
        return _SourceResult(cards=(), loaded=False)
    if not isinstance(messages, list):
        return _SourceResult(cards=(), loaded=False)

    evidence: list[_Evidence] = []
    senders: list[str] = []
    subjects: list[str] = []
    newest = 0
    for item in messages[:_MAX_MAIL]:
        if not isinstance(item, dict):
            continue
        sender = _compact(item.get("from") or "未知发件人", 120)
        subject = _compact(item.get("subject") or "（无主题）", 160)
        if _LOW_VALUE_MAIL.search(f"{sender} {subject}"):
            continue
        uid = _compact(item.get("uid") or subject, 200)
        occurred_at = _mail_timestamp(item.get("date"), fallback=now)
        newest = max(newest, occurred_at)
        senders.append(sender)
        subjects.append(subject)
        evidence.append(
            _Evidence(
                source_type="mail",
                source_record_id=uid,
                event_type="mail.unread",
                occurred_at=occurred_at,
                privacy_class="private_user_content",
                title=subject,
                excerpt=sender,
            )
        )
    if not evidence:
        return _SourceResult(cards=(), loaded=True)

    count = len(evidence)
    sender_count = len(dict.fromkeys(senders))
    summary = f"来自 {sender_count} 位发件人；先看：{'；'.join(subjects[:2])}"
    card = _Card(
        dedupe_key=f"auto:mail:{_today_key(now)}",
        kind="mail",
        title=f"{count} 封未读邮件" if count > 1 else "1 封未读邮件",
        summary=_compact(summary, 280),
        why_now="未读邮件中可能包含需要回复、等待结果或今天截止的事项。",
        action_prompt=(
            f"请帮我整理这 {count} 封未读邮件：{'；'.join(subjects)}。"
            "只根据发件人、主题和时间提炼需要回复、需要行动、等待结果和仅供了解的事项；"
            "不要读取或转发无关正文，不要自动回复、发送或删除，任何邮件写操作先征得我的确认。"
        ),
        occurred_at=newest or now,
        evidence=tuple(evidence),
        confidence=0.94,
    )
    return _SourceResult(cards=(card,), loaded=True)


def _news_queries(db: DatabasePool, *, agent_id: str, user_id: int) -> tuple[str, ...]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT query_text FROM interest_monitors "
            "WHERE agent_id = ? AND user_id = ? AND enabled = 1 "
            "ORDER BY updated_at DESC LIMIT 3",
            (agent_id, user_id),
        ).fetchall()
    topics = tuple(
        _compact(row["query_text"], 80)
        for row in rows
        if _compact(row["query_text"])
    )
    return topics or _DEFAULT_NEWS_QUERIES


async def _load_news(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    now: int,
) -> _SourceResult:
    creds = _connector_credentials(db, user_id=user_id, kind="tencent-news")
    if creds is None:
        return _SourceResult(cards=(), loaded=False)
    queries = _news_queries(db, agent_id=agent_id, user_id=user_id)

    async def search(query: str) -> list[dict[str, Any]]:
        try:
            raw = await asyncio.wait_for(
                asyncio.to_thread(
                    call_gateway_tool,
                    "tencent-news",
                    creds,
                    "search_news",
                    {"query": query, "limit": 3},
                ),
                timeout=12,
            )
            payload = json.loads(raw)
            items = payload.get("news_list") if isinstance(payload, dict) else None
            return [item for item in items or [] if isinstance(item, dict)]
        except Exception:
            logger.warning("Today news refresh failed for one topic")
            return []

    groups = await asyncio.gather(*(search(query) for query in queries))
    if not any(groups):
        return _SourceResult(cards=(), loaded=False)

    def news_evidence(item: dict[str, Any]) -> _Evidence | None:
        title = _compact(item.get("title"), 160)
        url = _compact(item.get("url"), 2000)
        if not title or not url.startswith(("http://", "https://")):
            return None
        occurred_at = _timestamp_ms(item.get("timestamp"), fallback=now) // 1000
        source = _compact(item.get("source"), 80)
        abstract = _compact(item.get("abstract"), 260)
        excerpt = _compact(
            f"{source} · {abstract}" if source and abstract else abstract or source,
            280,
        )
        return _Evidence(
            source_type="web_search",
            source_record_id=_compact(item.get("id") or url, 500),
            event_type="news.search_result",
            occurred_at=occurred_at,
            privacy_class="public_web",
            title=title,
            excerpt=excerpt,
            url=url,
            image_url=_compact(item.get("image") or item.get("imageUrl"), 2000),
        )

    highlights: list[tuple[str, _Evidence]] = []
    overflow: list[_Evidence] = []
    seen: set[str] = set()
    for query, items in zip(queries, groups, strict=True):
        has_highlight = False
        for item in items:
            evidence = news_evidence(item)
            if evidence is None:
                continue
            identity = evidence.url or ""
            if identity in seen:
                continue
            seen.add(identity)
            if has_highlight:
                overflow.append(evidence)
            else:
                highlights.append((query, evidence))
                has_highlight = True

    cards: list[_Card] = []
    for query, evidence in highlights:
        title = evidence.title or "关注领域更新"
        url = evidence.url or ""
        cards.append(
            _Card(
                dedupe_key="auto:news:"
                + hashlib.sha256(url.encode()).hexdigest()[:20],
                kind="news",
                title=title,
                summary=evidence.excerpt or "原文已保留。",
                why_now=(
                    f"我把这条挑出来，是因为它落在你关注的「{query}」里，"
                    "而且是本轮搜索结果中最值得先看的一条。"
                ),
                action_prompt=(
                    f"请分析「{title}」这条更新：真正的新变化是什么、"
                    "和我的长期关注方向有什么关系、接下来一周值不值得继续跟进。"
                    f"原文：{url}"
                ),
                occurred_at=evidence.occurred_at or now,
                evidence=(evidence,),
                confidence=0.82,
            )
        )

    digest_evidence = tuple(overflow[: max(0, _MAX_NEWS - len(cards))])
    if digest_evidence:
        titles = "；".join(item.title or "未命名动态" for item in digest_evidence)
        cards.append(
            _Card(
                dedupe_key=f"auto:news:digest:{_today_key(now)}",
                kind="news",
                title=f"另外 {len(digest_evidence)} 条关注动态",
                summary="其余结果已合并到一张卡里，先看共同变化，不必逐条展开。",
                why_now=(
                    "这些结果也和你的关注方向有关，但优先级低于单独挑出的重点，"
                    "合并浏览即可避免 Today 被新闻流淹没。"
                ),
                action_prompt=(
                    "请把这批关注动态合并分析，找出真正共同的变化、重复报道和"
                    f"只需要留意的部分：{titles}。保留各条原文链接，不要逐条写成待办。"
                ),
                occurred_at=max(item.occurred_at or now for item in digest_evidence),
                evidence=digest_evidence,
                confidence=0.76,
            )
        )

    if not cards:
        return _SourceResult(cards=(), loaded=True)
    return _SourceResult(cards=tuple(cards), loaded=True)


def _same_card(conn: Any, row: Any, card: _Card) -> bool:
    evidence_signature = tuple(
        sorted(_evidence_id(item) for item in card.evidence)
    )
    stored_signature = tuple(
        sorted(
            str(item["evidence_id"])
            for item in conn.execute(
                "SELECT evidence_id FROM today_card_evidence "
                "WHERE agent_id = ? AND card_id = ?",
                (row["agent_id"], row["card_id"]),
            ).fetchall()
        )
    )
    return (
        str(row["kind"]) == card.kind
        and str(row["title"]) == card.title
        and str(row["summary"]) == card.summary
        and str(row["why_now"]) == card.why_now
        and str(row["action_prompt"]) == card.action_prompt
        and int(row["occurred_at"]) == card.occurred_at
        and str(row["risk_level"]) == card.risk_level
        and float(row["confidence"]) == card.confidence
        and stored_signature == evidence_signature
    )


def _upsert_card(
    conn: Any,
    *,
    agent_id: str,
    user_id: int,
    now: int,
    card: _Card,
) -> None:
    card_id = _card_id(agent_id, card.dedupe_key)
    existing = conn.execute(
        "SELECT * FROM today_cards WHERE agent_id = ? AND dedupe_key = ?",
        (agent_id, card.dedupe_key),
    ).fetchone()
    if existing is not None and _same_card(conn, existing, card):
        return

    lifecycle = (
        "dismissed"
        if existing is not None and str(existing["lifecycle"]) == "dismissed"
        else "unread"
    )
    if existing is None:
        conn.execute(
            "INSERT INTO today_cards("
            "agent_id, card_id, user_id, dedupe_key, kind, title, summary, why_now, "
            "confidence, lifecycle, occurred_at, snoozed_until, action_prompt, "
            "created_at, updated_at, risk_level"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?)",
            (
                agent_id,
                card_id,
                user_id,
                card.dedupe_key,
                card.kind,
                card.title,
                card.summary,
                card.why_now,
                card.confidence,
                lifecycle,
                card.occurred_at,
                card.action_prompt,
                now,
                now,
                card.risk_level,
            ),
        )
    else:
        conn.execute(
            "UPDATE today_cards SET kind = ?, title = ?, summary = ?, why_now = ?, "
            "confidence = ?, lifecycle = ?, occurred_at = ?, snoozed_until = NULL, "
            "action_prompt = ?, updated_at = ?, risk_level = ? "
            "WHERE agent_id = ? AND card_id = ?",
            (
                card.kind,
                card.title,
                card.summary,
                card.why_now,
                card.confidence,
                lifecycle,
                card.occurred_at,
                card.action_prompt,
                now,
                card.risk_level,
                agent_id,
                card_id,
            ),
        )
        conn.execute(
            "DELETE FROM today_card_evidence WHERE agent_id = ? AND card_id = ?",
            (agent_id, card_id),
        )

    for item in card.evidence:
        conn.execute(
            "INSERT INTO today_card_evidence("
            "agent_id, card_id, evidence_id, source_type, source_record_id, "
            "event_type, occurred_at, privacy_class, url, title, excerpt, "
            "image_url, created_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                agent_id,
                card_id,
                _evidence_id(item),
                item.source_type,
                item.source_record_id,
                item.event_type,
                item.occurred_at,
                item.privacy_class,
                item.url,
                item.title,
                item.excerpt,
                item.image_url,
                now,
            ),
        )


def _dismiss_all_automatic(
    conn: Any,
    *,
    agent_id: str,
    user_id: int,
    kind: str,
    now: int,
) -> None:
    conn.execute(
        "UPDATE today_cards SET lifecycle = 'dismissed', snoozed_until = NULL, updated_at = ? "
        "WHERE agent_id = ? AND user_id = ? AND dedupe_key LIKE ? "
        "AND lifecycle != 'dismissed'",
        (now, agent_id, user_id, f"auto:{kind}:%"),
    )


def _dismiss_previous(
    conn: Any,
    *,
    agent_id: str,
    user_id: int,
    kind: str,
    current_keys: set[str],
    now: int,
) -> None:
    if not current_keys:
        _dismiss_all_automatic(
            conn,
            agent_id=agent_id,
            user_id=user_id,
            kind=kind,
            now=now,
        )
        return
    placeholders = ",".join("?" for _ in current_keys)
    conn.execute(
        "UPDATE today_cards SET lifecycle = 'dismissed', snoozed_until = NULL, updated_at = ? "
        "WHERE agent_id = ? AND user_id = ? AND kind = ? "
        f"AND dedupe_key LIKE ? AND dedupe_key NOT IN ({placeholders}) "
        "AND lifecycle != 'dismissed'",
        (
            now,
            agent_id,
            user_id,
            kind,
            f"auto:{kind}:%",
            *sorted(current_keys),
        ),
    )


async def refresh_automatic_today_cards(
    db: DatabasePool,
    *,
    agent_id: str,
    user_id: int,
    now: int,
) -> None:
    """Refresh connected conversation, mail and news sources without blocking Today."""
    lock = _LOCKS.setdefault((agent_id, user_id), asyncio.Lock())
    async with lock:
        existing = _existing_auto_cards(db, agent_id=agent_id, user_id=user_id)
        mail_owned = has_cron_card_kind(
            db,
            agent_id=agent_id,
            user_id=user_id,
            kind="inbox",
        )
        news_owned = has_usable_news_cron_card(
            db,
            agent_id=agent_id,
            user_id=user_id,
            now=now,
        )
        conversation = _conversation_card(
            db,
            agent_id=agent_id,
            user_id=user_id,
            now=now,
        )
        mail = (
            _SourceResult(cards=(), loaded=False)
            if mail_owned or _is_fresh(existing, kind="mail", now=now)
            else await _load_mail(db, user_id=user_id, now=now)
        )
        news = (
            _SourceResult(cards=(), loaded=False)
            if news_owned or _is_fresh(existing, kind="news", now=now)
            else await _load_news(
                db,
                agent_id=agent_id,
                user_id=user_id,
                now=now,
            )
        )
        project = (
            _SourceResult(cards=(), loaded=False)
            if _is_fresh(existing, kind="project", now=now)
            else await _load_github(db, user_id=user_id, now=now)
        )

        results = {
            "conversation": conversation,
            "mail": mail,
            "news": news,
            "project": project,
        }
        with db.transaction() as conn:
            if mail_owned:
                _dismiss_all_automatic(
                    conn,
                    agent_id=agent_id,
                    user_id=user_id,
                    kind="mail",
                    now=now,
                )
            if news_owned:
                _dismiss_all_automatic(
                    conn,
                    agent_id=agent_id,
                    user_id=user_id,
                    kind="news",
                    now=now,
                )
            for kind, result in results.items():
                if result.cards:
                    for card in result.cards:
                        _upsert_card(
                            conn,
                            agent_id=agent_id,
                            user_id=user_id,
                            now=now,
                            card=card,
                        )
                    _dismiss_previous(
                        conn,
                        agent_id=agent_id,
                        user_id=user_id,
                        kind=kind,
                        current_keys={
                            card.dedupe_key for card in result.cards
                        },
                        now=now,
                    )
                elif result.loaded:
                    _dismiss_previous(
                        conn,
                        agent_id=agent_id,
                        user_id=user_id,
                        kind=kind,
                        current_keys=set(),
                        now=now,
                    )
