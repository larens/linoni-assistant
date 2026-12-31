"""Tests for the Router butler policy and its tool boundary."""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from types import SimpleNamespace

from langchain_core.messages import SystemMessage
from octop.infra.agents.butler import (
    BUTLER_PROMPT,
    BUTLER_TOOLS_ALLOWED,
    butler_settings,
    butler_system_prompt,
    butler_tools_disabled,
    is_butler_agent,
    is_router_expert,
    router_expert_ids,
)
from octop.infra.agents.middleware.butler_tools import ButlerToolsMiddleware
from install_butler_dispatch import (
    BUTLER_CALL,
    MANAGER_OVERLAY_ANCHOR,
    MIDDLEWARE_ANCHOR,
    MCP_TEAM_ANCHOR,
    METHOD_ANCHOR,
    MODE_ANCHOR,
    MODE_CLEAR_OLD,
    MODE_CLEAR_WORKER,
    PEER_MCP_CALL,
    PEER_MCP_METHOD,
    PEER_RUNTIME_ANCHOR,
    PEER_SESSION_ANCHOR,
    TURN_API_ANCHOR,
    TURN_RESOURCES_ANCHOR,
    patch_manager_source,
    patch_processor_source,
    patch_team_manager_source,
    patch_turn_api_source,
    patch_turn_resources_source,
)
from router_phase0_shadow import _maybe_propose_auto_plan


class _Settings:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def get(self, key: str, default: object = None) -> object:
        return self._values.get(key, default)


def _request(name: str) -> SimpleNamespace:
    return SimpleNamespace(tool_call={"name": name, "id": f"call-{name}"})


class ButlerPolicyTest(unittest.TestCase):
    def test_mode_and_agent_gate(self) -> None:
        settings = {"mode": "assist", "agent_id": "agent-butler", "experts": {}}

        self.assertTrue(is_butler_agent("agent-butler", settings))
        self.assertFalse(is_butler_agent("agent-expert", settings))
        self.assertFalse(is_butler_agent("agent-butler", {**settings, "mode": "off"}))
        self.assertFalse(is_butler_agent("agent-butler", {**settings, "agent_id": ""}))

    def test_router_experts_are_the_configured_role_agents(self) -> None:
        settings = {
            "mode": "assist",
            "agent_id": "18CCXQ",
            "experts": {"analysis": "MPZTN8", "health": "6GSDFJ"},
        }

        self.assertEqual(router_expert_ids(settings), {"MPZTN8", "6GSDFJ"})
        self.assertTrue(is_router_expert("MPZTN8", settings))
        self.assertFalse(is_router_expert("18CCXQ", settings))
        self.assertFalse(is_router_expert("MPZTN8", {}))

    def test_settings_parse_experts_json(self) -> None:
        settings = butler_settings(
            _Settings(
                {
                    "router.butler.mode": "AUTO",
                    "router.butler.agent_id": "agent-butler",
                    "router.butler.experts": json.dumps(
                        {"research": "agent-research", " ": "ignored"}
                    ),
                }
            )
        )

        self.assertEqual(settings["mode"], "auto")
        self.assertEqual(settings["experts"], {"research": "agent-research"})

    def test_invalid_mode_and_experts_fall_back(self) -> None:
        settings = butler_settings(
            _Settings({"router.butler.mode": "wild", "router.butler.experts": "not-json"})
        )

        self.assertEqual(settings["mode"], "off")
        self.assertEqual(settings["experts"], {})

    def test_tools_disabled_keeps_only_dispatch(self) -> None:
        disabled = butler_tools_disabled()

        self.assertIn("write_file", disabled)
        self.assertIn("execute", disabled)
        self.assertIn("read_file", disabled)
        self.assertIn("browser_use", disabled)
        self.assertIn("send_file_to_user", disabled)
        for name in BUTLER_TOOLS_ALLOWED:
            self.assertNotIn(name, disabled)
        self.assertIn("get_weather", BUTLER_TOOLS_ALLOWED)

    def test_prompt_prepends_contract(self) -> None:
        prompt = butler_system_prompt("你叫小八。")

        self.assertIn("butler", prompt)
        self.assertIn("Never bundle", prompt)
        self.assertIn("health-data query", prompt)
        self.assertIn("status=timeout", prompt)
        self.assertIn("get_weather", prompt)
        self.assertIn("Do not call `memory_search`", prompt)
        self.assertTrue(prompt.endswith("你叫小八。"))
        self.assertIn("butler", butler_system_prompt(None))


