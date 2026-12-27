from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace


def _load_scheduler_module():
    for package in ("octop", "octop.infra", "octop.infra.users"):
        module = sys.modules.get(package)
        if module is None:
            module = types.ModuleType(package)
            module.__path__ = []
            sys.modules[package] = module
    preferences = types.ModuleType("octop.infra.users.preferences")
    preferences.get_timezone_from_preferences_json = lambda value: "UTC"
    sys.modules[preferences.__name__] = preferences

    path = Path(__file__).with_name("scheduler.py")
    spec = importlib.util.spec_from_file_location("_scheduler_under_test", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("scheduler.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


SCHEDULER = _load_scheduler_module()
pick_target_session = SCHEDULER.pick_target_session


def _session(
    key: str,
    *,
    channel_type: str,
    user_id: int,
    subject_id: str,
    channel_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        session_key=key,
        channel_type=channel_type,
        chat_type="dm",
        user_id=user_id,
        channel_subject_id=subject_id,
        channel_id=channel_id,
    )


class PickTargetSessionTest(unittest.TestCase):
    def test_prefers_main_dashboard_over_recent_cron(self) -> None:
        cron = _session(
            "18CCXQ:cron:cG0S6DS:dm",
            channel_type="cron",
            user_id=2,
            subject_id="cG0S6DS",
        )
        dashboard = _session(
            "18CCXQ:dashboard:2:dm",
            channel_type="dashboard",
            user_id=2,
            subject_id="2",
        )

        self.assertIs(pick_target_session([cron, dashboard]), dashboard)

    def test_prefers_im_over_background_when_dashboard_is_missing(self) -> None:
        worker = _session(
            "18CCXQ:worker:job:dm",
            channel_type="worker",
            user_id=2,
            subject_id="job",
        )
        wechat = _session(
            "18CCXQ:weixin:wxid:dm",
            channel_type="weixin",
            user_id=2,
            subject_id="wxid",
            channel_id="channel-1",
        )

        self.assertIs(pick_target_session([worker, wechat]), wechat)

    def test_falls_back_to_most_recent_session(self) -> None:
        cron = _session(
            "18CCXQ:cron:cG0S6DS:dm",
            channel_type="cron",
            user_id=2,
            subject_id="cG0S6DS",
        )

        self.assertIs(pick_target_session([cron]), cron)


class TimelyCheckTest(unittest.IsolatedAsyncioTestCase):
    async def test_timely_check_requests_timely_news_during_quiet_hours(self) -> None:
        calls: list[dict[str, object]] = []

        class Service:
            async def run(self, agent_id: str, session_key: str, **kwargs: object) -> bool:
                calls.append(
                    {
                        "agent_id": agent_id,
                        "session_key": session_key,
                        **kwargs,
                    }
                )
                return True

        class Sessions:
            def list_by_agent(self, agent_id: str, limit: int = 20) -> list[SimpleNamespace]:
                return [
                    _session(
                        "18CCXQ:dashboard:2:dm",
                        channel_type="dashboard",
                        user_id=2,
                        subject_id="2",
                    )
                ]

        scheduler = SCHEDULER.ProactiveCareScheduler(
            care_service=Service(),
            config_repo=object(),
            session_repo=Sessions(),
        )
        cfg = SimpleNamespace(
            enabled=True,
            active_hours_start="09:00",
            active_hours_end="22:00",
        )
        await scheduler._check_timely("18CCXQ", cfg, "UTC")

        self.assertEqual(1, len(calls))
        self.assertEqual("18CCXQ:dashboard:2:dm", calls[0]["session_key"])
        self.assertIs(True, calls[0]["timely_only"])
        self.assertNotIn("urgent_only", calls[0])


if __name__ == "__main__":
    unittest.main()
