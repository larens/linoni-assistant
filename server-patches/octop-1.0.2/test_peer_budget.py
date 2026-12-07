"""Tests for the peer timeout and recursion cap."""

from __future__ import annotations

import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from install_peer_budget import (
    DEFAULT_PEER_RECURSION_LIMIT,
    DEFAULT_PEER_TIMEOUT_SECONDS,
    patch_team_manager_source,
)

try:
    from octop_harness.teams.team_manager import TeamManager
except ImportError:  # local test runners do not install octop-harness
    TeamManager = None


SOURCE = '''\
import logging
from collections.abc import Awaitable

logger = logging.getLogger(__name__)


class TeamManager:
    def _build_peer_request(self):
        return build_one_shot_request(
            user_id=user_id,
            agent_id=to_agent_id,
            text=message,
            source=source,
            thread_id=thread_id,
            session_key=session_key,
            configurable=extra or None,
        )

    async def call_peer(self):
        request, result = await self._invoke_peer(
            from_agent_id=from_agent_id,
            to_agent_id=to_agent_id,
            message=message,
            user_id=user_id,
            source=source,
            source_thread_id=source_thread_id,
            source_session_key=session_key,
        )
        return request, result
'''


class PeerBudgetPatchTest(unittest.TestCase):
    def test_patch_is_idempotent_and_compiles(self) -> None:
        patched = patch_team_manager_source(SOURCE)

        self.assertIn("import asyncio\n", patched)
        self.assertIn("import os\n", patched)
        self.assertIn("OCTOP_PEER_TIMEOUT_SECONDS", patched)
        self.assertIn("status=\"timeout\"", patched)
        self.assertEqual(patch_team_manager_source(patched), patched)
        compile(patched, "team_manager.py", "exec")

    def test_defaults_are_bounded(self) -> None:
        self.assertGreater(DEFAULT_PEER_TIMEOUT_SECONDS, 0)
        self.assertLessEqual(DEFAULT_PEER_TIMEOUT_SECONDS, 180)
        self.assertGreater(DEFAULT_PEER_RECURSION_LIMIT, 0)


class _SlowTeam(TeamManager if TeamManager is not None else object):
    def _resolve_peer_entry(self, from_agent_id, to_agent_id, user_id):
        return SimpleNamespace(agent_id=to_agent_id, metadata={})

    @classmethod
    def peer_display_name(cls, entry):
        return "健身训练计划专家"

    async def _invoke_peer(self, **kwargs):
        await asyncio.sleep(5)
        return SimpleNamespace(thread_id="unused"), {"response": "unexpected"}


@unittest.skipUnless(TeamManager is not None, "octop-harness is not installed")
class PeerBudgetRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_sync_peer_timeout_returns_actionable_partial_result(self) -> None:
        team = object.__new__(_SlowTeam)
        with patch.dict(os.environ, {"OCTOP_PEER_TIMEOUT_SECONDS": "0.05"}):
            result = await asyncio.wait_for(
                team.call_peer(
                    from_agent_id="18CCXQ",
                    to_agent_id="6GSDFJ",
                    message="查询健康数据并分析午餐照片",
                    user_id=2,
                    source_thread_id="thr_test",
                ),
                timeout=1,
            )

        self.assertEqual(result.status, "timeout")
        self.assertIn("秒内未完成", result.response or "")
        self.assertIn("未完成的部分", result.response or "")
        self.assertEqual(result.thread_id, "thr_test~6GSDFJ")

    async def test_peer_request_gets_recursion_cap(self) -> None:
        team = object.__new__(TeamManager)
        team._prepare_peer = None
        with patch.dict(os.environ, {"OCTOP_PEER_RECURSION_LIMIT": "42"}):
            request = await team._build_peer_request(
                from_agent_id="18CCXQ",
                to_agent_id="6GSDFJ",
                message="只读查询健康数据",
                user_id=2,
                source="ask_agent",
                source_thread_id="thr_test",
                source_session_key=None,
            )

        self.assertEqual(request.recursion_limit, 42)


if __name__ == "__main__":
    unittest.main()