class ButlerToolsMiddlewareTest(unittest.TestCase):
    def _run(self, name: str) -> tuple[bool, object]:
        called = False

        async def handler(request: object) -> object:
            nonlocal called
            called = True
            return "handled"

        result = asyncio.run(ButlerToolsMiddleware().awrap_tool_call(_request(name), handler))
        return called, result

    def test_allows_dispatch(self) -> None:
        called, result = self._run("ask_agent")

        self.assertTrue(called)
        self.assertEqual(result, "handled")

    def test_blocks_execution(self) -> None:
        called, result = self._run("execute")

        self.assertFalse(called)
        self.assertEqual(getattr(result, "status", None), "error")
        self.assertIn("ask_agent", str(getattr(result, "content", "")))

    def test_model_call_injects_dispatch_contract_once(self) -> None:
        middleware = ButlerToolsMiddleware()
        request = SimpleNamespace(system_message=None)
        request.override = lambda **kwargs: SimpleNamespace(**kwargs)

        injected = middleware._with_contract(request)

        self.assertIn("butler", str(injected.system_message.content))
        existing = SimpleNamespace(system_message=SystemMessage(content=BUTLER_PROMPT))
        self.assertIs(middleware._with_contract(existing), existing)


class ButlerProcessorPatchTest(unittest.TestCase):
    def test_butler_turns_escape_ask_and_plan_modes_idempotently(self) -> None:
        source = f"class Processor:\n{MCP_TEAM_ANCHOR}{MODE_ANCHOR}{MODE_CLEAR_OLD}"

        patched = patch_processor_source(source)

        self.assertIn("butler_turn = False", patched)
        self.assertIn('mode = "craft"', patched)
        self.assertIn('if mode in ("ask", "plan") or butler_turn:', patched)
        self.assertEqual(patch_processor_source(patched), patched)

    def test_worker_mcp_variant_is_already_idempotent(self) -> None:
        source = (
            "class Processor:\n"
            f"{MCP_TEAM_ANCHOR}"
            f"{MODE_ANCHOR}"
            "        butler_turn = False\n"
            f"{MODE_CLEAR_WORKER}"
        )

        self.assertEqual(patch_processor_source(source), source)

    def test_103_butler_mcp_guard_is_inserted_into_resolver(self) -> None:
        source = (
            "class Processor:\n"
            "    def _turn(self, agent_id):\n"
            "        outcome: dict[str, Any] | None = None\n"
            "        from octop.infra.agents.butler import butler_settings, is_butler_agent\n"
            "        settings_repo = None\n"
            "        if is_butler_agent(agent_id, butler_settings(settings_repo)):\n"
            "            pass\n"
            "        if execute_path:\n"
            "            _overwrite_last_user_text(request, execute_user_message(execute_path, locale))\n"
            "        return outcome\n"
            "    async def _resolve_turn_mcp_servers(self, *, agent_id, user_id):\n"
            "        # Team hosts only dispatch — never attach MCP tools.\n"
            "        if is_team_agent(self._agent_manager.get_row(agent_id)):\n"
            "            return None\n"
            "        return await resolve_turn_mcp(self._agent_manager, agent_id=agent_id)\n"
            "    async def _next(self):\n"
            "        return None\n"
        )

        patched = patch_processor_source(source)

        method = patched[
            patched.index("def _resolve_turn_mcp_servers"):
            patched.index("async def _next")
        ]
        self.assertIn("if is_butler_agent(agent_id, butler_settings(settings_repo)):", method)
        self.assertLess(
            method.index("if is_butler_agent"),
            method.index("# Team hosts only dispatch"),
        )
        self.assertEqual(patch_processor_source(patched), patched)
        compile(patched, "processor.py", "exec")


class ButlerManagerPatchTest(unittest.TestCase):
    def test_existing_butler_config_clears_mcp_servers(self) -> None:
        source = (
            "class Manager:\n"
            "    def apply(self):\n"
            f"{BUTLER_CALL}"
            "    def _apply_butler_config(self, cfg, row):\n"
            "        updates = {}\n"
            '        if "skills_dir" in _HARNESS_AGENT_CONFIG_FIELDS:\n'
            "            updates['skills_dir'] = None\n"
            "        return replace(cfg, **updates)\n"
            f"{METHOD_ANCHOR}"
            "        return cfg\n"
            "    def middleware(self):\n"
            "        agent_middleware = [\n"
            f"{MIDDLEWARE_ANCHOR}"
            "    def sync(self):\n"
            "        if is_team_agent(self.get_row(agent_id)):\n"
            "            disabled = set(host_tools_disabled(disabled))\n"
            "        self.sync_tools_disabled(agent_id, disabled)\n"
        )

        patched = patch_manager_source(source)

        method = patched[
            patched.index("def _apply_butler_config"):patched.index(METHOD_ANCHOR)
        ]
        self.assertIn('updates["mcp_server_configs"] = {}', method)
        self.assertIn('updates["mcp_default_servers"] = None', method)
        self.assertEqual(patch_manager_source(patched), patched)
        compile(patched, "manager.py", "exec")

    def test_router_experts_only_keep_their_own_mcp_configs(self) -> None:
        source = (
            "class Manager:\n"
            "    def apply(self):\n"
            f"{BUTLER_CALL}"
            f"{METHOD_ANCHOR}"
            "        return cfg\n"
            "    def middleware(self):\n"
            "        agent_middleware = [\n"
            f"{MIDDLEWARE_ANCHOR}"
            "    def sync(self):\n"
            "        if is_team_agent(self.get_row(agent_id)):\n"
            "            disabled = set(host_tools_disabled(disabled))\n"
            "        self.sync_tools_disabled(agent_id, disabled)\n"
            "    def mcp(self):\n"
            "        if not team_host:\n"
            f"{MANAGER_OVERLAY_ANCHOR}"
        )

        patched = patch_manager_source(source)

        self.assertIn("is_router_expert(row.agent_id, _router_settings)", patched)
        self.assertIn("default_mcp_servers(row.agent_id)", patched)
        self.assertEqual(patch_manager_source(patched), patched)
        compile(patched, "manager.py", "exec")


