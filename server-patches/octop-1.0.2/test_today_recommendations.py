from __future__ import annotations

import sqlite3
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import today_recommendations as recommendations
from install_today_recommendations import patch_automatic_source

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent


class FakeDatabase:
    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            "CREATE TABLE today_cards ("
            "agent_id TEXT, user_id INTEGER, card_id TEXT, dedupe_key TEXT, "
            "kind TEXT, summary TEXT, occurred_at INTEGER, updated_at INTEGER)"
        )
        self.conn.execute(
            "CREATE TABLE cron_jobs ("
            "cron_id TEXT, agent_id TEXT, user_id INTEGER, name TEXT, enabled INTEGER)"
        )
        self.conn.execute(
            "CREATE TABLE today_card_evidence ("
            "agent_id TEXT, card_id TEXT, source_type TEXT, url TEXT)"
        )

    @contextmanager
    def connect(self):
        yield self.conn


class CronNewsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = int(datetime(2026, 12, 2, 13, 0, tzinfo=CST).timestamp())

    def test_usable_only_when_recent_and_free_of_failure_markers(self) -> None:
        self.assertTrue(
            recommendations.cron_news_is_usable(
                "三条新动态：AI Agent 工具更新。",
                updated_at=self.now - 3600,
                now=self.now,
            )
        )
        self.assertFalse(
            recommendations.cron_news_is_usable(
                "专家连续三次执行超时，12-01 期正文尚未产出。",
                updated_at=self.now - 3600,
                now=self.now,
            )
        )
        self.assertFalse(
            recommendations.cron_news_is_usable(
                "旧简报",
                updated_at=self.now - 48 * 3600,
                now=self.now,
            )
        )
        self.assertFalse(
            recommendations.cron_news_is_usable("", updated_at=self.now, now=self.now)
        )

    def test_looks_up_only_enabled_news_named_cron_cards(self) -> None:
        database = FakeDatabase()
        database.conn.execute(
            "INSERT INTO cron_jobs VALUES ('c1', '18CCXQ', 2, '每日新闻与关注领域简报', 1)"
        )
        database.conn.execute(
            "INSERT INTO today_cards VALUES "
            "('18CCXQ', 2, 'card-1', 'cron:c1', 'briefing', '超时未完成', ?, ?)",
            (self.now - 600, self.now - 600),
        )
        self.assertFalse(
            recommendations.has_usable_news_cron_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=self.now,
            )
        )

        database.conn.execute(
            "UPDATE today_cards SET summary = '三条新动态', occurred_at = ?, updated_at = ? "
            "WHERE card_id = 'card-1'",
            (self.now - 600, self.now - 600),
        )
        database.conn.execute(
            "INSERT INTO today_card_evidence VALUES "
            "('18CCXQ', 'card-1', 'web_search', 'https://example.com/a')"
        )
        self.assertTrue(
            recommendations.has_usable_news_cron_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=self.now,
            )
        )

    def test_usable_summary_without_article_links_does_not_own_news(self) -> None:
        database = FakeDatabase()
        database.conn.execute(
            "INSERT INTO cron_jobs VALUES ('c1', '18CCXQ', 2, '每日新闻与关注领域简报', 1)"
        )
        database.conn.execute(
            "INSERT INTO today_cards VALUES "
            "('18CCXQ', 2, 'card-1', 'cron:c1', 'briefing', '三条新动态', ?, ?)",
            (self.now - 600, self.now - 600),
        )
        self.assertFalse(
            recommendations.has_usable_news_cron_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=self.now,
            )
        )

    def test_row_refresh_does_not_make_a_stale_weekly_digest_own_news(self) -> None:
        database = FakeDatabase()
        database.conn.execute(
            "INSERT INTO cron_jobs VALUES ('c1', '18CCXQ', 2, '每周新闻回顾', 1)"
        )
        database.conn.execute(
            "INSERT INTO today_cards VALUES "
            "('18CCXQ', 2, 'card-1', 'cron:c1', 'briefing', '三条新动态', ?, ?)",
            (self.now - 5 * 24 * 60 * 60, self.now - 600),
        )
        database.conn.execute(
            "INSERT INTO today_card_evidence VALUES "
            "('18CCXQ', 'card-1', 'web_search', 'https://example.com/a')"
        )
        self.assertFalse(
            recommendations.has_usable_news_cron_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=self.now,
            )
        )

    def test_installer_patch_is_idempotent(self) -> None:
        source = (ROOT / "backport/octop/infra/today/automatic.py").read_text()
        patched = patch_automatic_source(source)
        self.assertIn("has_usable_news_cron_card(", patched)
        self.assertIn('"AI Agent 工具"', patched)
        self.assertIn('"FinOps 云成本"', patched)
        self.assertNotIn("kind=\"briefing\",\n        )\n        news =", patched)
        self.assertEqual(patched, patch_automatic_source(patched))


if __name__ == "__main__":
    unittest.main()
