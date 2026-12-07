from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import types
import unittest
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from install_life_today_cards import (
    LIFE_CALL,
    NEW_CARD_ORDER,
    WEEKLY_CALL,
    WEEKLY_CARD_ORDER,
    WEEKLY_IMPORT,
    patch_card_kind_source,
    patch_mobile_ingest_source,
)

CST = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parent


def _install_module(name: str, **attributes: object) -> None:
    module = types.ModuleType(name)
    module.__dict__.update(attributes)
    sys.modules[name] = module


def _load_module():
    octop = types.ModuleType("octop")
    octop.__path__ = []
    sys.modules["octop"] = octop
    for name in ("octop.infra", "octop.infra.db", "octop.infra.db.repos", "octop.infra.today"):
        package = types.ModuleType(name)
        package.__path__ = []
        sys.modules[name] = package
    _install_module("octop.infra.db.pool", DatabasePool=object)
    path = ROOT / "life_today_cards.py"
    spec = importlib.util.spec_from_file_location("life_today_cards", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


life = _load_module()

DIET_LOG = """# 饮食记录

## 2026-11-29（周日，Asia/Shanghai）✅ 补登

### 早餐（口述）
玉米 1 根 + 水煮鸡蛋 1 个 ≈ **265 kcal、蛋白 11 g、碳水 43 g**（估算值）

### 午餐 ✅
| 食物 | 份量 | 热量（估算） | 蛋白质（估算） | 碳水（估算） | 脂肪（估算） |
|---|---|---|---|---|---|
| 荞麦面 | 150g | ~210 kcal | ~8 g | ~40 g | ~1.5 g |
| **小计** | — | **~515 kcal** | **~20 g** | **~66 g** | **~17 g** |

### 晚餐
虾滑粉丝菜 ≈ **380 kcal、蛋白 12 g、碳水 45 g、脂肪 11 g**

### 全天合计（2026-11-29）
| 餐次 | 热量（估算） | 蛋白质（估算） | 碳水（估算） | 脂肪（估算） |
|---|---|---|---|---|
| 早餐 | ~265 kcal | ~11 g | ~43 g | ~6.5 g |
| 午餐 | ~515 kcal | ~20 g | ~66 g | ~17 g |
| 晚餐 | ~380 kcal | ~12 g | ~45 g | ~11 g |
| **全天** | **~1160 kcal** | **~43 g** | **~154 g** | **~35 g** |

## 2026-11-30（周一，Asia/Shanghai）

### 早餐 ✅ 已登记
| 食物 | 份量 | 热量（估算） | 蛋白质（估算） | 碳水（估算） |
|---|---|---|---|---|
| 鸡蛋 | 1 个 | ~75 kcal | ~6.5 g | ~0.6 g |
| **合计** | — | **~265 kcal** | **~11 g** | **~43 g** |

### 午餐 / 晚餐 / 加餐
（待登记）

### 体重
| 日期 | 体重 | 测量条件 |
|---|---|---|
| 2026-11-30 晨 | **81.05 kg** | 晨起**穿衣服**称重（参考值） |

## 2026-12-01（周二，Asia/Shanghai）

### 早餐 ✅ 已登记（口述）
| 食物 | 份量 | 热量（估算） | 蛋白质（估算） | 碳水（估算） | 脂肪（估算） |
|---|---|---|---|---|---|
| 土豆丝卷饼 | 2 个 | ~550 kcal | ~10 g | ~70 g | ~20 g |
| 豆浆 | 300 ml | ~80 kcal | ~6 g | ~6 g | ~3 g |
| **合计** | — | **~630 kcal** | **~16 g** | **~76 g** | **~23 g** |
"""

DIET_LOG_BULLETS = """# 饮食台账

## 2026-11-29

- 早：玉米1根+水煮蛋1个 ≈265 kcal、蛋白11g
- 午：荞麦面+豆皮丝+番茄炒蛋+炒合菜土豆丝+黄汤 ≈515 kcal、蛋白20g
- 晚：虾滑粉丝菜 ≈380 kcal、蛋白12g
- 全天 ≈1160 kcal、蛋白43g（估算值）

## 2026-11-30

- 早：鸡蛋1个+玉米1根 ≈265 kcal、蛋白11g（估算值）
- 体重：晨 81.05 kg（穿衣服，参考值）
- （午、晚未登记）

## 2026-12-01

- 早：土豆丝卷饼×2+豆浆 ≈630 kcal、蛋白16g（估算值）
- 午：肉末烧豆腐+清炒时蔬+炒圆白菜丝+黄汤 ≈345 kcal、蛋白16g（估算值）
- 晚：黄瓜木耳炒肉片≈220（蛋白11g）+蒸南瓜红枣≈150+蛋花汤≈55（蛋白4g）→ 小计 ≈425 kcal、蛋白17g（估算值）
- 今日累计 ≈1400 kcal、蛋白62g（估算值）

## 2026-12-02

- 晨：体重 78.9 kg（空腹裸重）
- 早：鸡蛋 1 个 ≈75 kcal、蛋白 6.5g（估算值）
- 早：鸡柳土豆丝卷饼 1 个 ≈380 kcal、蛋白 12g、脂肪 15g（估算值）
- 早餐小计 ≈455 kcal、蛋白约 19g（估算值）
- 午：黄瓜木耳炒蛋（一盘）≈140 kcal、蛋白 8g（估算值）
- 午：糖拌西红柿（一盘）≈80 kcal（估算值）
- 午：炒土豆丝（一盘）≈150 kcal（估算值）
- 午：水煮玉米 1 根 ≈185 kcal、蛋白 5g（估算值）
- 午餐小计 ≈555 kcal、蛋白约 16g（估算值）
- 当日累计：早 455 + 午 555 ≈ 1010 kcal、蛋白 35g（估算值）
"""

WEEK_LOG = """# 饮食台账（diet-log）

## 2026-11-30

- 早：鸡蛋1个+玉米1根 ≈265 kcal、蛋白11g（估算值）
- 体重：晨 81.05 kg（穿衣服，参考值）
- （午、晚未登记）

## 2026-12-01

- 早：土豆丝卷饼×2+豆浆 ≈630 kcal、蛋白16g（估算值）
- 午：肉末烧豆腐+时蔬 ≈345 kcal、蛋白16g（估算值）
- 晚：黄瓜木耳炒肉片+南瓜+蛋花汤 ≈425 kcal、蛋白17g（估算值）
- 今日累计 ≈1400 kcal、蛋白62g（估算值）
- 体重：晨 78.9 kg（空腹裸重）

## 2026-12-02

- 早：鸡蛋+鸡柳卷饼 ≈455 kcal、蛋白19g（估算值）
- 午：黄瓜木耳炒蛋+西红柿+土豆丝+玉米 ≈555 kcal、蛋白16g（估算值）
- 晚：虾仁粉丝+绿叶菜+黄汤 ≈415 kcal、蛋白17g（估算值）
- 今日累计 ≈1425 kcal、蛋白52g（估算值）

## 2026-12-03

- 早：鸡蛋+包子 ≈295 kcal、蛋白14g（估算值）
- 午：番茄菜花+拍黄瓜+芹菜腐竹+肉蛋堡 ≈485 kcal、蛋白18g（估算值）
- 晚：牛羊肉汤+烧饼 ≈630 kcal、蛋白38g（估算值）
- 今日累计 ≈1410 kcal、蛋白70g（估算值）
- 体重：晨 79.1 kg（沿用空腹裸重条件）

## 2026-12-04

- 早：鸡蛋+包子 ≈295 kcal、蛋白14g（估算值）
- 午：招牌虾滑 ≈380 kcal、蛋白12g（估算值）
- 晚：虾仁三鲜水饺 ≈650 kcal、蛋白26g（估算值）
- 今日累计 ≈1325 kcal、蛋白52g（估算值）
- 体重：晨 78.9 kg（净重/空腹裸重）

## 2026-12-05

- 早：鸡排汉堡 ≈500 kcal、蛋白24g（估算值）
- 午：杂粮饭+蔬菜沙拉+鸡排 ≈660 kcal、蛋白23g（估算值）
- 晚：呷哺单人锅+麻酱拍黄瓜 ≈670 kcal、蛋白26g（估算值）
- 今日累计 ≈1830 kcal、蛋白73g（估算值）

## 2026-12-06

- 早：煎饼果子（无薄脆）≈300 kcal、蛋白9g（估算值）
- 午：胡萝卜丝+豆芽+粥 ≈250 kcal、蛋白6g（估算值）
- 午餐后累计 ≈550 kcal、蛋白15g（估算值）
- 晚：轻食碗 ≈530 kcal、蛋白30g（估算值）
- 今日累计 ≈1080 kcal、蛋白45g（估算值）
"""


class FakeDatabase:
    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(
            """
            CREATE TABLE today_cards (
                agent_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                dedupe_key TEXT NOT NULL,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT NOT NULL,
                why_now TEXT NOT NULL,
                confidence REAL NOT NULL,
                lifecycle TEXT NOT NULL,
                occurred_at INTEGER NOT NULL,
                snoozed_until INTEGER,
                action_prompt TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                risk_level TEXT NOT NULL,
                tracking_json TEXT,
                PRIMARY KEY (agent_id, card_id),
                UNIQUE (agent_id, dedupe_key)
            )
            """
        )
        self.conn.execute(
            "CREATE TABLE cron_jobs (cron_id TEXT, agent_id TEXT, user_id INTEGER, "
            "name TEXT, schedule_spec TEXT, prompt TEXT, enabled INTEGER, task_type TEXT)"
        )
        self.conn.execute(
            "CREATE TABLE agents (agent_id TEXT, user_id INTEGER, enabled INTEGER, config_json TEXT)"
        )

    @contextmanager
    def connect(self):
        yield self.conn

    @contextmanager
    def transaction(self):
        yield self.conn
        self.conn.commit()


class DietLogTest(unittest.TestCase):
    def test_parses_meals_totals_missing_meals_and_weight(self) -> None:
        days = life.parse_diet_log(DIET_LOG)
        self.assertEqual([day.day.isoformat() for day in days], ["2026-11-29", "2026-11-30", "2026-12-01"])

        complete = days[0]
        self.assertTrue(complete.complete)
        self.assertEqual(complete.totals.kcal, 1160)
        self.assertEqual(complete.totals.protein_g, 43)
        self.assertEqual(complete.totals.carbs_g, 154)
        self.assertEqual(complete.totals.fat_g, 35)

        partial = days[1]
        self.assertFalse(partial.complete)
        self.assertEqual(partial.logged_meals, 1)
        self.assertEqual(partial.totals.kcal, 265)
        self.assertEqual(partial.weights[0].kg, 81.05)

        latest = days[2]
        self.assertFalse(latest.complete)
        self.assertEqual(latest.totals.kcal, 630)
        self.assertEqual(latest.totals.protein_g, 16)

    def test_card_marks_estimates_missing_meals_and_single_weight_sample(self) -> None:
        analysis = life.analyze_diet_log(
            DIET_LOG,
            modified_at=int(datetime(2026, 12, 1, 9, 30, tzinfo=CST).timestamp()),
            today=date(2026, 12, 1),
        )
        assert analysis is not None
        card = life.build_diet_card(analysis, now=analysis.modified_at, today=date(2026, 12, 1))
        self.assertEqual(card.kind, "diet")
        self.assertEqual(card.dedupe_key, "auto:diet:analysis:2026-12-01")
        self.assertIn("已登记 1/3 餐", card.summary)
        self.assertIn("不代表全天", card.summary)
        self.assertIn("完整记录 1 天", card.summary)
        self.assertIn("只有 1 个体重点", card.summary)
        self.assertIn("估算值", card.summary)
        self.assertIn("1200 kcal", card.summary)

    def test_parses_bullet_diet_log_with_subtotals_and_weight(self) -> None:
        days = life.parse_diet_log(DIET_LOG_BULLETS)
        self.assertEqual(
            [day.day.isoformat() for day in days],
            ["2026-11-29", "2026-11-30", "2026-12-01", "2026-12-02"],
        )

        today = days[-1]
        self.assertEqual(today.logged_meals, 2)
        self.assertEqual(today.meals["早餐"].kcal, 455)
        self.assertEqual(today.meals["早餐"].protein_g, 19)
        self.assertEqual(today.meals["午餐"].kcal, 555)
        self.assertEqual(today.totals.kcal, 1010)
        self.assertEqual(today.weights[0].kg, 78.9)
        self.assertEqual(today.weights[0].condition, "空腹裸重")

        complete = days[2]
        self.assertTrue(complete.complete)
        self.assertEqual(complete.totals.kcal, 1400)
        self.assertEqual(complete.totals.protein_g, 62)

    def test_daily_card_is_generated_even_before_todays_first_meal(self) -> None:
        analysis = life.analyze_diet_log(
            DIET_LOG_BULLETS,
            modified_at=int(datetime(2026, 12, 2, 13, 0, tzinfo=CST).timestamp()),
            today=date(2026, 12, 2),
        )
        assert analysis is not None
        card = life.build_diet_card(
            analysis,
            now=analysis.modified_at,
            today=date(2026, 12, 3),
            occurred_at=int(datetime(2026, 12, 3, 0, 2, tzinfo=CST).timestamp()),
        )
        self.assertEqual(card.dedupe_key, "auto:diet:analysis:2026-12-03")
        self.assertEqual(card.title, "饮食健康分析 · 12-03")
        self.assertIn("今天（2026-12-03）还没有饮食记录", card.summary)
        self.assertIn("最近饮食", card.summary)
        self.assertEqual(
            card.occurred_at,
            int(datetime(2026, 12, 3, 0, 2, tzinfo=CST).timestamp()),
        )

    def test_publishes_a_fresh_daily_card_before_todays_log_exists(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            workspace = Path(root) / ".octop/workspaces/6GSDFJ"
            (workspace / "generated").mkdir(parents=True)
            log_path = workspace / "generated/diet-log.md"
            log_path.write_text(DIET_LOG_BULLETS, encoding="utf-8")
            now = int(datetime(2026, 12, 3, 9, 0, tzinfo=CST).timestamp())
            os.utime(log_path, (now, now))
            database = FakeDatabase()
            database.conn.execute(
                "INSERT INTO agents VALUES (?, 2, 1, ?)",
                (
                    "6GSDFJ",
                    json.dumps(
                        {
                            "backend": {"root_dir": root},
                            "workspace_dir": "/.octop/workspaces/6GSDFJ",
                        }
                    ),
                ),
            )
            card_id = life.publish_diet_today_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=now,
                timezone_name="Asia/Shanghai",
            )
            assert card_id is not None
            row = database.conn.execute(
                "SELECT dedupe_key, title FROM today_cards WHERE card_id = ?",
                (card_id,),
            ).fetchone()
            self.assertEqual(row["dedupe_key"], "auto:diet:analysis:2026-12-03")
            self.assertEqual(row["title"], "饮食健康分析 · 12-03")

    def test_diet_card_follows_the_viewer_agent_not_the_log_owner(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            workspace = Path(root) / ".octop/workspaces/6GSDFJ"
            (workspace / "generated").mkdir(parents=True)
            (workspace / "generated/diet-log.md").write_text(DIET_LOG, encoding="utf-8")
            database = FakeDatabase()
            database.conn.execute(
                "INSERT INTO agents VALUES (?, 2, 1, ?)",
                (
                    "6GSDFJ",
                    json.dumps(
                        {
                            "backend": {"root_dir": root},
                            "workspace_dir": "/.octop/workspaces/6GSDFJ",
                        }
                    ),
                ),
            )
            now = int((workspace / "generated/diet-log.md").stat().st_mtime)
            card_id = life.publish_diet_today_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=now,
                timezone_name="Asia/Shanghai",
            )
            assert card_id is not None
            row = database.conn.execute(
                "SELECT agent_id, kind, title FROM today_cards WHERE card_id = ?",
                (card_id,),
            ).fetchone()
            self.assertEqual(row["agent_id"], "18CCXQ")
            self.assertEqual(row["kind"], "diet")


class WeeklyDietCardTest(unittest.TestCase):
    def _analysis(self):
        analysis = life.analyze_diet_week(
            WEEK_LOG,
            week_end=date(2026, 12, 6),
            modified_at=int(datetime(2026, 12, 6, 22, 30, tzinfo=CST).timestamp()),
        )
        assert analysis is not None
        return analysis

    def test_week_analysis_uses_only_complete_days_and_same_condition_weights(self) -> None:
        analysis = self._analysis()
        self.assertEqual(analysis.week_start, date(2026, 11, 30))
        self.assertEqual(analysis.week_end, date(2026, 12, 6))
        self.assertEqual(len(analysis.complete_days), 6)
        self.assertAlmostEqual(analysis.average_kcal or 0, 1411.7, places=1)
        self.assertEqual(analysis.average_protein, 59)
        self.assertEqual(analysis.kcal_bands(), (5, 0, 1))
        self.assertEqual(analysis.protein_days_met(), 3)
        self.assertAlmostEqual(analysis.average_protein_per_kg() or 0, 59 / 78.9, places=3)
        lunch_kcal, lunch_protein = analysis.meal_average("午餐")
        self.assertAlmostEqual(lunch_kcal or 0, 445.8, places=1)
        self.assertAlmostEqual(lunch_protein or 0, 15.2, places=1)
        self.assertEqual(
            [weight.kg for weight in analysis.same_condition_weights()],
            [78.9, 79.1, 78.9],
        )
        self.assertEqual(
            [weight.kg for weight in analysis.other_condition_weights()],
            [81.05],
        )

    def test_weekly_card_contains_period_totals_and_next_week_actions(self) -> None:
        card = life.build_weekly_diet_card(
            self._analysis(),
            now=int(datetime(2026, 12, 6, 22, 30, tzinfo=CST).timestamp()),
        )
        self.assertEqual(card.kind, "diet_review")
        self.assertEqual(card.dedupe_key, "auto:diet:weekly:2026-12-06")
        self.assertEqual(card.title, "饮食周报 · 11-30—12-06")
        self.assertIn("完整记录 6/7 天", card.summary)
        self.assertIn("日均约 1412 kcal", card.summary)
        self.assertIn("蛋白 59 g", card.summary)
        self.assertIn("约 0.7 g/kg", card.summary)
        self.assertIn("5 天低于 1500", card.summary)
        self.assertIn("0 天在 1500–1650", card.summary)
        self.assertIn("1 天高于 1650", card.summary)
        self.assertIn("3 天达到 60 g", card.summary)
        self.assertIn("早餐约 413 kcal / 16 g", card.summary)
        self.assertIn("午餐约 446 kcal / 15 g", card.summary)
        self.assertIn("晚餐约 553 kcal / 26 g", card.summary)
        self.assertIn("同条件 78.9 → 79.1 → 78.9 kg，基本持平", card.summary)
        self.assertIn("81.05 kg（穿衣服）为参考值", card.summary)
        self.assertIn("晚餐承担约 44% 的蛋白", card.summary)
        self.assertIn("【下周建议】", card.summary)
        self.assertIn("早餐固定加 2 个鸡蛋", card.summary)
        self.assertIn("以上按台账估算值生成", card.summary)

    def test_publish_is_idempotent_and_marks_previous_week_read(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            workspace = Path(root) / ".octop/workspaces/18CCXQ"
            (workspace / "generated").mkdir(parents=True)
            log_path = workspace / "generated/diet-log.md"
            log_path.write_text(WEEK_LOG, encoding="utf-8")
            now = int(datetime(2026, 12, 6, 22, 30, tzinfo=CST).timestamp())
            os.utime(log_path, (now, now))
            database = FakeDatabase()
            database.conn.execute(
                "INSERT INTO agents VALUES (?, 2, 1, ?)",
                (
                    "18CCXQ",
                    json.dumps(
                        {
                            "backend": {"root_dir": root},
                            "workspace_dir": "/.octop/workspaces/18CCXQ",
                        }
                    ),
                ),
            )
            database.conn.execute(
                "INSERT INTO today_cards("
                "agent_id, card_id, user_id, dedupe_key, kind, title, summary, why_now, "
                "confidence, lifecycle, occurred_at, snoozed_until, action_prompt, "
                "created_at, updated_at, risk_level, tracking_json"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, NULL)",
                (
                    "18CCXQ",
                    "previous-week",
                    2,
                    "auto:diet:weekly:2026-11-29",
                    "diet_review",
                    "饮食周报 · 11-23—11-29",
                    "上一周",
                    "每周日自动生成",
                    0.82,
                    "unread",
                    int(datetime(2026, 11, 29, 0, 2, tzinfo=CST).timestamp()),
                    "review",
                    now - 7 * 24 * 60 * 60,
                    now - 7 * 24 * 60 * 60,
                    "A1",
                ),
            )
            card_id = life.publish_weekly_diet_today_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=now,
                timezone_name="Asia/Shanghai",
            )
            assert card_id is not None
            life.publish_weekly_diet_today_card(
                database,
                agent_id="18CCXQ",
                user_id=2,
                now=now + 60,
                timezone_name="Asia/Shanghai",
            )
            weekly = database.conn.execute(
                "SELECT dedupe_key, title, lifecycle FROM today_cards "
                "WHERE kind = 'diet_review' ORDER BY occurred_at"
            ).fetchall()
            self.assertEqual(len(weekly), 2)
            self.assertEqual(weekly[0]["lifecycle"], "read")
            self.assertEqual(weekly[1]["dedupe_key"], "auto:diet:weekly:2026-12-06")
            self.assertEqual(weekly[1]["title"], "饮食周报 · 11-30—12-06")

    def test_week_end_rolls_back_to_sunday(self) -> None:
        self.assertEqual(life.weekly_report_week_end(date(2026, 12, 6)), date(2026, 12, 6))
        self.assertEqual(life.weekly_report_week_end(date(2026, 12, 7)), date(2026, 12, 6))
        self.assertEqual(life.weekly_report_week_end(date(2026, 12, 12)), date(2026, 12, 6))