class RouterResourcePatchTest(unittest.TestCase):
    def test_router_and_experts_ignore_global_default_open(self) -> None:
        source = (
            "async def resolve_turn_mcp(agent_manager, *, agent_id, explicit, apply_defaults=None):\n"
            f"{TURN_RESOURCES_ANCHOR}"
            "    row = agent_manager.get_row(agent_id)\n"
        )

        patched = patch_turn_resources_source(source)

        self.assertIn("if is_butler_agent(agent_id, router_settings):", patched)
        self.assertIn("return None", patched)
        self.assertIn("is_router_expert(agent_id, router_settings)", patched)
        self.assertIn("explicit = allowed_mcp", patched)
        self.assertIn("apply_defaults = False", patched)
        self.assertEqual(patch_turn_resources_source(patched), patched)
        compile(patched, "turn_resources.py", "exec")

    def test_chat_turn_api_filters_mcp_before_prepare(self) -> None:
        source = (
            "async def prepare_dashboard_turn(server, *, agent_id, user, turn):\n"
            "    row = require_agent_row(agent_id)\n"
            f"{TURN_API_ANCHOR}"
            "    return mcp_servers\n"
        )

        patched = patch_turn_api_source(source)

        self.assertIn("is_butler_agent(agent_id, _router_settings)", patched)
        self.assertIn("is_router_expert(agent_id, _router_settings)", patched)
        self.assertIn("default_mcp_servers(agent_id)", patched)
        self.assertIn("names=_turn_mcp_names", patched)
        self.assertEqual(patch_turn_api_source(patched), patched)
        compile(patched, "turn.py", "exec")


class PeerMcpPatchTest(unittest.TestCase):
    def test_peer_mcp_is_loaded_with_the_target_expert_defaults(self) -> None:
        source = (
            "class TeamManager:\n"
            "    async def prepare_peer_session(self, call):\n"
            f"{PEER_SESSION_ANCHOR}"
            "        return extra\n"
            f"{PEER_RUNTIME_ANCHOR}"
            "        return None\n"
        )

        patched = patch_team_manager_source(source)

        self.assertIn(PEER_MCP_CALL, patched)
        self.assertIn(PEER_MCP_METHOD, patched)
        self.assertIn("default_mcp_servers", patched)
        self.assertIn("prepare_chat_mcp", patched)
        self.assertIn('extra["mcp_servers"] = peer_mcp', patched)
        self.assertEqual(patch_team_manager_source(patched), patched)
        compile(patched, "team_manager.py", "exec")


class _Worker:
    ready = True

    def __init__(self) -> None:
        self.objectives: list[str] = []

    async def propose_dispatch_plan_from_observation(
        self, *, observed: object, objective: str
    ) -> None:
        self.objectives.append(objective)


class ButlerAutoPlanGateTest(unittest.IsolatedAsyncioTestCase):
    _ENV_KEYS = (
        "OCTOP_ROUTER_BUTLER_MODE",
        "OCTOP_ROUTER_BUTLER_AGENT_ID",
        "OCTOP_ROUTER_PLANNING_AUTO_ENABLED",
    )

    def setUp(self) -> None:
        self._saved = {key: os.environ.pop(key, None) for key in self._ENV_KEYS}

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is not None:
                os.environ[key] = value

    async def _propose(self, values: dict[str, str], observed_agent_id: str) -> list[str]:
        worker = _Worker()
        server = SimpleNamespace(
            app_runtime=SimpleNamespace(router_worker_service=worker),
            services=SimpleNamespace(settings_repo=_Settings(values)),
        )
        await _maybe_propose_auto_plan(
            server,
            observed={
                "agent_id": observed_agent_id,
                "decision": {"intent": "read_only_task", "confidence": 0.9},
            },
            text="帮我对比两个方案并总结",
            has_attachments=False,
            target_agent_ids=(),
        )
        return worker.objectives

    async def test_only_the_configured_butler_proposes(self) -> None:
        values = {"router.butler.mode": "assist", "router.butler.agent_id": "agent-butler"}

        self.assertEqual(len(await self._propose(values, "agent-butler")), 1)
        self.assertEqual(await self._propose(values, "agent-expert"), [])

    async def test_mode_off_disables_proposals(self) -> None:
        values = {"router.butler.mode": "off", "router.butler.agent_id": "agent-butler"}

        self.assertEqual(await self._propose(values, "agent-butler"), [])

    async def test_legacy_planning_flag_still_works(self) -> None:
        self.assertEqual(
            len(await self._propose({"router.planning.auto_enabled": "1"}, "agent-expert")),
            1,
        )


if __name__ == "__main__":
    unittest.main()
