"""Candidate sources for proactive companion messages.

The original proactive-care service only looked at emotional episodes. This
module adds three more sources that already exist on the host:

* milestone events from ``notes/纪念日数据库.json`` in the agent workspace;
* new results from the user's interest monitors;
* unresolved work from GitHub project pulse cards;
* the growth/open-loop section of the mobile daily diary.

Selection stays deterministic: gather candidates, drop disabled/deduped/too
recent sources, then rank by priority. The LLM only writes the final wording.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SOURCE_CARE = "care"
SOURCE_MILESTONE = "milestone"
SOURCE_NEWS = "news"
SOURCE_DIARY = "diary"
SOURCE_PROJECT = "project"

_SOURCE_ORDER = {
    SOURCE_PROJECT: 5,
    SOURCE_MILESTONE: 4,
    SOURCE_NEWS: 3,
    SOURCE_CARE: 2,
    SOURCE_DIARY: 1,
}

UTC = timezone.utc

_OFFICIAL_DOMAIN_HINTS = (
    "openai.com",
    "anthropic.com",
    "deepseek.com",
    "googleblog.com",
    "blog.google",
    "github.blog",
    "microsoft.com",
    "meta.com",
    "tencent.com",
    "aliyun.com",
    "volcengine.com",
    "bytedance.com",
)
_SEVERE_TERMS = (
    "紧急",
    "突发",
    "停止服务",
    "下线",
    "故障",
    "漏洞",
    "封禁",
    "召回",
    "截止",
    "最后一天",
    "shutdown",
    "outage",
    "vulnerability",
    "deprecated",
    "deadline",
)
_RELEASE_TERMS = (
    "发布",
    "上线",
    "正式推出",
    "开源",
    "免费",
    "涨价",
    "降价",
    "限时",
    "开放",
    "重大更新",
    "重大升级",
    "收购",
    "融资",
    "release",
    "launch",
    "open source",
    "free tier",
    "price",
    "pricing",
    "acquisition",
)


@dataclass(frozen=True)
class ProactiveSourceConfig:
    care_enabled: bool = True
    milestone_enabled: bool = True
    news_enabled: bool = True
    diary_enabled: bool = True
    project_enabled: bool = True
    milestone_lead_days: int = 7
    news_lookback_hours: int = 72
    diary_lookback_days: int = 3
    care_cooldown_hours: int = 24
    milestone_cooldown_hours: int = 24
    news_cooldown_hours: int = 12
    diary_cooldown_hours: int = 48
    project_cooldown_hours: int = 6

    def enabled(self, source_type: str) -> bool:
        return {
            SOURCE_CARE: self.care_enabled,
            SOURCE_MILESTONE: self.milestone_enabled,
            SOURCE_NEWS: self.news_enabled,
            SOURCE_DIARY: self.diary_enabled,
            SOURCE_PROJECT: self.project_enabled,
        }.get(source_type, False)

    def cooldown_hours(self, source_type: str) -> int:
        return {
            SOURCE_CARE: self.care_cooldown_hours,
            SOURCE_MILESTONE: self.milestone_cooldown_hours,
            SOURCE_NEWS: self.news_cooldown_hours,
            SOURCE_DIARY: self.diary_cooldown_hours,
            SOURCE_PROJECT: self.project_cooldown_hours,
        }.get(source_type, 0)


@dataclass(frozen=True)
class ProactiveCandidate:
    source_type: str
    source_key: str
    title: str
    context: str
    priority: float
    occurred_at: datetime | None = None
    importance: float = 0.0
    urgency: float = 0.0
    evidence: float = 0.0
    urgent: bool = False


def _resolve_timezone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _clip(value: Any, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _parse_mmdd(value: str) -> tuple[int, int] | None:
    text = str(value or "").strip()
    if text.startswith("lunar:"):
        return None
    parts = text.split("-")
    if len(parts) != 2:
        return None
    try:
        month, day = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    return month, day


def _event_date(event: Mapping[str, Any], year: int) -> date | None:
    calendar = str(event.get("calendar") or "solar").strip().lower()
    raw = str(event.get("date") or "").strip()
    if calendar == "lunar" or raw.startswith("lunar:"):
        mapped = event.get("solar_by_year")
        if not isinstance(mapped, Mapping):
            return None
        raw = str(mapped.get(str(year)) or "").strip()
    parsed = _parse_mmdd(raw)
    if parsed is None:
        return None
    month, day = parsed
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _event_anniversary(event: Mapping[str, Any], year: int) -> int | None:
    raw = event.get("year")
    try:
        start = int(raw)
    except (TypeError, ValueError):
        return None
    if start <= 0 or year < start:
        return None
    return year - start


def milestone_candidates(
    raw: str | Mapping[str, Any] | None,
    *,
    now: datetime,
    timezone_name: str,
    default_lead_days: int = 7,
) -> list[ProactiveCandidate]:
    """Return upcoming milestone candidates within their lead window."""
    if not raw:
        return []
    try:
        payload = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(payload, Mapping):
        return []
    events = payload.get("events")
    if not isinstance(events, list):
        return []

    zone = _resolve_timezone(timezone_name)
    today = now.astimezone(zone).date()
    out: list[ProactiveCandidate] = []
    for event in events:
        if not isinstance(event, Mapping):
            continue
        event_id = str(event.get("id") or "").strip()
        if not event_id:
            continue
        event_date = _event_date(event, today.year)
        if event_date is None:
            continue
        try:
            lead_days = int(event.get("lead_days") or default_lead_days)
        except (TypeError, ValueError):
            lead_days = default_lead_days
        lead_days = max(0, min(60, lead_days))
        days_until = (event_date - today).days
        if days_until < 0 or days_until > lead_days:
            continue

        who = _clip(event.get("who"), 40)
        relation = _clip(event.get("relation"), 30)
        kind = _clip(event.get("type"), 30)
        anniversary = _event_anniversary(event, today.year)
        when = (
            "今天"
            if days_until == 0
            else f"{event_date.month}月{event_date.day}日（还有 {days_until} 天）"
        )
        title = f"{who} · {kind} · {when}"
        if anniversary is not None and anniversary > 0:
            title += f" · 第 {anniversary} 次"

        hints: list[str] = []
        for key, label in (
            ("gift_hints", "礼物方向"),
            ("activity_hints", "庆祝/安排"),
            ("notes", "备注"),
        ):
            value = event.get(key)
            if isinstance(value, list):
                value = "；".join(_clip(item, 120) for item in value if str(item).strip())
            if value:
                hints.append(f"{label}: {_clip(value, 320)}")
        context = "\n".join(
            line
            for line in [
                f"人物: {who}" + (f"（{relation}）" if relation else ""),
                f"类型: {kind}",
                f"日期: {event_date.isoformat()}，{when}",
                *hints,
            ]
            if line.strip()
        )
        out.append(
            ProactiveCandidate(
                source_type=SOURCE_MILESTONE,
                source_key=f"milestone:{event_id}:{today.year}",
                title=title,
                context=context,
                priority=100.0 - days_until * 5.0,
                occurred_at=datetime.combine(event_date, datetime.min.time(), tzinfo=zone).astimezone(UTC),
            )
        )
    return out


def diary_candidates(
    digests: Iterable[Any],
    *,
    now: datetime,
    timezone_name: str,
    lookback_days: int = 3,
) -> list[ProactiveCandidate]:
    """Return diary candidates whose ``growth`` or summary is worth following up."""
    zone = _resolve_timezone(timezone_name)
    today = now.astimezone(zone).date()
    cutoff = today - timedelta(days=max(1, lookback_days))
    out: list[ProactiveCandidate] = []
    for record in digests:
        period_key = str(getattr(record, "period_key", "") or "").strip()
        markdown = str(getattr(record, "markdown", "") or "").strip()
        if not period_key or not markdown:
            continue
        try:
            day = date.fromisoformat(period_key[:10])
        except ValueError:
            continue
        if day < cutoff or day > today:
            continue
        try:
            payload = json.loads(markdown)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(payload, Mapping):
            continue
        summary = _clip(payload.get("summary"), 700)
        growth = _clip(payload.get("growth"), 400)
        if not summary and not growth:
            continue
        title = _clip(payload.get("title") or period_key, 80)
        context = "\n".join(
            line
            for line in [
                f"日记日期: {period_key}",
                f"标题: {title}",
                f"当天回顾: {summary}",
                f"候选成长/未闭环: {growth}",
            ]
            if line.strip() and not line.endswith(": ")
        )
        out.append(
            ProactiveCandidate(
                source_type=SOURCE_DIARY,
                source_key=f"diary:{period_key}",
                title=f"{period_key} · {title}",
                context=context,
                priority=40.0 + (day - cutoff).days,
                occurred_at=datetime.combine(day, datetime.min.time(), tzinfo=zone).astimezone(UTC),
            )
        )
    return out


def news_candidates(
    rows: Iterable[Mapping[str, Any]],
    *,
    now: datetime,
    lookback_hours: int = 72,
) -> list[ProactiveCandidate]:
    """Return new interest-monitor results within the lookback window."""
    row_list = list(rows)
    title_terms = [
        _news_title_terms(str(row.get("title") or "")) for row in row_list
    ]
    domains = [_news_domain(str(row.get("url") or "")) for row in row_list]
    cutoff = int(now.timestamp()) - max(1, lookback_hours) * 3600
    out: list[ProactiveCandidate] = []
    seen_urls: set[str] = set()
    for index, row in enumerate(row_list):
        first_seen = int(row.get("first_seen_at") or 0)
        if first_seen < cutoff:
            continue
        url = str(row.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        monitor_id = str(row.get("monitor_id") or "").strip()
        fingerprint = str(row.get("fingerprint") or "").strip()
        if not monitor_id or not fingerprint:
            continue
        title = _clip(row.get("title"), 120)
        excerpt = _clip(row.get("excerpt"), 500)
        query = _clip(row.get("query_text"), 120)
        related_domains = {
            domains[other]
            for other, other_terms in enumerate(title_terms)
            if other != index
            and domains[other]
            and _title_overlap(title_terms[index], other_terms) >= 0.5
        }
        source_domains = {domains[index], *related_domains}
        source_domains.discard("")
        official = any(
            domain == hint or domain.endswith(f".{hint}")
            for domain in source_domains
            for hint in _OFFICIAL_DOMAIN_HINTS
        )
        evidence = min(
            5.0,
            1.0 + (1.25 if official else 0.0) + min(2.0, max(0, len(source_domains) - 1) * 0.75),
        )
        age_hours = max(0.0, (now.timestamp() - first_seen) / 3600.0)
        freshness = (
            2.0
            if age_hours <= 2
            else 1.5
            if age_hours <= 6
            else 1.0
            if age_hours <= 24
            else 0.5
        )
        text = f"{title} {excerpt}".lower()
        severe = any(term in text for term in _SEVERE_TERMS)
        release = any(term in text for term in _RELEASE_TERMS)
        urgency = min(
            10.0,
            freshness * 1.5
            + (2.5 if severe else 0.0)
            + (1.5 if release else 0.0)
            + evidence * 0.3
            + (0.5 if len(source_domains) >= 2 else 0.0),
        )
        importance = min(
            10.0,
            evidence * 1.4
            + (1.0 if release else 0.0)
            + (0.6 if severe else 0.0)
            + freshness * 0.8,
        )
        context = "\n".join(
            line
            for line in [
                f"关注主题: {query}",
                f"标题: {title}",
                f"摘要: {excerpt}",
                f"链接: {url}",
                f"证据强度: {evidence:.1f}/5（{len(source_domains)} 个来源）",
                f"重要度: {importance:.1f}/10",
                f"紧急度: {urgency:.1f}/10",
            ]
            if line.strip()
        )
        out.append(
            ProactiveCandidate(
                source_type=SOURCE_NEWS,
                source_key=f"news:{monitor_id}:{fingerprint}",
                title=title,
                context=context,
                priority=60.0
                + importance
                + urgency
                + min(10.0, (first_seen - cutoff) / 3600.0),
                occurred_at=datetime.fromtimestamp(first_seen, tz=UTC),
                importance=importance,
                urgency=urgency,
                evidence=evidence,
                urgent=urgency >= 5.0 and evidence >= 2.0,
            )
        )
    return out


def project_candidates(
    rows: Iterable[Mapping[str, Any]],
    *,
    now: datetime,
    lookback_hours: int = 24,
) -> list[ProactiveCandidate]:
    """Return recent GitHub project cards that still need review or follow-up."""
    cutoff = int(now.timestamp()) - max(1, lookback_hours) * 3600
    out: list[ProactiveCandidate] = []
    seen: set[str] = set()
    for row in rows:
        card_id = str(row.get("card_id") or "").strip()
        updated_at = int(row.get("updated_at") or 0)
        if not card_id or card_id in seen or updated_at < cutoff:
            continue
        seen.add(card_id)
        title = _clip(row.get("title"), 120)
        summary = _clip(row.get("summary"), 900)
        why_now = _clip(row.get("why_now"), 280)
        action_prompt = _clip(row.get("action_prompt"), 1400)
        if not title or not summary:
            continue
        risk_level = str(row.get("risk_level") or "A2")
        context = "\n".join(
            line
            for line in [
                f"项目卡：{title}",
                f"状态：{summary}",
                f"为什么现在：{why_now}",
                f"建议：{action_prompt}",
                f"风险档位：{risk_level}",
            ]
            if line.strip()
        )
        review_signal = any(
            term in f"{title} {summary}"
            for term in ("等你评审", "评论", "停滞", "未推进", "需要收尾")
        )
        out.append(
            ProactiveCandidate(
                source_type=SOURCE_PROJECT,
                source_key=f"project:{card_id}:{updated_at}",
                title=title,
                context=context,
                priority=82.0 + (6.0 if review_signal else 0.0),
                occurred_at=datetime.fromtimestamp(updated_at, tz=UTC),
            )
        )
    return out


_TITLE_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}")
_TITLE_STOPWORDS = {"the", "and", "for", "with", "new", "ai", "发布", "更新"}


def _news_title_terms(title: str) -> set[str]:
    return {
        token
        for token in _TITLE_TOKEN_RE.findall(title.lower())
        if token not in _TITLE_STOPWORDS and len(token) > 1
    }


def _news_domain(url: str) -> str:
    try:
        from urllib.parse import urlsplit  # noqa: PLC0415

        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _title_overlap(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def select_candidates(
    candidates: Sequence[ProactiveCandidate],
    *,
    config: ProactiveSourceConfig,
    pushed_keys: set[str],
    last_pushed: Mapping[str, int],
    now: datetime,
    limit: int = 2,
    urgent_only: bool = False,
) -> list[ProactiveCandidate]:
    """Filter by enabled/cooldown/dedup and pick the highest-value candidates."""
    now_ts = int(now.timestamp())
    eligible: list[ProactiveCandidate] = []
    for candidate in candidates:
        if not config.enabled(candidate.source_type):
            continue
        if candidate.source_key in pushed_keys:
            continue
        cooldown = config.cooldown_hours(candidate.source_type)
        last = int(last_pushed.get(candidate.source_type) or 0)
        if (
            cooldown > 0
            and last > 0
            and now_ts - last < cooldown * 3600
            and not candidate.urgent
        ):
            continue
        eligible.append(candidate)
    eligible.sort(
        key=lambda item: (
            1 if item.urgent else 0,
            item.urgency,
            item.priority,
            _SOURCE_ORDER.get(item.source_type, 0),
            item.occurred_at.timestamp() if item.occurred_at else 0,
        ),
        reverse=True,
    )
    if not eligible:
        return []
    urgent = [item for item in eligible if item.urgent]
    if urgent:
        return urgent[:1]
    if urgent_only:
        return []
    if eligible[0].source_type == SOURCE_MILESTONE and eligible[0].priority >= 100:
        return eligible[:1]
    return eligible[:limit]


def format_candidates_for_prompt(
    candidates: Sequence[ProactiveCandidate],
    *,
    locale: str = "zh",
) -> str:
    labels = (
        {
            SOURCE_MILESTONE: "里程碑",
            SOURCE_NEWS: "关注新闻",
            SOURCE_CARE: "生活关心",
            SOURCE_DIARY: "日记成长",
            SOURCE_PROJECT: "项目推进",
        }
        if locale == "zh"
        else {
            SOURCE_MILESTONE: "Milestone",
            SOURCE_NEWS: "Tracked news",
            SOURCE_CARE: "Life care",
            SOURCE_DIARY: "Diary growth",
            SOURCE_PROJECT: "Project pulse",
        }
    )
    blocks: list[str] = []
    for index, candidate in enumerate(candidates, 1):
        label = labels.get(candidate.source_type, candidate.source_type)
        score = ""
        if candidate.source_type == SOURCE_NEWS:
            score = (
                f"（紧急度 {candidate.urgency:.1f}/10，"
                f"重要度 {candidate.importance:.1f}/10，"
                f"证据强度 {candidate.evidence:.1f}/5）"
            )
        blocks.append(f"### {index}. [{label}] {candidate.title}{score}\n{candidate.context}")
    return "\n\n".join(blocks)

