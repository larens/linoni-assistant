from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from proactive_sources import (
    SOURCE_CARE,
    SOURCE_DIARY,
    SOURCE_MILESTONE,
    SOURCE_NEWS,
    SOURCE_PROJECT,
    ProactiveCandidate,
    ProactiveSourceConfig,
    diary_candidates,
    milestone_candidates,
    news_candidates,
    project_candidates,
    select_candidates,
)


UTC = timezone.utc
NOW = datetime(2026, 12, 14, 2, 0, tzinfo=UTC)


class MilestoneTest(unittest.TestCase):
    def test_solar_event_inside_lead_window(self) -> None:
        payload = {
            "events": [
                {
                    "id": "birthday",
                    "who": "武健",
                    "relation": "本人",
                    "type": "生日",
                    "calendar": "solar",
                    "date": "12-20",
                    "year": 1985,
                    "lead_days": 7,
                    "gift_hints": ["键盘"],
                }
            ]
        }
        items = milestone_candidates(
            json.dumps(payload, ensure_ascii=False),
            now=NOW,
            timezone_name="Asia/Shanghai",
            default_lead_days=7,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_type, SOURCE_MILESTONE)
        self.assertIn("12月20日", items[0].title)
        self.assertIn("键盘", items[0].context)

    def test_lunar_event_uses_mapped_date(self) -> None:
        payload = {
            "events": [
                {
                    "id": "lunar-birthday",
                    "who": "李祺",
                    "type": "生日",
                    "calendar": "lunar",
                    "date": "lunar:05-09",
                    "solar_by_year": {"2026": "06-23"},
                    "lead_days": 7,
                }
            ]
        }
        items = milestone_candidates(
            payload,
            now=datetime(2026, 6, 18, 2, 0, tzinfo=UTC),
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual(len(items), 1)
        self.assertIn("6月23日", items[0].title)

    def test_event_outside_window_is_ignored(self) -> None:
        payload = {
            "events": [
                {
                    "id": "far",
                    "who": "某人",
                    "type": "生日",
                    "calendar": "solar",
                    "date": "01-01",
                    "lead_days": 7,
                }
            ]
        }
        self.assertEqual(
            milestone_candidates(
                payload, now=NOW, timezone_name="Asia/Shanghai"
            ),
            [],
        )


class DiaryTest(unittest.TestCase):
    def test_growth_digest_becomes_candidate(self) -> None:
        record = SimpleNamespace(
            period_key="2026-12-13",
            markdown=json.dumps(
                {
                    "date": "2026-12-13",
                    "title": "简报超时",
                    "summary": "新闻任务超时，改成拆分子任务。",
                    "growth": "候选经验：重任务拆成两个子任务并行。",
                },
                ensure_ascii=False,
            ),
        )
        items = diary_candidates(
            [record],
            now=NOW,
            timezone_name="Asia/Shanghai",
            lookback_days=3,
        )
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_type, SOURCE_DIARY)
        self.assertIn("拆成两个子任务", items[0].context)


class NewsTest(unittest.TestCase):
    def test_news_result_becomes_candidate(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "OpenAI Codex",
                "fingerprint": "fp1",
                "title": "Codex update",
                "url": "https://example.com/a",
                "excerpt": "A new release.",
                "first_seen_at": int(NOW.timestamp()) - 3600,
            }
        ]
        items = news_candidates(rows, now=NOW, lookback_hours=72)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_type, SOURCE_NEWS)
        self.assertIn("https://example.com/a", items[0].context)
        self.assertFalse(items[0].urgent)

    def test_official_release_with_corroboration_is_urgent(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "AI releases",
                "fingerprint": "fp1",
                "title": "OpenAI releases Codex 2",
                "url": "https://openai.com/index/codex-2",
                "excerpt": "A major release.",
                "first_seen_at": int(NOW.timestamp()) - 1800,
            },
            {
                "monitor_id": "m2",
                "query_text": "AI tools",
                "fingerprint": "fp2",
                "title": "OpenAI releases Codex 2 update",
                "url": "https://example.com/codex-2",
                "excerpt": "Coverage of the release.",
                "first_seen_at": int(NOW.timestamp()) - 1500,
            },
        ]
        items = news_candidates(rows, now=NOW, lookback_hours=72)
        self.assertEqual(len(items), 2)
        self.assertTrue(all(item.urgent for item in items))
        self.assertGreaterEqual(items[0].evidence, 2.0)
        self.assertGreaterEqual(items[0].urgency, 5.0)

    def test_official_docs_update_is_not_urgent(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "AI tools",
                "fingerprint": "fp1",
                "title": "OpenAI 更新 API 文档示例",
                "url": "https://platform.openai.com/docs/changelog",
                "excerpt": "Docs update.",
                "first_seen_at": int(NOW.timestamp()) - 1800,
            }
        ]
        items = news_candidates(rows, now=NOW, lookback_hours=72)
        self.assertEqual(len(items), 1)
        self.assertFalse(items[0].urgent)