class MedicationCardTest(unittest.TestCase):
    def _cron_rows(self):
        return [
            {
                "cron_id": "c74DZRM",
                "name": "每日吃药提醒（第三次）",
                "schedule_spec": "cron:0 18 * * *",
                "prompt": "该吃第三次药了",
            },
            {
                "cron_id": "c6ZR4SV",
                "name": "每日吃药提醒（第一次）",
                "schedule_spec": "cron:40 8 * * *",
                "prompt": "该吃第一次药了",
            },
            {
                "cron_id": "c9ER2QQ",
                "name": "每日吃药提醒（第二次）",
                "schedule_spec": "cron:0 12 * * *",
                "prompt": "该吃第二次药了",
            },
        ]

    def test_slots_are_sorted_and_labeled(self) -> None:
        slots = life.medication_slots(
            self._cron_rows(),
            day=date(2026, 12, 1),
            zone=CST,
        )
        self.assertEqual([slot.label for slot in slots], ["第一次", "第二次", "第三次"])
        self.assertEqual([slot.scheduled.strftime("%H:%M") for slot in slots], ["08:40", "12:00", "18:00"])

    def test_card_progress_and_confirmation_survive_refresh(self) -> None:
        day = date(2026, 12, 1)
        slots = life.medication_slots(self._cron_rows(), day=day, zone=CST)
        now = int(datetime(2026, 12, 1, 12, 30, tzinfo=CST).timestamp())
        card = life.build_medication_card(slots, now=now, day=day)
        self.assertEqual(card.kind, "medication")
        self.assertEqual(card.tracking["progress"], 0)
        self.assertEqual(card.tracking["status"], "waiting_user")
        self.assertEqual(card.tracking["phases"][0]["state"], "active")
        self.assertEqual(card.tracking["phases"][2]["state"], "upcoming")
        pending_metric = next(
            metric
            for metric in card.tracking["metrics"]
            if metric["label"] in ("下一次", "待确认")
        )
        self.assertEqual(pending_metric, {"label": "待确认", "value": "08:40"})

        database = FakeDatabase()
        database.conn.executemany(
            "INSERT INTO cron_jobs VALUES (?, ?, ?, ?, ?, ?, 1, 'text')",
            [
                (
                    row["cron_id"],
                    "JETA0K",
                    2,
                    row["name"],
                    row["schedule_spec"],
                    row["prompt"],
                )
                for row in self._cron_rows()
            ],
        )
        card_id = life.publish_medication_today_card(
            database,
            agent_id="18CCXQ",
            user_id=2,
            now=now,
            timezone_name="Asia/Shanghai",
        )
        assert card_id is not None
        self.assertTrue(
            life.confirm_medication_slot(
                database,
                agent_id="18CCXQ",
                user_id=2,
                card_id=card_id,
                slot_index=0,
                now=now,
                timezone_name="Asia/Shanghai",
            )
        )
        row = database.conn.execute(
            "SELECT * FROM today_cards WHERE card_id = ?",
            (card_id,),
        ).fetchone()
        self.assertEqual(row["lifecycle"], "read")
        self.assertIn("已完成 1/3", row["summary"])
        self.assertIn("已服用 12:30", row["summary"])

        later = int(datetime(2026, 12, 1, 13, 0, tzinfo=CST).timestamp())
        life.publish_medication_today_card(
            database,
            agent_id="18CCXQ",
            user_id=2,
            now=later,
            timezone_name="Asia/Shanghai",
        )
        refreshed = database.conn.execute(
            "SELECT tracking_json FROM today_cards WHERE card_id = ?",
            (card_id,),
        ).fetchone()
        tracking = life.json.loads(refreshed["tracking_json"])
        self.assertEqual(tracking["phases"][0]["state"], "done")
        self.assertIn("已服用 12:30", tracking["phases"][0]["note"])


