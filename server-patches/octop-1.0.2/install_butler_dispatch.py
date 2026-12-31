#!/usr/bin/env python3
"""Install the Router butler: dispatch-only tools for the entry agent.

The butler is an ordinary expert agent named by ``router.butler.agent_id``.
When ``router.butler.mode`` is ``assist`` or ``auto`` it keeps only
``agent_list`` / ``ask_agent`` / memory recall / ``current_time``; every other
tool is hidden from the model and rejected at call time. Assignees (Workers)
are untouched.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site


PACK_DIR = Path(__file__).resolve().parent

TEAM_HOST_CALL = "        applied = self._apply_team_host_config(applied, row)\n"
BUTLER_CALL = "        applied = self._apply_butler_config(applied, row)\n"

METHOD_ANCHOR = (
    "    def _apply_team_host_config(self, cfg: HarnessAgentConfig, row: Any)"
    " -> HarnessAgentConfig:\n"
)

BUTLER_METHODS = '''\
    def _is_butler(self, row: Any) -> bool:
        """True when *row* is the configured Router butler agent."""
        from octop.infra.agents.butler import butler_settings, is_butler_agent

        if row is None:
            return False
        return is_butler_agent(
            str(getattr(row, "agent_id", "") or ""),
            butler_settings(getattr(self._repos, "settings_repo", None)),
        )

    def _apply_butler_config(self, cfg: HarnessAgentConfig, row: Any) -> HarnessAgentConfig:
        """Hide every non-dispatch tool for the butler agent."""
        if not self._is_butler(row):
            return cfg
        from octop.infra.agents.butler import butler_tools_disabled

        updates: dict[str, Any] = {}
        if "tools_disabled" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["tools_disabled"] = butler_tools_disabled(
                frozenset(getattr(cfg, "tools_disabled", ()) or ())
            )
        if "mcp_server_configs" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["mcp_server_configs"] = {}
        if "mcp_default_servers" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["mcp_default_servers"] = None
        if "skills_dir" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["skills_dir"] = None
        if "tools" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["tools"] = None
        if "subagents_auto_load" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["subagents_auto_load"] = False
        return replace(cfg, **updates) if updates else cfg

'''

BUTLER_MCP_CLEAR = '''\
        if "mcp_server_configs" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["mcp_server_configs"] = {}
        if "mcp_default_servers" in _HARNESS_AGENT_CONFIG_FIELDS:
            updates["mcp_default_servers"] = None
'''

MANAGER_SKILLS_FIELDS_ANCHOR = '''\
        if "skills_dir" in _HARNESS_AGENT_CONFIG_FIELDS:
'''

MANAGER_OVERLAY_ANCHOR = '''\
            mcp_server_configs = overlay_stdio_mcp_configs(
                mcp_server_configs,
                load_env_file(env_file_path(self._paths.root)),
            )

        skill_dirs: list[str] = []
'''

MANAGER_MCP_SCOPE = '''\
            mcp_server_configs = overlay_stdio_mcp_configs(
                mcp_server_configs,
                load_env_file(env_file_path(self._paths.root)),
            )

            from octop.infra.agents.butler import (
                butler_settings,
                is_butler_agent,
                is_router_expert,
            )

            _router_settings = butler_settings(
                getattr(self._repos, "settings_repo", None)
            )
            if is_butler_agent(row.agent_id, _router_settings):
                mcp_server_configs = {}
            elif is_router_expert(row.agent_id, _router_settings):
                _allowed_mcp = set(self.default_mcp_servers(row.agent_id))
                mcp_server_configs = {
                    name: spec
                    for name, spec in mcp_server_configs.items()
                    if name in _allowed_mcp
                }

        skill_dirs: list[str] = []
'''

TURN_API_ANCHOR = '''\
    mcp_servers = await validate_chat_mcp_servers(server, user_id=user.id, names=turn.mcp_servers)
'''

TURN_API_SCOPE = '''\
    from octop.infra.agents.butler import (
        butler_settings,
        is_butler_agent,
        is_router_expert,
    )

    _registry = server.app_runtime.agent_registry
    _router_settings = butler_settings(
        getattr(getattr(_registry, "_repos", None), "settings_repo", None)
    )
    _turn_mcp_names = turn.mcp_servers
    if is_butler_agent(agent_id, _router_settings):
        _turn_mcp_names = []
    elif is_router_expert(agent_id, _router_settings):
        _allowed_mcp = list(_registry.default_mcp_servers(agent_id) or [])
        if turn.mcp_servers is None:
            _turn_mcp_names = _allowed_mcp
        else:
            _allowed_set = set(_allowed_mcp)
            _turn_mcp_names = [
                str(name).strip()
                for name in turn.mcp_servers
                if str(name).strip() in _allowed_set
            ]
    mcp_servers = await validate_chat_mcp_servers(
        server, user_id=user.id, names=_turn_mcp_names
    )
'''

TURN_RESOURCES_SCOPE = '''\
    from octop.infra.agents.butler import (
        butler_settings,
        is_butler_agent,
        is_router_expert,
    )

    settings_repo = getattr(
        getattr(agent_manager, "_repos", None), "settings_repo", None
    )
    router_settings = butler_settings(settings_repo)
    if is_butler_agent(agent_id, router_settings):
        return None
    if is_router_expert(agent_id, router_settings):
        allowed_mcp = [
            str(name).strip()
            for name in (agent_manager.default_mcp_servers(agent_id) or [])
            if str(name).strip()
        ]
        if explicit is None:
            explicit = allowed_mcp
        else:
            allowed_set = set(allowed_mcp)
            explicit = [
                str(name).strip()
                for name in explicit
                if str(name).strip() in allowed_set
            ]
        apply_defaults = False
'''

MIDDLEWARE_ANCHOR = "            OctopUiOffloadMiddleware(),\n        ]\n"
MIDDLEWARE_ADDITION = '''\
        if self._is_butler(row):
            from octop.infra.agents.middleware.butler_tools import ButlerToolsMiddleware

            agent_middleware.insert(0, ButlerToolsMiddleware())
'''

MCP_TEAM_ANCHOR = '''\
        # Team hosts only dispatch — never attach MCP tools.
        if is_team_agent(self._agent_manager.get_row(agent_id)):
            return None
'''
MCP_BUTLER_ADDITION = '''\
        # The Router butler only dispatches; MCP tools belong to Workers.
        from octop.infra.agents.butler import butler_settings, is_butler_agent

        settings_repo = getattr(getattr(self._agent_manager, "_repos", None), "settings_repo", None)
        if is_butler_agent(agent_id, butler_settings(settings_repo)):
            return None
'''

BUTLER_MCP_GUARD = '''\
        from octop.infra.agents.butler import butler_settings, is_butler_agent

        settings_repo = getattr(
            getattr(self._agent_manager, "_repos", None), "settings_repo", None
        )
        if is_butler_agent(agent_id, butler_settings(settings_repo)):
            return None
'''

TURN_RESOURCES_ANCHOR = "    from octop.infra.agents.teams.service import is_team_agent\n"

MODE_ANCHOR = '''\
        mode, execute_path = self._sync_and_resolve_conversation_mode(
            agent_id, thread_id, meta=meta, user_text=user_text
        )
'''
MODE_ADDITION = '''\
        butler_turn = False
        if mode in ("ask", "plan"):
            from octop.infra.agents.butler import butler_settings, is_butler_agent

            settings_repo = getattr(
                getattr(self._agent_manager, "_repos", None), "settings_repo", None
            )
            if is_butler_agent(agent_id, butler_settings(settings_repo)):
                # The butler never executes directly.  Dispatch must keep
                # working when the composer is in Ask/Plan, so stamp this turn
                # as Craft; the butler tool denylist still limits it to
                # ask_agent and light recall.
                mode = "craft"
                butler_turn = True
'''

MODE_CLEAR_OLD = '''\
        if mode in ("ask", "plan"):
            request.pop("mcp_servers", None)
            request["skills"] = []
'''
MODE_CLEAR_CURRENT = '''\
        if mode in ("ask", "plan") or butler_turn:
            request.pop("mcp_servers", None)
            request["skills"] = []
'''
MODE_CLEAR_WORKER = '''\
        if (mode in ("ask", "plan") and not worker_turn) or butler_turn:
            request_config = request.get("configurable")
            if not isinstance(request_config, dict) or request_config.get(
                "octop_cron_delivery"
            ) is not True:
                request.pop("mcp_servers", None)
                request["skills"] = []
'''
MODE_CLEAR_NEW = '''\
        if mode in ("ask", "plan") or butler_turn:
            request_config = request.get("configurable")
            if not isinstance(request_config, dict) or request_config.get(
                "octop_cron_delivery"
            ) is not True:
                request.pop("mcp_servers", None)
                request["skills"] = []
'''

SYNC_OLD = (
    "        if is_team_agent(self.get_row(agent_id)):\n"
    "            disabled = set(host_tools_disabled(disabled))\n"
    "        self.sync_tools_disabled(agent_id, disabled)\n"
)
SYNC_NEW = '''\
        row = self.get_row(agent_id)
        if is_team_agent(row):
            disabled = set(host_tools_disabled(disabled))
        elif self._is_butler(row):
            from octop.infra.agents.butler import butler_tools_disabled

            disabled = set(butler_tools_disabled(disabled))
        self.sync_tools_disabled(agent_id, disabled)
'''

PEER_SESSION_ANCHOR = '''\
        group = self._is_group_dispatch(call)
        extra = self._member_runtime(call)
'''
PEER_MCP_CALL = '''\
        peer_mcp = await self._peer_mcp_servers(call)
        if peer_mcp:
            extra = dict(extra or {})
            extra["mcp_servers"] = peer_mcp
'''
PEER_RUNTIME_ANCHOR = '''\
    def _member_runtime(self, call: PeerCall) -> dict[str, Any] | None:
'''
PEER_MCP_METHOD = '''\
    async def _peer_mcp_servers(self, call: PeerCall) -> list[str]:
        """Load the callee's MCP tools before an ask_agent peer turn."""
        uid = _octop_user_id(call.user_id)
        load = getattr(self._agent_manager, "default_mcp_servers", None)
        if uid is None or not callable(load):
            return []
        servers = [
            str(name).strip()
            for name in (load(call.to_agent_id) or [])
            if str(name).strip()
        ]
        if not servers:
            return []
        prepare = getattr(self._agent_manager, "prepare_chat_mcp", None)
        if not callable(prepare):
            return servers
        try:
            failed = await prepare(
                call.to_agent_id,
                servers,
                connector_user_id=uid,
            )
        except Exception:
            logger.warning(
                "peer MCP prepare failed for %s",
                call.to_agent_id,
                exc_info=True,
            )
            return []
        failed_names = {str(name) for name in (failed or [])}
        if failed_names:
            logger.warning(
                "peer MCP tools unavailable for %s: %s",
                call.to_agent_id,
                sorted(failed_names),
            )
        return [name for name in servers if name not in failed_names]