class ProjectTest(unittest.TestCase):
    def test_recent_project_card_becomes_candidate(self) -> None:
        rows = [
            {
                "card_id": "card-1",
                "title": "2 个 PR 等你评审",
                "summary": "【项目概览】2 个开放 PR，1 个超过 7 天未推进。",
                "why_now": "有评审和停滞项会阻塞后续工作。",
                "action_prompt": "请分析项目和修改建议，不要直接改代码。",
                "risk_level": "A2",
                "updated_at": int(NOW.timestamp()) - 1800,
            }
        ]
        items = project_candidates(rows, now=NOW, lookback_hours=24)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_type, SOURCE_PROJECT)
        self.assertIn("PR", items[0].title)
        self.assertIn("不要直接改代码", items[0].context)
        self.assertFalse(items[0].urgent)


class SelectionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.config = ProactiveSourceConfig()
        self.now = NOW

    def _candidate(
        self,
        source: str,
        key: str,
        priority: float,
        *,
        urgent: bool = False,
    ) -> ProactiveCandidate:
        return ProactiveCandidate(
            source_type=source,
            source_key=key,
            title=key,
            context=key,
            priority=priority,
            occurred_at=self.now,
            urgency=8.0 if urgent else 0.0,
            evidence=3.0 if urgent else 0.0,
            urgent=urgent,
        )

    def test_disabled_source_is_filtered(self) -> None:
        config = ProactiveSourceConfig(diary_enabled=False)
        selected = select_candidates(
            [self._candidate(SOURCE_DIARY, "diary:1", 100)],
            config=config,
            pushed_keys=set(),
            last_pushed={},
            now=self.now,
        )
        self.assertEqual(selected, [])

    def test_cooldown_filters_recent_source(self) -> None:
        selected = select_candidates(
            [self._candidate(SOURCE_NEWS, "news:1", 100)],
            config=self.config,
            pushed_keys=set(),
            last_pushed={SOURCE_NEWS: int(self.now.timestamp()) - 3600},
            now=self.now,
        )
        self.assertEqual(selected, [])

    def test_urgent_news_bypasses_cooldown_and_wins_alone(self) -> None:
        selected = select_candidates(
            [
                self._candidate(SOURCE_CARE, "care:1", 100),
                self._candidate(SOURCE_NEWS, "news:urgent", 70, urgent=True),
            ],
            config=self.config,
            pushed_keys=set(),
            last_pushed={SOURCE_NEWS: int(self.now.timestamp()) - 60},
            now=self.now,
        )
        self.assertEqual([item.source_key for item in selected], ["news:urgent"])

    def test_urgent_only_ignores_normal_candidates(self) -> None:
        selected = select_candidates(
            [self._candidate(SOURCE_CARE, "care:1", 100)],
            config=self.config,
            pushed_keys=set(),
            last_pushed={},
            now=self.now,
            urgent_only=True,
        )
        self.assertEqual(selected, [])

    def test_dedup_filters_pushed_key(self) -> None:
        selected = select_candidates(
            [self._candidate(SOURCE_CARE, "care:1", 100)],
            config=self.config,
            pushed_keys={"care:1"},
            last_pushed={},
            now=self.now,
        )
        self.assertEqual(selected, [])

    def test_milestone_today_wins_alone(self) -> None:
        selected = select_candidates(
            [
                self._candidate(SOURCE_MILESTONE, "milestone:1", 100),
                self._candidate(SOURCE_NEWS, "news:1", 70),
            ],
            config=self.config,
            pushed_keys=set(),
            last_pushed={},
            now=self.now,
        )
        self.assertEqual([item.source_type for item in selected], [SOURCE_MILESTONE])


if __name__ == "__main__":
    unittest.main()

