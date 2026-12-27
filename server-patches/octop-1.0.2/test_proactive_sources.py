from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from proactive_sources import (
    SOURCE_CARE,
    SOURCE_DIARY,
    SOURCE_FOLLOWUP,
    SOURCE_MILESTONE,
    SOURCE_NEWS,
    SOURCE_PROJECT,
    ProactiveCandidate,
    ProactiveSourceConfig,
    conversation_followup_candidates,
    diary_candidates,
    milestone_candidates,
    news_candidates,
    project_candidates,
    select_candidates,
    select_timely_news,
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
        self.assertTrue(items[0].timely)

    def test_github_release_is_timely_official_update(self) -> None:
        rows = [
            {
                "monitor_id": "gh1",
                "query_text": "github-releases:deepseek-ai/deepseek-harness",
                "fingerprint": "fp-gh",
                "title": "deepseek-ai/deepseek-harness Releases v0.4.0-rc.1",
                "url": (
                    "https://github.com/deepseek-ai/deepseek-harness/"
                    "releases/tag/dsh-v0.4.0-rc.1"
                ),
                "excerpt": "本版本新增会话全文搜索、辅助模型配置等能力。",
                "first_seen_at": int(NOW.timestamp()) - 1800,
            }
        ]
        items = news_candidates(rows, now=NOW, lookback_hours=72)

        self.assertEqual(1, len(items))
        self.assertTrue(items[0].urgent)
        self.assertTrue(items[0].timely)
        self.assertEqual(SOURCE_NEWS, items[0].source_type)

    def test_same_topic_results_are_merged_into_one_briefing(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "OpenAI Codex",
                "fingerprint": "fp1",
                "title": "OpenAI releases Codex 2",
                "url": "https://openai.com/index/codex-2",
                "excerpt": "A major release.",
                "first_seen_at": int(NOW.timestamp()) - 1800,
            },
            {
                "monitor_id": "m1",
                "query_text": "OpenAI Codex",
                "fingerprint": "fp2",
                "title": "OpenAI releases Codex 2 update",
                "url": "https://example.com/codex-2",
                "excerpt": "More details.",
                "first_seen_at": int(NOW.timestamp()) - 1200,
            },
        ]
        items = news_candidates(rows, now=NOW, lookback_hours=72)
        self.assertEqual(1, len(items))
        self.assertTrue(items[0].urgent)
        self.assertTrue(items[0].timely)
        self.assertIn("同主题变化: 2 条", items[0].context)
        self.assertIn("https://openai.com/index/codex-2", items[0].context)
        self.assertIn("https://example.com/codex-2", items[0].context)

    def test_low_value_single_result_is_not_timely(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "OpenAI Codex",
                "fingerprint": "fp1",
                "title": "Codex notes",
                "url": "https://example.com/a",
                "excerpt": "Some notes.",
                "first_seen_at": int(NOW.timestamp()) - 3600,
            }
        ]
        items = news_candidates(rows, now=NOW, lookback_hours=72)
        self.assertEqual(1, len(items))
        self.assertFalse(items[0].timely)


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


class ConversationFollowupTest(unittest.TestCase):
    def _row(
        self,
        *,
        seq: int,
        role: str,
        text: str,
        created_at: int,
    ):
        return {
            "thread_id": "thread-main",
            "thread_title": "主会话",
            "seq": seq,
            "role": role,
            "message_id": f"message-{seq}",
            "message_json": json.dumps(
                {"type": role, "data": {"content": text}},
                ensure_ascii=False,
            ),
            "created_at": created_at,
        }

    def test_pending_action_becomes_urgent_followup(self) -> None:
        ts = int(NOW.timestamp())
        items = conversation_followup_candidates(
            [
                self._row(
                    seq=1,
                    role="human",
                    text="给我链接",
                    created_at=ts - 1200,
                ),
                self._row(
                    seq=2,
                    role="ai",
                    text="授权链接来了，授权完成后告诉我一声。",
                    created_at=ts - 900,
                ),
            ],
            now=NOW,
            timezone_name="Asia/Shanghai",
        )

        self.assertEqual(1, len(items))
        self.assertEqual(SOURCE_FOLLOWUP, items[0].source_type)
        self.assertTrue(items[0].urgent)
        self.assertIn("授权完成后告诉我一声", items[0].context)

    def test_completed_conversation_is_not_repeated(self) -> None:
        ts = int(NOW.timestamp())
        items = conversation_followup_candidates(
            [
                self._row(
                    seq=1,
                    role="human",
                    text="已经处理完了吗",
                    created_at=ts - 1200,
                ),
                self._row(
                    seq=2,
                    role="ai",
                    text="已经处理完了，不用再操作。",
                    created_at=ts - 900,
                ),
            ],
            now=NOW,
            timezone_name="Asia/Shanghai",
        )

        self.assertEqual([], items)

    def test_open_question_is_regular_not_urgent(self) -> None:
        ts = int(NOW.timestamp())
        items = conversation_followup_candidates(
            [
                self._row(
                    seq=1,
                    role="human",
                    text="帮我看看怎么安排",
                    created_at=ts - 1200,
                ),
                self._row(
                    seq=2,
                    role="ai",
                    text="你想先从哪个方向开始？",
                    created_at=ts - 900,
                ),
            ],
            now=NOW,
            timezone_name="Asia/Shanghai",
        )

        self.assertEqual(1, len(items))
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