'''


def patch_manager_source(source: str) -> str:
    if BUTLER_CALL not in source:
        if TEAM_HOST_CALL not in source:
            raise RuntimeError("Octop 1.0.2 team-host call anchor not found")
        source = source.replace(TEAM_HOST_CALL, TEAM_HOST_CALL + BUTLER_CALL, 1)
    if "def _apply_butler_config(" not in source:
        if METHOD_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 team-host method anchor not found")
        source = source.replace(METHOD_ANCHOR, BUTLER_METHODS + METHOD_ANCHOR, 1)
    method_start = source.find("    def _apply_butler_config(")
    method_end = source.find("\n    def ", method_start + 1)
    if method_start >= 0 and method_end > method_start:
        method_source = source[method_start:method_end]
        if "mcp_server_configs" not in method_source:
            if MANAGER_SKILLS_FIELDS_ANCHOR not in method_source:
                raise RuntimeError("Octop 1.0.3 butler config anchor not found")
            method_source = method_source.replace(
                MANAGER_SKILLS_FIELDS_ANCHOR,
                BUTLER_MCP_CLEAR + MANAGER_SKILLS_FIELDS_ANCHOR,
                1,
            )
            source = source[:method_start] + method_source + source[method_end:]
    if "is_router_expert(row.agent_id, _router_settings)" not in source:
        if MANAGER_OVERLAY_ANCHOR in source:
            source = source.replace(MANAGER_OVERLAY_ANCHOR, MANAGER_MCP_SCOPE, 1)
        elif "overlay_stdio_mcp_configs(" in source:
            raise RuntimeError("Octop 1.0.3 manager MCP overlay anchor not found")
    if "ButlerToolsMiddleware()" not in source:
        if MIDDLEWARE_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 middleware list anchor not found")
        source = source.replace(MIDDLEWARE_ANCHOR, MIDDLEWARE_ANCHOR + MIDDLEWARE_ADDITION, 1)
    if "butler_tools_disabled(disabled)" not in source:
        if SYNC_OLD not in source:
            raise RuntimeError("Octop 1.0.2 tools sync anchor not found")
        source = source.replace(SYNC_OLD, SYNC_NEW, 1)
    return source


def patch_processor_source(source: str) -> str:
    if "outcome: dict[str, Any] | None = None" in source:
        return _patch_processor_103(source)
    if "automated_cron_turn" not in source:
        if MCP_TEAM_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 processor MCP anchor not found")
        source = source.replace(MCP_TEAM_ANCHOR, MCP_TEAM_ANCHOR, 1)
    if "butler_turn = False" not in source:
        if MODE_ANCHOR not in source:
            raise RuntimeError("Octop 1.0.2 processor mode anchor not found")
        source = source.replace(MODE_ANCHOR, MODE_ANCHOR + MODE_ADDITION, 1)
    if MODE_CLEAR_WORKER in source:
        pass
    elif MODE_CLEAR_CURRENT in source:
        source = source.replace(MODE_CLEAR_CURRENT, MODE_CLEAR_NEW, 1)
    elif MODE_CLEAR_OLD in source:
        source = source.replace(MODE_CLEAR_OLD, MODE_CLEAR_NEW, 1)
    elif MODE_CLEAR_NEW not in source:
        raise RuntimeError("Octop 1.0.2 processor mode-clear anchor not found")
    return source


def _patch_resolver_butler_guard(source: str) -> str:
    marker = "    async def _resolve_turn_mcp_servers("
    start = source.find(marker)
    if start < 0:
        raise RuntimeError("Octop 1.0.3 processor MCP resolver not found")
    next_def = source.find("\n    async def ", start + len(marker))
    end = next_def if next_def > 0 else len(source)
    method = source[start:end]
    if "is_butler_agent(agent_id, butler_settings(" in method:
        return source
    anchor = "        # Team hosts only dispatch — never attach MCP tools.\n"
    if anchor not in method:
        raise RuntimeError("Octop 1.0.3 processor MCP resolver anchor not found")
    patched = method.replace(anchor, BUTLER_MCP_GUARD + anchor, 1)
    return source[:start] + patched + source[end:]


def _patch_processor_103(source: str) -> str:
    if "butler_turn = False" not in source:
        anchor = (
            "        if execute_path:\n"
            "            _overwrite_last_user_text(request, execute_user_message(execute_path, locale))\n"
        )
        if anchor not in source:
            raise RuntimeError("Octop 1.0.3 processor mode anchor not found")
        source = source.replace(
            anchor,
            "        butler_turn = False\n"
            '        if mode in ("ask", "plan"):\n'
            "            from octop.infra.agents.butler import butler_settings, is_butler_agent\n"
            "\n"
            "            settings_repo = getattr(\n"
            '                getattr(self._agent_manager, "_repos", None), "settings_repo", None\n'
            "            )\n"
            "            if is_butler_agent(agent_id, butler_settings(settings_repo)):\n"
            "                # The butler never executes directly.  Dispatch must keep\n"
            "                # working when the composer is in Ask/Plan, so stamp this turn\n"
            "                # as Craft; the butler tool denylist still limits it to\n"
            "                # ask_agent and light recall.\n"
            '                mode = "craft"\n'
            "                butler_turn = True\n"
            + anchor,
            1,
        )
    return _patch_resolver_butler_guard(source)


def patch_turn_resources_source(source: str) -> str:
    if "is_router_expert(agent_id, router_settings)" in source:
        return source
    if source.count(TURN_RESOURCES_ANCHOR) != 1:
        raise RuntimeError("Octop 1.0.3 turn_resources resolver anchor not found")
    return source.replace(
        TURN_RESOURCES_ANCHOR,
        TURN_RESOURCES_ANCHOR + TURN_RESOURCES_SCOPE,
        1,
    )


def patch_turn_api_source(source: str) -> str:
    if "is_router_expert(agent_id, _router_settings)" in source:
        return source
    if source.count(TURN_API_ANCHOR) != 1:
        raise RuntimeError("Octop 1.0.3 chat turn MCP anchor not found")
    return source.replace(TURN_API_ANCHOR, TURN_API_SCOPE, 1)


def patch_team_manager_source(source: str) -> str:
    """Give ask_agent peers the MCP tools configured on the target expert."""
    has_call = PEER_MCP_CALL in source
    has_method = "async def _peer_mcp_servers(" in source
    if has_call and has_method:
        return source
    if has_call or has_method:
        raise RuntimeError("Octop 1.0.2 peer MCP patch is partially applied")
    if PEER_SESSION_ANCHOR not in source:
        raise RuntimeError("Octop 1.0.2 peer session anchor not found")
    if PEER_RUNTIME_ANCHOR not in source:
        raise RuntimeError("Octop 1.0.2 member runtime anchor not found")
    source = source.replace(
        PEER_SESSION_ANCHOR,
        PEER_SESSION_ANCHOR + PEER_MCP_CALL,
        1,
    )
    return source.replace(PEER_RUNTIME_ANCHOR, PEER_MCP_METHOD + PEER_RUNTIME_ANCHOR, 1)


def main() -> None:
    site = octop_site()
    manager_path = site / "infra/agents/manager.py"
    processor_path = site / "infra/gateway/process/processor.py"
    team_path = site / "infra/agents/teams/team_manager.py"
    turn_resources_path = site / "infra/agents/turn_resources.py"
    turn_api_path = site / "api/routers/chat/turn.py"
    butler_target = site / "infra/agents/butler.py"
    middleware_target = site / "infra/agents/middleware/butler_tools.py"

    backup = backups_dir() / f"butler-dispatch-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(manager_path, backup / "manager.py")
    shutil.copy2(processor_path, backup / "processor.py")
    shutil.copy2(team_path, backup / "team_manager.py")
    if turn_resources_path.exists():
        shutil.copy2(turn_resources_path, backup / "turn_resources.py")
    if turn_api_path.exists():
        shutil.copy2(turn_api_path, backup / "turn.py")

    shutil.copyfile(PACK_DIR / "butler_policy.py", butler_target)
    shutil.copyfile(PACK_DIR / "butler_tools_middleware.py", middleware_target)

    source = manager_path.read_text(encoding="utf-8")
    manager_path.write_text(patch_manager_source(source), encoding="utf-8")
    source = processor_path.read_text(encoding="utf-8")
    processor_path.write_text(patch_processor_source(source), encoding="utf-8")
    source = team_path.read_text(encoding="utf-8")
    team_path.write_text(patch_team_manager_source(source), encoding="utf-8")
    if turn_resources_path.exists():
        source = turn_resources_path.read_text(encoding="utf-8")
        turn_resources_path.write_text(
            patch_turn_resources_source(source),
            encoding="utf-8",
        )
    if turn_api_path.exists():
        source = turn_api_path.read_text(encoding="utf-8")
        turn_api_path.write_text(
            patch_turn_api_source(source),
            encoding="utf-8",
        )
    print(processor_path)
    print(manager_path)
    print(team_path)
    if turn_resources_path.exists():
        print(turn_resources_path)
    if turn_api_path.exists():
        print(turn_api_path)


if __name__ == "__main__":
    main()
