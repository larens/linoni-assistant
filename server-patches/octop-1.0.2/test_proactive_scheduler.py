from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace


def _load_pick_target_session():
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
    return module.pick_target_session


pick_target_session = _load_pick_target_session()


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


if __name__ == "__main__":
    unittest.main()