class InstallerTest(unittest.TestCase):
    def test_card_kind_and_mobile_ingest_patches_are_idempotent(self) -> None:
        cards_source = (ROOT / "backport/octop/infra/today/cards.py").read_text()
        patched_cards = patch_card_kind_source(cards_source)
        self.assertIn('"diet"', patched_cards)
        self.assertIn('"medication"', patched_cards)
        self.assertIn('"diet_review"', patched_cards)
        self.assertEqual(patched_cards, patch_card_kind_source(patched_cards))

        ingest_source = (ROOT / "backport/octop/api/routers/mobile_ingest.py").read_text()
        patched_ingest = patch_mobile_ingest_source(ingest_source)
        self.assertIn("publish_diet_today_card(", patched_ingest)
        self.assertIn("publish_medication_today_card(", patched_ingest)
        self.assertIn("publish_weekly_diet_today_card(", patched_ingest)
        self.assertIn("medication/confirm", patched_ingest)
        self.assertIn("WHEN kind = 'diet_review' THEN 0 ", patched_ingest)
        self.assertIn(
            "WHEN kind IN ('diet', 'medication') AND occurred_at >= ? THEN 0 ",
            patched_ingest,
        )
        self.assertIn("WHEN kind IN ('diet', 'medication') THEN 6 ", patched_ingest)
        self.assertIn("WHEN kind = 'briefing' THEN 1 ", patched_ingest)
        self.assertIn("today_start_seconds = _local_day_bounds_ms(now)[0] // 1000", patched_ingest)
        self.assertIn("today_start_seconds,\n                now_ms,", patched_ingest)
        self.assertNotIn("WHEN kind = 'calendar' AND occurred_at >= ? AND occurred_at < ? THEN 0 ", patched_ingest)
        self.assertEqual(patched_ingest, patch_mobile_ingest_source(patched_ingest))

    def test_weekly_patch_upgrades_a_legacy_life_patch(self) -> None:
        cards_source = (ROOT / "backport/octop/infra/today/cards.py").read_text()
        legacy_ingest = (ROOT / "backport/octop/api/routers/mobile_ingest.py").read_text()
        legacy_ingest = patch_mobile_ingest_source(legacy_ingest)
        legacy_ingest = (
            legacy_ingest.replace(WEEKLY_IMPORT, "")
            .replace(WEEKLY_CALL, "")
            .replace(WEEKLY_CARD_ORDER, NEW_CARD_ORDER)
        )
        self.assertNotIn("publish_weekly_diet_today_card", legacy_ingest)
        legacy_cards = patch_card_kind_source(cards_source).replace(', "diet_review"', "")

        patched_cards = patch_card_kind_source(legacy_cards)
        patched_ingest = patch_mobile_ingest_source(legacy_ingest)

        self.assertIn('"diet_review"', patched_cards)
        self.assertIn("publish_weekly_diet_today_card(", patched_ingest)
        self.assertIn(WEEKLY_CARD_ORDER, patched_ingest)
        self.assertIn(LIFE_CALL, patched_ingest)


if __name__ == "__main__":
    unittest.main()