class TimelyNewsTest(unittest.TestCase):
    def _docs_candidate(
        self,
        *,
        first_seen_offset: int = 1800,
        monitor_id: str = "m1",
        query: str = "AI tools",
        fingerprint: str = "fp1",
    ) -> ProactiveCandidate:
        rows = [
            {
                "monitor_id": monitor_id,
                "query_text": query,
                "fingerprint": fingerprint,
                "title": "OpenAI 更新 API 文档示例",
                "url": "https://platform.openai.com/docs/changelog",
                "excerpt": "Docs update.",
                "first_seen_at": int(NOW.timestamp()) - first_seen_offset,
            }
        ]
        return news_candidates(rows, now=NOW, lookback_hours=72)[0]

    def test_normal_briefing_waits_for_short_batch_window(self) -> None:
        candidate = self._docs_candidate(first_seen_offset=300)
        selected = select_timely_news(
            [candidate],
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=[],
            now=NOW,
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual([], selected)
        later = NOW + timedelta(minutes=6)
        selected = select_timely_news(
            [candidate],
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=[],
            now=later,
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual([candidate.source_key], [item.source_key for item in selected])

    def test_normal_briefing_respects_active_hours(self) -> None:
        candidate = self._docs_candidate()
        selected = select_timely_news(
            [candidate],
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=[],
            now=NOW,
            timezone_name="Asia/Shanghai",
            active_hours_start="12:00",
            active_hours_end="22:00",
        )
        self.assertEqual([], selected)

    def test_urgent_briefing_bypasses_quiet_hours_and_batch_delay(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "AI releases",
                "fingerprint": "fp1",
                "title": "OpenAI releases Codex 2",
                "url": "https://openai.com/index/codex-2",
                "excerpt": "A major release.",
                "first_seen_at": int(NOW.timestamp()) - 60,
            },
            {
                "monitor_id": "m1",
                "query_text": "AI releases",
                "fingerprint": "fp2",
                "title": "OpenAI releases Codex 2 update",
                "url": "https://example.com/codex-2",
                "excerpt": "Coverage of the release.",
                "first_seen_at": int(NOW.timestamp()) - 30,
            },
        ]
        candidates = news_candidates(rows, now=NOW, lookback_hours=72)
        selected = select_timely_news(
            candidates,
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=[],
            now=NOW,
            timezone_name="Asia/Shanghai",
            active_hours_start="12:00",
            active_hours_end="22:00",
        )
        self.assertEqual(1, len(selected))
        self.assertTrue(selected[0].urgent)

    def test_recent_push_blocks_urgent_within_min_interval(self) -> None:
        rows = [
            {
                "monitor_id": "m1",
                "query_text": "AI releases",
                "fingerprint": "fp1",
                "title": "OpenAI releases Codex 2",
                "url": "https://openai.com/index/codex-2",
                "excerpt": "A major release.",
                "first_seen_at": int(NOW.timestamp()) - 60,
            },
            {
                "monitor_id": "m1",
                "query_text": "AI releases",
                "fingerprint": "fp2",
                "title": "OpenAI releases Codex 2 update",
                "url": "https://example.com/codex-2",
                "excerpt": "Coverage of the release.",
                "first_seen_at": int(NOW.timestamp()) - 30,
            },
        ]
        candidates = news_candidates(rows, now=NOW, lookback_hours=72)
        selected = select_timely_news(
            candidates,
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=[
                {
                    "source_type": SOURCE_NEWS,
                    "source_key": "news:normal:other:batch",
                    "pushed_at": int(NOW.timestamp()) - 600,
                }
            ],
            now=NOW,
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual([], selected)

    def test_same_topic_cooldown_blocks_normal_briefing(self) -> None:
        candidate = self._docs_candidate()
        selected = select_timely_news(
            [candidate],
            config=ProactiveSourceConfig(news_cooldown_hours=4),
            pushed_keys=set(),
            recent_pushes=[
                {
                    "source_type": SOURCE_NEWS,
                    "source_key": f"news:normal:{candidate.topic_key}:older",
                    "pushed_at": int(NOW.timestamp()) - 2 * 3600,
                }
            ],
            now=NOW,
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual([], selected)

    def test_daily_limit_blocks_more_news_messages(self) -> None:
        candidate = self._docs_candidate()
        pushes = [
            {
                "source_type": SOURCE_NEWS,
                "source_key": f"news:normal:topic{index}:batch{index}",
                "pushed_at": int(NOW.timestamp()) - 3600 - index * 600,
            }
            for index in range(5)
        ]
        selected = select_timely_news(
            [candidate],
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=pushes,
            now=NOW,
            timezone_name="Asia/Shanghai",
        )
        self.assertEqual([], selected)

    def test_urgent_conversation_followup_can_use_timely_channel(self) -> None:
        ts = int(NOW.timestamp())
        rows = [
            {
                "thread_id": "thread-main",
                "thread_title": "主会话",
                "seq": 1,
                "role": "human",
                "message_json": json.dumps(
                    {"data": {"content": "帮我发一下"}},
                    ensure_ascii=False,
                ),
                "created_at": ts - 600,
            },
            {
                "thread_id": "thread-main",
                "thread_title": "主会话",
                "seq": 2,
                "role": "ai",
                "message_json": json.dumps(
                    {"data": {"content": "完成后告诉我一声。"}},
                    ensure_ascii=False,
                ),
                "created_at": ts - 300,
            },
        ]
        candidates = conversation_followup_candidates(
            rows,
            now=NOW,
            timezone_name="Asia/Shanghai",
        )
        selected = select_timely_news(
            candidates,
            config=ProactiveSourceConfig(),
            pushed_keys=set(),
            recent_pushes=[],
            now=NOW,
            timezone_name="Asia/Shanghai",
            active_hours_start="12:00",
            active_hours_end="22:00",
        )

        self.assertEqual([SOURCE_FOLLOWUP], [item.source_type for item in selected])


if __name__ == "__main__":
    unittest.main()

