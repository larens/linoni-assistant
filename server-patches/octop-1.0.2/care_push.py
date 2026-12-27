"""Data-access layer for the proactive care push records table.

The care_push_records table records the episode_id consumed by each proactive_care
push, used to avoid re-pushing the same event within 30 days.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Sequence
from typing import Any

from octop.infra.db.pool import DatabasePool


class CarePushRepo:
    """Data-access object for the care_push_records table."""

    def __init__(self, db: DatabasePool) -> None:
        self._db = db

    @property
    def database(self) -> DatabasePool:
        return self._db

    def insert(
        self,
        *,
        agent_id: str,
        session_key: str,
        episode_ids: Sequence[str],
        pushed_at: int | None = None,
    ) -> None:
        """Batch-insert push records.

        Args:
            agent_id: The agent ID the push belongs to.
            session_key: The session key the push belongs to.
            episode_ids: The list of episode IDs consumed by this push.
            pushed_at: Push timestamp (unix); defaults to the current time.
        """
        if not episode_ids:
            return
        ts = pushed_at if pushed_at is not None else int(time.time())
        rows = [(str(uuid.uuid4()), agent_id, session_key, ep_id, ts) for ep_id in episode_ids]
        with self._db.transaction() as conn:
            conn.executemany(
                "INSERT INTO care_push_records(id, agent_id, session_key, episode_id, pushed_at) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )

    def list_pushed_episode_ids(
        self,
        agent_id: str,
        *,
        after_days: int = 30,
    ) -> set[str]:
        """Query the set of episode_ids pushed within the last after_days days.

        Args:
            agent_id: The agent ID to query.
            after_days: Time window (days), default 30 days.

        Returns:
            The set of pushed episode_ids.
        """
        cutoff = int(time.time()) - after_days * 86400
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT episode_id FROM care_push_records "
                "WHERE agent_id = ? AND pushed_at >= ?",
                (agent_id, cutoff),
            ).fetchall()
        return {r[0] for r in rows}

    def insert_sources(
        self,
        *,
        agent_id: str,
        user_id: int,
        session_key: str,
        sources: Sequence[tuple[str, str, str]],
        pushed_at: int | None = None,
    ) -> None:
        """Record the non-episode sources consumed by one proactive push."""
        if not sources:
            return
        ts = pushed_at if pushed_at is not None else int(time.time())
        rows = [
            (
                str(uuid.uuid4()),
                agent_id,
                int(user_id),
                source_type,
                source_key,
                title[:200],
                session_key,
                ts,
            )
            for source_type, source_key, title in sources
        ]
        with self._db.transaction() as conn:
            conn.executemany(
                "INSERT INTO proactive_push_log("
                "id, agent_id, user_id, source_type, source_key, title, session_key, pushed_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(agent_id, source_type, source_key) DO UPDATE SET "
                "pushed_at = excluded.pushed_at, title = excluded.title, "
                "session_key = excluded.session_key",
                rows,
            )

    def list_pushed_source_keys(self, agent_id: str, *, after_days: int = 400) -> set[str]:
        cutoff = int(time.time()) - after_days * 86400
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT source_key FROM proactive_push_log "
                "WHERE agent_id = ? AND pushed_at >= ?",
                (agent_id, cutoff),
            ).fetchall()
        return {str(row[0]) for row in rows}

    def list_recent_pushes(
        self, agent_id: str, *, after_days: int = 31
    ) -> list[dict[str, Any]]:
        """Return recent push log rows for topic cooldown and daily limits."""
        cutoff = int(time.time()) - max(1, after_days) * 86400
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT source_type, source_key, pushed_at FROM proactive_push_log "
                "WHERE agent_id = ? AND pushed_at >= ? ORDER BY pushed_at DESC",
                (agent_id, cutoff),
            ).fetchall()
        return [
            {
                "source_type": str(row[0]),
                "source_key": str(row[1]),
                "pushed_at": int(row[2] or 0),
            }
            for row in rows
        ]

    def last_pushed_by_source(self, agent_id: str) -> dict[str, int]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT source_type, MAX(pushed_at) FROM proactive_push_log "
                "WHERE agent_id = ? GROUP BY source_type",
                (agent_id,),
            ).fetchall()
        return {str(row[0]): int(row[1] or 0) for row in rows}

    def list_recent_interest_results(
        self,
        *,
        agent_id: str,
        user_id: int,
        lookback_hours: int = 72,
    ) -> list[dict[str, Any]]:
        """Return newly published interest evidence within the lookback.

        ``interest_results`` also contains the baseline established on a
        monitor's first run. That baseline must not become a proactive news
        message, so read from ``today_web_evidence``, which the monitor only
        writes for genuinely new results after the baseline.
        """
        cutoff = int(time.time()) - max(1, lookback_hours) * 3600
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT m.monitor_id, m.query_text, m.goal_id, e.card_id, e.fingerprint, e.title, e.url, "
                "e.excerpt, e.observed_at AS first_seen_at "
                "FROM interest_monitors m "
                "JOIN today_web_evidence e ON e.monitor_id = m.monitor_id "
                "WHERE m.agent_id = ? AND m.user_id = ? AND m.enabled = 1 "
                "AND e.observed_at >= ? "
                "ORDER BY e.observed_at DESC LIMIT 20",
                (agent_id, int(user_id), cutoff),
            ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]

    def list_recent_conversation_messages(
        self,
        *,
        agent_id: str,
        user_id: int,
        lookback_hours: int = 72,
        limit: int = 16,
    ) -> list[dict[str, Any]]:
        """Return the latest human/assistant turns from the user's main chat."""
        cutoff = int(time.time()) - max(1, lookback_hours) * 3600
        with self._db.connect() as conn:
            thread = conn.execute(
                "SELECT thread_id, title FROM threads "
                "WHERE agent_id = ? AND user_id = ? AND channel_type = 'dashboard' "
                "AND last_active >= ? ORDER BY pinned DESC, last_active DESC LIMIT 1",
                (agent_id, int(user_id), cutoff),
            ).fetchone()
            if thread is None:
                return []
            rows = conn.execute(
                "SELECT seq, role, message_id, message_json, created_at "
                "FROM thread_messages "
                "WHERE thread_id = ? AND created_at >= ? "
                "AND role IN ('human', 'user', 'ai', 'assistant') "
                "AND COALESCE(message_id, '') NOT LIKE 'care:%' "
                "ORDER BY seq DESC LIMIT ?",
                (str(thread["thread_id"]), cutoff, max(1, min(40, int(limit)))),
            ).fetchall()
        result = [
            {
                "thread_id": str(thread["thread_id"]),
                "thread_title": str(thread["title"] or "主会话"),
                "seq": int(row["seq"]),
                "role": str(row["role"]),
                "message_id": row["message_id"],
                "message_json": str(row["message_json"]),
                "created_at": int(row["created_at"] or 0),
            }
            for row in rows
        ]
        result.reverse()
        return result

    def list_recent_project_cards(
        self,
        *,
        agent_id: str,
        user_id: int,
        lookback_hours: int = 24,
    ) -> list[dict[str, Any]]:
        """Return the latest GitHub project pulse cards for proactive reminders."""
        cutoff = int(time.time()) - max(1, lookback_hours) * 3600
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT card_id, title, summary, why_now, action_prompt, risk_level, "
                "updated_at FROM today_cards "
                "WHERE agent_id = ? AND user_id = ? AND kind = 'project' "
                "AND lifecycle != 'dismissed' AND updated_at >= ? "
                "ORDER BY updated_at DESC LIMIT 3",
                (agent_id, int(user_id), cutoff),
            ).fetchall()
        return [{key: row[key] for key in row.keys()} for row in rows]
