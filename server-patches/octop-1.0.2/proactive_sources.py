"""Candidate sources for proactive companion messages.

The original proactive-care service only looked at emotional episodes. This
module adds three more sources that already exist on the host:

* milestone events from ``notes/纪念日数据库.json`` in the agent workspace;
* new results from the user's interest monitors;
* the growth/open-loop section of the mobile daily diary.

Selection stays deterministic: gather candidates, drop disabled/deduped/too
recent sources, then rank by priority. The LLM only writes the final wording.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SOURCE_CARE = "care"
SOURCE_MILESTONE = "milestone"
SOURCE_NEWS = "news"
SOURCE_DIARY = "diary"

_SOURCE_ORDER = {
    SOURCE_MILESTONE: 4,
    SOURCE_NEWS: 3,
    SOURCE_CARE: 2,
    SOURCE_DIARY: 1,
}

UTC = timezone.utc


@dataclass(frozen=True)
class ProactiveSourceConfig:
    care_enabled: bool = True
    milestone_enabled: bool = True
    news_enabled: bool = True
    diary_enabled: bool = True
    milestone_lead_days: int = 7
    news_lookback_hours: int = 72
    diary_lookback_days: int = 3
    care_cooldown_hours: int = 24
    milestone_cooldown_hours: int = 24
    news_cooldown_hours: int = 12
    diary_cooldown_hours: int = 48

    def enabled(self, source_type: str) -> bool:
        return {
            SOURCE_CARE: self.care_enabled,
            SOURCE_MILESTONE: self.milestone_enabled,
            SOURCE_NEWS: self.news_enabled,
            SOURCE_DIARY: self.diary_enabled,
        }.get(source_type, False)

    def cooldown_hours(self, source_type: str) -> int:
        return {
            SOURCE_CARE: self.care_cooldown_hours,
            SOURCE_MILESTONE: self.milestone_cooldown_hours,
            SOURCE_NEWS: self.news_cooldown_hours,
            SOURCE_DIARY: self.diary_cooldown_hours,
        }.get(source_type, 0)


@dataclass(frozen=True)
class ProactiveCandidate:
    source_type: str
    source_key: str
    title: str
    context: str
    priority: float
    occurred_at: datetime | None = None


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
    cutoff = int(now.timestamp()) - max(1, lookback_hours) * 3600
    out: list[ProactiveCandidate] = []
    seen_urls: set[str] = set()
    for row in rows:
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
        context = "\n".join(
            line
            for line in [
                f"关注主题: {query}",
                f"标题: {title}",
                f"摘要: {excerpt}",
                f"链接: {url}",
            ]
            if line.strip()
        )
        out.append(
            ProactiveCandidate(
                source_type=SOURCE_NEWS,
                source_key=f"news:{monitor_id}:{fingerprint}",
                title=title,
                context=context,
                priority=60.0 + min(10.0, (first_seen - cutoff) / 3600.0),
                occurred_at=datetime.fromtimestamp(first_seen, tz=UTC),
            )
        )
    return out


def select_candidates(
    candidates: Sequence[ProactiveCandidate],
    *,
    config: ProactiveSourceConfig,
    pushed_keys: set[str],
    last_pushed: Mapping[str, int],
    now: datetime,
    limit: int = 2,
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
        if cooldown > 0 and last > 0 and now_ts - last < cooldown * 3600:
            continue
        eligible.append(candidate)
    eligible.sort(
        key=lambda item: (
            item.priority,
            _SOURCE_ORDER.get(item.source_type, 0),
            item.occurred_at.timestamp() if item.occurred_at else 0,
        ),
        reverse=True,
    )
    if not eligible:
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
        }
        if locale == "zh"
        else {
            SOURCE_MILESTONE: "Milestone",
            SOURCE_NEWS: "Tracked news",
            SOURCE_CARE: "Life care",
            SOURCE_DIARY: "Diary growth",
        }
    )
    blocks: list[str] = []
    for index, candidate in enumerate(candidates, 1):
        label = labels.get(candidate.source_type, candidate.source_type)
        blocks.append(f"### {index}. [{label}] {candidate.title}\n{candidate.context}")
    return "\n\n".join(blocks)

