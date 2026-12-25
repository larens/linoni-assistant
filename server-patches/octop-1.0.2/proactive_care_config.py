"""Data-access layer for the proactive care push configuration table.

The proactive_care_config table stores each agent's proactive care push
configuration, including active hours, push interval, and other parameters.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from octop.infra.db.pool import DatabasePool


@dataclass
class ProactiveCareConfig:
    """Proactive care push configuration."""

    agent_id: str
    enabled: bool = True
    active_hours_start: str = "09:00"  # HH:MM
    active_hours_end: str = "22:00"  # HH:MM
    min_interval_hours: int = 5
    max_interval_hours: int = 24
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


_DEFAULT_CONFIG = ProactiveCareConfig(agent_id="")


class ProactiveCareConfigRepo:
    """Data-access object for the proactive_care_config table."""

    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    def get(self, agent_id: str) -> ProactiveCareConfig:
        """Read the agent's proactive care configuration, returning defaults if not configured.

        Args:
            agent_id: The agent ID.

        Returns:
            A ProactiveCareConfig; returns the default when not configured.
        """
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT enabled, active_hours_start, active_hours_end, "
                "min_interval_hours, max_interval_hours, "
                "care_enabled, milestone_enabled, news_enabled, diary_enabled, "
                "project_enabled, milestone_lead_days, news_lookback_hours, "
                "diary_lookback_days, care_cooldown_hours, milestone_cooldown_hours, "
                "news_cooldown_hours, diary_cooldown_hours, project_cooldown_hours "
                "FROM proactive_care_config WHERE agent_id = ?",
                (agent_id,),
            ).fetchone()
        if row is None:
            return ProactiveCareConfig(agent_id=agent_id)
        return ProactiveCareConfig(
            agent_id=agent_id,
            enabled=bool(row[0]),
            active_hours_start=row[1],
            active_hours_end=row[2],
            min_interval_hours=row[3],
            max_interval_hours=row[4],
            care_enabled=bool(row[5]),
            milestone_enabled=bool(row[6]),
            news_enabled=bool(row[7]),
            diary_enabled=bool(row[8]),
            project_enabled=bool(row[9]),
            milestone_lead_days=row[10],
            news_lookback_hours=row[11],
            diary_lookback_days=row[12],
            care_cooldown_hours=row[13],
            milestone_cooldown_hours=row[14],
            news_cooldown_hours=row[15],
            diary_cooldown_hours=row[16],
            project_cooldown_hours=row[17],
        )

    def upsert(self, config: ProactiveCareConfig) -> None:
        """Save or update the agent's proactive care configuration.

        Args:
            config: The configuration to save.
        """
        now = int(time.time())
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO proactive_care_config "
                "(agent_id, enabled, active_hours_start, active_hours_end, "
                "min_interval_hours, max_interval_hours, care_enabled, "
                "milestone_enabled, news_enabled, diary_enabled, milestone_lead_days, "
                "news_lookback_hours, diary_lookback_days, care_cooldown_hours, "
                "milestone_cooldown_hours, news_cooldown_hours, diary_cooldown_hours, "
                "project_enabled, project_cooldown_hours, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(agent_id) DO UPDATE SET "
                "enabled = excluded.enabled, "
                "active_hours_start = excluded.active_hours_start, "
                "active_hours_end = excluded.active_hours_end, "
                "min_interval_hours = excluded.min_interval_hours, "
                "max_interval_hours = excluded.max_interval_hours, "
                "care_enabled = excluded.care_enabled, "
                "milestone_enabled = excluded.milestone_enabled, "
                "news_enabled = excluded.news_enabled, "
                "diary_enabled = excluded.diary_enabled, "
                "milestone_lead_days = excluded.milestone_lead_days, "
                "news_lookback_hours = excluded.news_lookback_hours, "
                "diary_lookback_days = excluded.diary_lookback_days, "
                "care_cooldown_hours = excluded.care_cooldown_hours, "
                "milestone_cooldown_hours = excluded.milestone_cooldown_hours, "
                "news_cooldown_hours = excluded.news_cooldown_hours, "
                "diary_cooldown_hours = excluded.diary_cooldown_hours, "
                "project_enabled = excluded.project_enabled, "
                "project_cooldown_hours = excluded.project_cooldown_hours, "
                "updated_at = excluded.updated_at",
                (
                    config.agent_id,
                    int(config.enabled),
                    config.active_hours_start,
                    config.active_hours_end,
                    config.min_interval_hours,
                    config.max_interval_hours,
                    int(config.care_enabled),
                    int(config.milestone_enabled),
                    int(config.news_enabled),
                    int(config.diary_enabled),
                    config.milestone_lead_days,
                    config.news_lookback_hours,
                    config.diary_lookback_days,
                    config.care_cooldown_hours,
                    config.milestone_cooldown_hours,
                    config.news_cooldown_hours,
                    config.diary_cooldown_hours,
                    int(config.project_enabled),
                    config.project_cooldown_hours,
                    now,
                ),
            )

    def list_enabled(self) -> list[ProactiveCareConfig]:
        """List proactive-care configs for every enabled agent that should be scheduled.

        Agents without a ``proactive_care_config`` row use the same defaults as
        ``get()`` (enabled=True). An explicit ``enabled=0`` row opts out.
        Disabled agents (``agents.enabled = 0``) are excluded.

        Returns:
            The list of enabled ProactiveCareConfig.
        """
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT a.agent_id, c.enabled, c.active_hours_start, "
                "c.active_hours_end, c.min_interval_hours, c.max_interval_hours, "
                "c.care_enabled, c.milestone_enabled, c.news_enabled, c.diary_enabled, "
                "c.project_enabled, c.milestone_lead_days, c.news_lookback_hours, "
                "c.diary_lookback_days, "
                "c.care_cooldown_hours, c.milestone_cooldown_hours, "
                "c.news_cooldown_hours, c.diary_cooldown_hours, "
                "c.project_cooldown_hours "
                "FROM agents a "
                "LEFT JOIN proactive_care_config c ON c.agent_id = a.agent_id "
                "WHERE a.enabled = 1 AND (c.agent_id IS NULL OR c.enabled = 1)",
            ).fetchall()
        configs: list[ProactiveCareConfig] = []
        for row in rows:
            if row[1] is None:
                configs.append(ProactiveCareConfig(agent_id=row[0]))
            else:
                configs.append(
                    ProactiveCareConfig(
                        agent_id=row[0],
                        enabled=bool(row[1]),
                        active_hours_start=row[2],
                        active_hours_end=row[3],
                        min_interval_hours=row[4],
                        max_interval_hours=row[5],
                        care_enabled=bool(row[6]) if row[6] is not None else True,
                        milestone_enabled=bool(row[7]) if row[7] is not None else True,
                        news_enabled=bool(row[8]) if row[8] is not None else True,
                        diary_enabled=bool(row[9]) if row[9] is not None else True,
                        project_enabled=(
                            bool(row[10]) if row[10] is not None else True
                        ),
                        milestone_lead_days=row[11] if row[11] is not None else 7,
                        news_lookback_hours=row[12] if row[12] is not None else 72,
                        diary_lookback_days=row[13] if row[13] is not None else 3,
                        care_cooldown_hours=row[14] if row[14] is not None else 24,
                        milestone_cooldown_hours=(
                            row[15] if row[15] is not None else 24
                        ),
                        news_cooldown_hours=row[16] if row[16] is not None else 12,
                        diary_cooldown_hours=row[17] if row[17] is not None else 48,
                        project_cooldown_hours=(
                            row[18] if row[18] is not None else 6
                        ),
                    )
                )
        return configs
