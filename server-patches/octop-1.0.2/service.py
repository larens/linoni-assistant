"""ProactiveCompanionService — multi-source proactive messages.

The scheduler still decides *when* to run. This service decides *what* is
worth saying by combining four signals that already live on the host:

* recent life episodes (the original care source);
* upcoming milestones from ``notes/纪念日数据库.json``;
* new results from the user's interest monitors;
* growth / open loops from the mobile daily diary.

Candidates are deduplicated in ``proactive_push_log`` and filtered by
per-source cooldowns. The LLM only writes the final wording.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from octop.i18n.loader import tr as i18n_tr
from octop.infra.db.repos.threads import ThreadRow
from octop.infra.gateway.threads import ThreadRegistry
from octop.infra.history.projection import message_inputs
from octop.infra.proactive.picker import EpisodePicker
from octop.infra.proactive.sources import (
    SOURCE_CARE,
    SOURCE_FOLLOWUP,
    SOURCE_NEWS,
    ProactiveCandidate,
    ProactiveSourceConfig,
    conversation_followup_candidates,
    diary_candidates,
    format_candidates_for_prompt,
    milestone_candidates,
    news_candidates,
    project_candidates,
    select_candidates,
    select_timely_news,
)
from octop.infra.utils.llm_text import ainvoke_text
from octop.infra.utils.locale import normalize_locale
from octop.infra.utils.ulid import new_ulid

if TYPE_CHECKING:
    from octop.infra.agents.manager import AgentManager
    from octop.infra.db.repos.care_push import CarePushRepo
    from octop.infra.db.repos.thread_messages import ThreadMessageRepo
    from octop.infra.gateway.gateway import Gateway

logger = logging.getLogger(__name__)

_MAX_MESSAGE_LEN = 320
_DEFAULT_WINDOW_DAYS = 7
_FALLBACK_WINDOW_DAYS = 30

_NEWS_BRIEFING_INSTRUCTION = {
    "zh": (
        "\n\n---\n\n这次是一条兴趣简报，直接发到主会话里和用户聊起来：\n"
        "- 把素材中同一主题的 1–3 条变化合成一段自然的话，控制在 120–180 字，不要分点、不要标题。\n"
        "- 标记为高紧急时：第一句直接给结论和影响，再说为什么现在值得知道。\n"
        "- 普通变化：像朋友分享一个具体观察，说明为什么想起对方，结尾用一个轻松的问题邀请回应。\n"
        "- 最多保留一条最相关的原文链接，不要罗列所有链接。\n"
        "- 不要复述完整简报，不要提“系统/候选/数据库”，不要编造素材外的事实。\n"
        "- 如果素材不值得开口，只输出 [SKIP]。"
    ),
    "en": (
        "\n\n---\n\nThis is an interest briefing meant to start a short conversation in the main chat:\n"
        "- Combine 1–3 related changes on the same topic into one natural message of 60–110 words. "
        "No bullets or headings.\n"
        "- If marked urgent: lead with the conclusion and impact, then say why it matters now.\n"
        "- For ordinary updates: share one concrete observation, say why you thought of the user, "
        "and close with one light question.\n"
        "- Keep at most one relevant source URL.\n"
        "- Do not recap the whole briefing, mention system/candidates/database, or invent facts.\n"
        "- If nothing is worth starting a conversation about, output only [SKIP]."
    ),
}

_FOLLOWUP_INSTRUCTION = {
    "zh": (
        "\n\n---\n\n这次是“近期对话跟进”，不是新闻简报：\n"
        "- 从最近对话里只挑一个仍然未闭环、值得现在跟进的具体事项。"
        "优先明确承诺、等待用户回复、授权/确认、后续步骤或近期计划。\n"
        "- 用 50–120 字自然地说清楚“刚才聊到哪、现在为什么来问一句”，只问一个具体问题。\n"
        "- 不要为了互动硬找话题；如果事情已经完成、对话已经闭环，或没有具体事项，只输出 [SKIP]。\n"
        "- 不要提“系统/候选/日志”，不要泄露无关的私人内容，不要编造对话里没有的事实。"
    ),
    "en": (
        "\n\n---\n\nThis is a recent-conversation follow-up, not a news briefing:\n"
        "- Pick only one concrete open loop that is still worth following up now: "
        "a commitment, a pending reply, authorization/confirmation, next step, or near-term plan.\n"
        "- In 25–60 words, naturally recall where the conversation stopped and ask one specific question.\n"
        "- Do not force small talk. If the matter is complete or there is no concrete open loop, "
        "output only [SKIP].\n"
        "- Never mention system/candidates/logs, expose unrelated private details, or invent facts."
    ),
}


@dataclass(frozen=True)
class _DeliveredCare:
    thread_id: str
    message_id: str


def _today_in_timezone(now: datetime, timezone_name: str, *, locale: str) -> str:
    try:
        local = now.astimezone(ZoneInfo(timezone_name))
    except Exception:
        local = now.astimezone()
    if locale == "zh":
        return local.strftime("%Y-%m-%d")
    return local.strftime("%B %d, %Y")


def _format_episodes_for_prompt(episodes: list[Any]) -> str:
    lines: list[str] = []
    for index, episode in enumerate(episodes, 1):
        occurred = (
            episode.occurred_at.strftime("%Y-%m-%d")
            if episode.occurred_at
            else "unknown date"
        )
        people = ", ".join(episode.people) if episode.people else ""
        people_note = f"（涉及：{people}）" if people else ""
        lines.append(
            f"{index}. [{occurred}] {episode.summary}{people_note}\n"
            f"   原话：{episode.verbatim_quote}\n"
            f"   情绪：{episode.emotion}（强度 {episode.intensity}/5）"
        )
    return "\n\n".join(lines)


def _source_config(config: Any) -> ProactiveSourceConfig:
    return ProactiveSourceConfig(
        care_enabled=bool(getattr(config, "care_enabled", True)),
        milestone_enabled=bool(getattr(config, "milestone_enabled", True)),
        news_enabled=bool(getattr(config, "news_enabled", True)),
        diary_enabled=bool(getattr(config, "diary_enabled", True)),
        project_enabled=bool(getattr(config, "project_enabled", True)),
        milestone_lead_days=int(getattr(config, "milestone_lead_days", 7) or 7),
        news_lookback_hours=int(getattr(config, "news_lookback_hours", 72) or 72),
        diary_lookback_days=int(getattr(config, "diary_lookback_days", 3) or 3),
        care_cooldown_hours=int(getattr(config, "care_cooldown_hours", 24) or 24),
        milestone_cooldown_hours=int(
            getattr(config, "milestone_cooldown_hours", 24) or 24
        ),
        news_cooldown_hours=int(getattr(config, "news_cooldown_hours", 4) or 4),
        diary_cooldown_hours=int(getattr(config, "diary_cooldown_hours", 48) or 48),
        project_cooldown_hours=int(
            getattr(config, "project_cooldown_hours", 6) or 6
        ),
    )


class ProactiveCareService:
    """Build and push one proactive message per scheduler tick."""

    def __init__(
        self,
        *,
        gateway: Gateway,
        care_push_repo: CarePushRepo,
        agent_manager: AgentManager,
        thread_message_repo: ThreadMessageRepo | None = None,
        timezone: str = "Asia/Shanghai",
        budget_gate: Any | None = None,
        usage_repo: Any | None = None,
    ) -> None:
        self._gateway = gateway
        self._care_push_repo = care_push_repo
        self._agent_manager = agent_manager
        self._thread_message_repo = thread_message_repo
        self._timezone = timezone or "Asia/Shanghai"
        self._budget_gate = budget_gate
        self._usage_repo = usage_repo
        self._picker = EpisodePicker(
            top_k=3,
            window_days=_DEFAULT_WINDOW_DAYS,
            fallback_days=_FALLBACK_WINDOW_DAYS,
        )

    def replace_care_push_repo(
        self,
        care_push_repo: CarePushRepo,
        thread_message_repo: ThreadMessageRepo | None = None,
    ) -> None:
        self._care_push_repo = care_push_repo
        if thread_message_repo is not None:
            self._thread_message_repo = thread_message_repo

    async def _bind_latest_thread(self, session_key: str) -> None:
        registry = self._gateway.thread_registry
        latest = registry.latest_active_thread(session_key=session_key)
        if not isinstance(latest, ThreadRow):
            return
        if registry.get_bound_thread_id(session_key) == latest.thread_id:
            return
        session = registry.get_session(session_key)
        if session is None:
            return
        await registry.rebind(
            session_key=session_key,
            thread_id=latest.thread_id,
            agent_id=session.agent_id,
            acting_user_id=session.user_id,
        )

    def _project_best_effort(self, thread_id: str, appended: list[Any]) -> None:
        if self._thread_message_repo is None or not appended:
            return
        try:
            self._thread_message_repo.append_if_ready(
                thread_id,
                message_inputs(appended, dedupe_missing_ids=True),
            )
        except Exception:
            logger.warning(
                "ProactiveCareService: failed to append history projection thread=%s",
                thread_id,
                exc_info=True,
            )

    async def _notify_best_effort(
        self,
        session: Any,
        agent_id: str,
        text: str,
    ) -> None:
        if session.channel_type != ThreadRegistry.CHANNEL_DASHBOARD:
            return
        try:
            await self._gateway.notify_dashboard_push(session, agent_id, text)
        except Exception:
            logger.warning(
                "ProactiveCareService: failed to send dashboard notification thread=%s",
                session.thread_id,
                exc_info=True,
            )

    async def _deliver(
        self,
        agent_id: str,
        session_key: str,
        care_text: str,
        *,
        can_send: Callable[[], bool] | None = None,
    ) -> _DeliveredCare | None:
        delivered: _DeliveredCare | None = None

        async def _locked() -> None:
            nonlocal delivered
            if can_send is not None and not can_send():
                logger.info(
                    "ProactiveCareService: user activity changed before locked delivery, "
                    "discarding agent=%s",
                    agent_id,
                )
                return
            await self._bind_latest_thread(session_key)
            session = self._gateway.require_session(agent_id, session_key)
            message_id = f"care:{new_ulid()}:assistant"
            await self._agent_manager.ensure_expert_runtime(agent_id)
            harness = self._agent_manager.get_agent(agent_id)
            appended = await harness.aappend_messages(
                session.thread_id,
                [AIMessage(content=care_text, id=message_id)],
            )
            self._project_best_effort(session.thread_id, appended)
            await self._gateway.push_session_text(
                session,
                care_text,
                title_source=care_text,
            )
            await self._notify_best_effort(session, agent_id, care_text)
            delivered = _DeliveredCare(
                thread_id=session.thread_id,
                message_id=message_id,
            )

        await self._gateway.run_in_session(agent_id, session_key, _locked)
        return delivered

    async def _collect_candidates(
        self,
        *,
        agent: Any,
        agent_id: str,
        user_id: int,
        now: datetime,
        config: ProactiveSourceConfig,
        timely_only: bool = False,
    ) -> list[ProactiveCandidate]:
        candidates: list[ProactiveCandidate] = []
        memory = getattr(agent, "memory", None)

        if not timely_only and config.care_enabled and memory is not None:
            try:
                episodes = memory.list_episodes(
                    after=now - timedelta(days=_FALLBACK_WINDOW_DAYS),
                    limit=200,
                )
            except Exception as exc:
                logger.warning(
                    "ProactiveCareService: list_episodes failed agent=%s: %s",
                    agent_id,
                    exc,
                )
                episodes = []
            if episodes:
                try:
                    pushed_ids = self._care_push_repo.list_pushed_episode_ids(
                        agent_id, after_days=_FALLBACK_WINDOW_DAYS
                    )
                except Exception:
                    pushed_ids = set()
                picked = self._picker.pick(episodes, pushed_ids=pushed_ids, now=now)
                if picked.episodes:
                    context = _format_episodes_for_prompt(picked.episodes)
                    candidates.append(
                        ProactiveCandidate(
                            source_type=SOURCE_CARE,
                            source_key="episodes:"
                            + ",".join(episode.id for episode in picked.episodes),
                            title=f"最近 {len(picked.episodes)} 条生活片段",
                            context=context,
                            priority=30.0
                            + max(float(episode.intensity) for episode in picked.episodes),
                            occurred_at=max(
                                (
                                    episode.occurred_at
                                    for episode in picked.episodes
                                    if episode.occurred_at
                                ),
                                default=None,
                            ),
                        )
                    )
                    logger.info(
                        "ProactiveCareService: care picker selected %d episodes agent=%s",
                        len(picked.episodes),
                        agent_id,
                    )

        if not timely_only and config.milestone_enabled:
            raw_milestones = None
            try:
                workspace = getattr(agent, "workspace", None)
                if workspace is not None:
                    raw_milestones = await workspace.aread_text("notes/纪念日数据库.json")
            except Exception as exc:
                logger.debug(
                    "ProactiveCareService: milestone file unavailable agent=%s: %s",
                    agent_id,
                    exc,
                )
            candidates.extend(
                milestone_candidates(
                    raw_milestones,
                    now=now,
                    timezone_name=self._timezone,
                    default_lead_days=config.milestone_lead_days,
                )
            )

        if timely_only and config.news_enabled and int(user_id or 0) > 0:
            try:
                rows = self._care_push_repo.list_recent_interest_results(
                    agent_id=agent_id,
                    user_id=int(user_id),
                    lookback_hours=config.news_lookback_hours,
                )
            except Exception as exc:
                logger.debug(
                    "ProactiveCareService: interest results unavailable agent=%s: %s",
                    agent_id,
                    exc,
                )
                rows = []
            candidates.extend(
                news_candidates(
                    rows,
                    now=now,
                    lookback_hours=config.news_lookback_hours,
                )
            )

        if config.enabled(SOURCE_FOLLOWUP) and int(user_id or 0) > 0:
            loader = getattr(
                self._care_push_repo, "list_recent_conversation_messages", None
            )
            if callable(loader):
                try:
                    conversation_rows = loader(
                        agent_id=agent_id,
                        user_id=int(user_id),
                        lookback_hours=max(72, config.news_lookback_hours),
                    )
                except Exception as exc:
                    logger.debug(
                        "ProactiveCareService: recent conversation unavailable agent=%s: %s",
                        agent_id,
                        exc,
                    )
                    conversation_rows = []
                candidates.extend(
                    conversation_followup_candidates(
                        conversation_rows,
                        now=now,
                        timezone_name=self._timezone,
                        lookback_hours=max(72, config.news_lookback_hours),
                    )
                )

        if not timely_only and config.project_enabled and int(user_id or 0) > 0:
            db = getattr(self._care_push_repo, "database", None)
            if db is not None:
                try:
                    from octop.infra.today.automatic import (  # noqa: PLC0415
                        refresh_automatic_today_cards,
                    )

                    await refresh_automatic_today_cards(
                        db,
                        agent_id=agent_id,
                        user_id=int(user_id),
                        now=int(now.timestamp()),
                    )
                except Exception as exc:
                    logger.debug(
                        "ProactiveCareService: project refresh unavailable agent=%s: %s",
                        agent_id,
                        exc,
                    )
            try:
                project_rows = self._care_push_repo.list_recent_project_cards(
                    agent_id=agent_id,
                    user_id=int(user_id),
                    lookback_hours=24,
                )
            except Exception as exc:
                logger.debug(
                    "ProactiveCareService: project cards unavailable agent=%s: %s",
                    agent_id,
                    exc,
                )
                project_rows = []
            candidates.extend(
                project_candidates(
                    project_rows,
                    now=now,
                    lookback_hours=24,
                )
            )

        if not timely_only and config.diary_enabled and memory is not None:
            try:
                digests = memory.list_digests(period_kind="daily", limit=12)
            except Exception as exc:
                logger.debug(
                    "ProactiveCareService: daily digests unavailable agent=%s: %s",
                    agent_id,
                    exc,
                )
                digests = []
            candidates.extend(
                diary_candidates(
                    digests,
                    now=now,
                    timezone_name=self._timezone,
                    lookback_days=config.diary_lookback_days,
                )
            )

        return candidates

    async def run(
        self,
        agent_id: str,
        session_key: str,
        *,
        user_id: int | None = None,
        config: Any | None = None,
        urgent_only: bool = False,
        timely_only: bool = False,
        can_send: Callable[[], bool] | None = None,
    ) -> bool:
        """Run one proactive round. Returns whether a message was pushed."""
        timely = timely_only or urgent_only
        logger.info(
            "ProactiveCareService: starting push agent=%s session=%s",
            agent_id,
            session_key,
        )
        if user_id is None:
            parts = session_key.split(":", 3)
            user_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

        try:
            await self._agent_manager.ensure_expert_runtime(agent_id)
            agent = self._agent_manager.get_agent(agent_id)
        except Exception as exc:
            logger.warning(
                "ProactiveCareService: failed to get agent agent=%s: %s", agent_id, exc
            )
            return False

        now = datetime.now(UTC)
        source_config = _source_config(config)
        candidates = await self._collect_candidates(
            agent=agent,
            agent_id=agent_id,
            user_id=int(user_id or 0),
            now=now,
            config=source_config,
            timely_only=timely,
        )

        recent_pushes: list[dict[str, Any]] = []
        try:
            pushed_keys = self._care_push_repo.list_pushed_source_keys(
                agent_id, after_days=400
            )
            last_pushed = self._care_push_repo.last_pushed_by_source(agent_id)
        except Exception as exc:
            logger.warning(
                "ProactiveCareService: failed to read push log agent=%s: %s",
                agent_id,
                exc,
            )
            pushed_keys = set()
            last_pushed = {}
        if timely:
            try:
                recent_pushes = self._care_push_repo.list_recent_pushes(
                    agent_id, after_days=31
                )
            except Exception as exc:
                logger.debug(
                    "ProactiveCareService: recent pushes unavailable agent=%s: %s",
                    agent_id,
                    exc,
                )
                recent_pushes = []

        if timely:
            selected = select_timely_news(
                candidates,
                config=source_config,
                pushed_keys=pushed_keys,
                recent_pushes=recent_pushes,
                now=now,
                timezone_name=self._timezone,
                active_hours_start=str(
                    getattr(config, "active_hours_start", "09:00") or "09:00"
                ),
                active_hours_end=str(
                    getattr(config, "active_hours_end", "22:00") or "22:00"
                ),
                urgent_only=urgent_only,
            )
        else:
            selected = select_candidates(
                candidates,
                config=source_config,
                pushed_keys=pushed_keys,
                last_pushed=last_pushed,
                now=now,
            )
        if not selected:
            if timely:
                logger.debug(
                    "ProactiveCareService: no timely source agent=%s", agent_id
                )
            else:
                logger.info(
                    "ProactiveCareService: no eligible source this round agent=%s", agent_id
                )
            return False
        logger.info(
            "ProactiveCareService: selected %s agent=%s",
            [item.source_type for item in selected],
            agent_id,
        )

        soul_md = ""
        try:
            workspace = getattr(agent, "workspace", None)
            if workspace is not None:
                soul_md = await workspace.aread_text("SOUL.md") or ""
        except Exception as exc:
            logger.debug(
                "ProactiveCareService: failed to read SOUL.md agent=%s: %s",
                agent_id,
                exc,
            )

        agent_config = getattr(agent, "config", None)
        raw_locale = (
            getattr(agent_config, "locale", None) if agent_config is not None else None
        )
        locale = normalize_locale(str(raw_locale) if raw_locale is not None else None)
        today_str = _today_in_timezone(now, self._timezone, locale=locale)
        system_prompt = i18n_tr(
            "proactive_care.system_prompt_sources",
            locale,
            today=today_str,
            soul_md=soul_md.strip()
            or ("（无 SOUL.md）" if locale == "zh" else "(no SOUL.md)"),
        )
        if any(item.source_type == SOURCE_NEWS for item in selected):
            system_prompt += _NEWS_BRIEFING_INSTRUCTION.get(
                locale, _NEWS_BRIEFING_INSTRUCTION["en"]
            )
        if any(item.source_type == SOURCE_FOLLOWUP for item in selected):
            system_prompt += _FOLLOWUP_INSTRUCTION.get(
                locale, _FOLLOWUP_INSTRUCTION["en"]
            )

        source_context = format_candidates_for_prompt(selected, locale=locale)
        from octop.infra.conversation.budget import estimate_tokens  # noqa: PLC0415

        estimated_input = estimate_tokens(system_prompt) + estimate_tokens(source_context)
        budget_lease = None
        if self._budget_gate is not None and int(user_id or 0) > 0:
            try:
                budget_lease = self._budget_gate.start(
                    surface="proactive",
                    agent_id=agent_id,
                    user_id=int(user_id),
                    source_id=f"proactive:{agent_id}",
                )
            except Exception as exc:
                logger.warning(
                    "ProactiveCareService: router budget blocked agent=%s: %s",
                    agent_id,
                    exc,
                )
                return False

        model_ref = agent.config.pick_default_model_ref()
        try:
            llm = agent.model_factory.get(model_ref)
            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=source_context),
            ]
            message = await ainvoke_text(llm, messages, timeout=45.0)
            message = message.strip()
            if not message or message.upper() == "[SKIP]":
                if budget_lease is not None:
                    budget_lease.finish(actual_tokens=estimated_input, failed=False)
                logger.info(
                    "ProactiveCareService: model skipped this round agent=%s", agent_id
                )
                return False
            if len(message) > _MAX_MESSAGE_LEN:
                message = message[:_MAX_MESSAGE_LEN].rstrip()
            logger.info(
                "ProactiveCareService: LLM generated message (%d chars) agent=%s: %s",
                len(message),
                agent_id,
                message[:60] + "..." if len(message) > 60 else message,
            )
        except Exception as exc:
            if budget_lease is not None:
                budget_lease.finish(actual_tokens=estimated_input, failed=True)
            logger.warning(
                "ProactiveCareService: LLM call failed agent=%s: %s", agent_id, exc
            )
            return False

        actual_tokens = estimated_input + estimate_tokens(message)
        if self._usage_repo is not None and int(user_id or 0) > 0:
            try:
                thread_id = (
                    self._gateway.thread_registry.get_bound_thread_id(session_key) or ""
                )
                self._usage_repo.record(
                    agent_id=agent_id,
                    user_id=int(user_id),
                    thread_id=thread_id,
                    model=str(model_ref or ""),
                    input_tokens=estimated_input,
                    output_tokens=max(0, actual_tokens - estimated_input),
                    source="proactive",
                    trace_id=(budget_lease.trace_id if budget_lease is not None else None),
                )
            except Exception:
                logger.warning(
                    "ProactiveCareService: usage record failed agent=%s",
                    agent_id,
                    exc_info=True,
                )

        if can_send is not None and not can_send():
            if budget_lease is not None:
                budget_lease.finish(actual_tokens=actual_tokens, failed=False)
            logger.info(
                "ProactiveCareService: user activity changed during generation, "
                "discarding agent=%s",
                agent_id,
            )
            return False
        try:
            delivered = await self._deliver(
                agent_id,
                session_key,
                message,
                can_send=can_send,
            )
        except Exception as exc:
            if budget_lease is not None:
                budget_lease.finish(actual_tokens=actual_tokens, failed=True)
            logger.warning(
                "ProactiveCareService: push failed agent=%s session=%s: %s",
                agent_id,
                session_key,
                exc,
            )
            return False
        if delivered is None:
            if budget_lease is not None:
                budget_lease.finish(actual_tokens=actual_tokens, failed=False)
            return False
        if budget_lease is not None:
            budget_lease.finish(actual_tokens=actual_tokens, failed=False)

        try:
            self._care_push_repo.insert_sources(
                agent_id=agent_id,
                user_id=int(user_id or 0),
                session_key=session_key,
                sources=[
                    (item.source_type, item.source_key, item.title) for item in selected
                ],
            )
            episode_ids = [
                episode_id
                for item in selected
                if item.source_type == SOURCE_CARE
                for episode_id in item.source_key.removeprefix("episodes:").split(",")
                if episode_id
            ]
            if episode_ids:
                self._care_push_repo.insert(
                    agent_id=agent_id,
                    session_key=session_key,
                    episode_ids=episode_ids,
                )
        except Exception as exc:
            logger.warning(
                "ProactiveCareService: failed to write push log agent=%s: %s",
                agent_id,
                exc,
            )

        logger.info(
            "ProactiveCareService: push succeeded agent=%s session=%s sources=%s",
            agent_id,
            session_key,
            [item.source_type for item in selected],
        )
        return True

