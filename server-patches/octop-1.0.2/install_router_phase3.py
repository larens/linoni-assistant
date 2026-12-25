#!/usr/bin/env python3
"""Install the bounded read-only Router Worker introduced by Phase 3."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site


PACK_DIR = Path(__file__).resolve().parent


def _replace(
    source: str,
    *,
    marker: str,
    old: str,
    new: str,
    label: str,
) -> str:
    if marker in source:
        return source
    if old not in source:
        raise RuntimeError(f"{label} anchor not found")
    return source.replace(old, new, 1)


def patch_thread_registry(source: str) -> str:
    source = _replace(
        source,
        marker='CHANNEL_WORKER = "worker"',
        old='    CHANNEL_MCP = "mcp"\n',
        new='    CHANNEL_MCP = "mcp"\n    CHANNEL_WORKER = "worker"\n',
        label="thread registry worker channel",
    )
    if "cls.CHANNEL_WORKER," not in source:
        if "            cls.CHANNEL_CRON,\n        }" in source:
            source = source.replace(
                "            cls.CHANNEL_CRON,\n        }",
                "            cls.CHANNEL_CRON,\n            cls.CHANNEL_WORKER,\n        }",
                1,
            )
        elif "            cls.CHANNEL_MCP,\n        }" in source:
            source = source.replace(
                "            cls.CHANNEL_MCP,\n        }",
                "            cls.CHANNEL_MCP,\n            cls.CHANNEL_WORKER,\n        }",
                1,
            )
        else:
            raise RuntimeError("thread registry virtual channel anchor not found")
    worker_method = """\
    @staticmethod
    def worker_key(*, agent_id: str, context_key: str) -> str:
        \"\"\"Return the hidden Thread key shared by a Worker task and its follow-ups.\"\"\"
        return ThreadRegistry.make_key(
            agent_id=agent_id,
            channel_type=ThreadRegistry.CHANNEL_WORKER,
            channel_subject_id=context_key,
        )

"""
    init_anchor = (
        "    def __init__(self, *, session_repo: SessionRepo, thread_repo: ThreadRepo)"
        " -> None:\n"
    )
    if "def worker_key(*, agent_id: str, context_key: str)" not in source:
        start = source.find("    @staticmethod\n    def worker_key(")
        if start != -1:
            end = source.find(init_anchor, start)
            if end == -1:
                raise RuntimeError("thread registry worker key end anchor not found")
            source = source[:start] + worker_method + source[end:]
        else:
            if init_anchor not in source:
                raise RuntimeError("thread registry worker key anchor not found")
            source = source.replace(init_anchor, worker_method + init_anchor, 1)
    source = _replace(
        source,
        marker="exclude_channel_types=(self.CHANNEL_WORKER,)",
        old="""\
    def list_threads(self, *, agent_id: str, user_id: int, limit: int = 50) -> list[ThreadRow]:
        return self._threads.list_by_agent_user(agent_id=agent_id, user_id=user_id, limit=limit)
""",
        new="""\
    def list_threads(self, *, agent_id: str, user_id: int, limit: int = 50) -> list[ThreadRow]:
        return self._threads.list_by_agent_user(
            agent_id=agent_id,
            user_id=user_id,
            limit=limit,
            exclude_channel_types=(self.CHANNEL_WORKER,),
        )
""",
        label="thread registry hidden worker listing",
    )
    return source


def patch_thread_repo(source: str) -> str:
    source = _replace(
        source,
        marker="from typing import Any\n",
        old="from dataclasses import dataclass, field\n",
        new="from dataclasses import dataclass, field\nfrom typing import Any\n",
        label="thread repo typing import",
    )
    return _replace(
        source,
        marker="exclude_channel_types: tuple[str, ...] = ()",
        old="""\
    def list_by_agent_user(
        self, *, agent_id: str, user_id: int, limit: int = 50
    ) -> list[ThreadRow]:
        with self._db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM threads WHERE agent_id = ? AND user_id = ? "
                "ORDER BY pinned DESC, "
                "CASE WHEN last_active > 0 THEN last_active ELSE created_at END DESC, "
                "thread_id DESC LIMIT ?",
                (agent_id, user_id, limit),
            ).fetchall()
        return map_rows(rows, ThreadRow)
""",
        new="""\
    def list_by_agent_user(
        self,
        *,
        agent_id: str,
        user_id: int,
        limit: int = 50,
        exclude_channel_types: tuple[str, ...] = (),
    ) -> list[ThreadRow]:
        clauses = ["agent_id = ?", "user_id = ?"]
        params: list[Any] = [agent_id, user_id]
        if exclude_channel_types:
            placeholders = ", ".join("?" for _ in exclude_channel_types)
            clauses.append(f"channel_type NOT IN ({placeholders})")
            params.extend(exclude_channel_types)
        params.append(limit)
        with self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM threads WHERE {' AND '.join(clauses)} "
                "ORDER BY pinned DESC, "
                "CASE WHEN last_active > 0 THEN last_active ELSE created_at END DESC, "
                "thread_id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return map_rows(rows, ThreadRow)
""",
        label="thread repo worker exclusion",
    )


def patch_message_keys(source: str) -> str:
    return _replace(
        source,
        marker="ThreadRegistry.CHANNEL_WORKER,",
        old="        ThreadRegistry.CHANNEL_MCP,\n    ):",
        new="        ThreadRegistry.CHANNEL_MCP,\n        ThreadRegistry.CHANNEL_WORKER,\n    ):",
        label="worker user attribution",
    )


def patch_processor(source: str) -> str:
    if "def _sync_and_resolve_conversation_mode(" in source or (
        "outcome: dict[str, Any] | None = None" in source
    ):
        return _patch_processor_103(source)
    source = _replace(
        source,
        marker='usage_source = str(meta.get("usage_source") or "chat")',
        old="""\
        im_meta = session_metadata_from_message(msg)
        meta = msg.metadata or {}
        locale = resolve_user_locale(
""",
        new="""\
        im_meta = session_metadata_from_message(msg)
        meta = msg.metadata or {}
        usage_source = str(meta.get("usage_source") or "chat")
        usage_trace_id = str(meta.get("trace_id") or "").strip() or None
        usage_task_id = str(meta.get("task_id") or "").strip() or None
        usage_run_id = str(meta.get("run_id") or "").strip() or None
        locale = resolve_user_locale(
""",
        label="processor usage attribution state",
    )
    source = _replace(
        source,
        marker="task_id=usage_task_id,",
        old="""\
            self._record_turn_usage(
                agent_id=agent_id,
                user_id=user_id,
                thread_id=thread_id,
                usage=usage_tracker.usage,
            )
""",
        new="""\
            self._record_turn_usage(
                agent_id=agent_id,
                user_id=user_id,
                thread_id=thread_id,
                usage=usage_tracker.usage,
                source=usage_source,
                trace_id=usage_trace_id,
                task_id=usage_task_id,
                run_id=usage_run_id,
            )
""",
        label="processor worker usage call",
    )
    source = _replace(
        source,
        marker="run_id: str | None = None,\n    ) -> None:\n        if self._usage_repo",
        old="""\
    def _record_turn_usage(
        self,
        *,
        agent_id: str,
        user_id: int,
        thread_id: str,
        usage: dict[str, Any] | None,
    ) -> None:
        if self._usage_repo is None or not usage:
            return
        record_turn_usage(
            self._usage_repo,
            agent_id=agent_id,
            user_id=user_id,
            thread_id=thread_id,
            usage=usage,
        )
""",
        new="""\
    def _record_turn_usage(
        self,
        *,
        agent_id: str,
        user_id: int,
        thread_id: str,
        usage: dict[str, Any] | None,
        source: str = "chat",
        trace_id: str | None = None,
        task_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        if self._usage_repo is None or not usage:
            return
        record_turn_usage(
            self._usage_repo,
            agent_id=agent_id,
            user_id=user_id,
            thread_id=thread_id,
            usage=usage,
            source=source,
            trace_id=trace_id,
            task_id=task_id,
            run_id=run_id,
        )
""",
        label="processor usage attribution method",
    )
    return source


def _patch_processor_103(source: str) -> str:
    if "trace_id=trace_id," not in source:
        anchor = (
            "        usage: dict[str, Any] | None,\n"
            "        model_ref: str | None = None,\n"
        )
        if anchor not in source:
            raise RuntimeError("processor 1.0.3 usage method anchor not found")
        source = source.replace(
            anchor,
            "        usage: dict[str, Any] | None,\n"
            '        source: str = "chat",\n'
            "        trace_id: str | None = None,\n"
            "        task_id: str | None = None,\n"
            "        run_id: str | None = None,\n"
            "        model_ref: str | None = None,\n",
            1,
        )
        record_anchor = (
            "            usage=usage or {},\n"
            "            outcome=outcome,\n"
            "            expected_turn=expected_turn,\n"
        )
        if record_anchor not in source:
            raise RuntimeError("processor 1.0.3 record_turn_usage anchor not found")
        source = source.replace(
            record_anchor,
            "            usage=usage or {},\n"
            "            source=source,\n"
            "            trace_id=trace_id,\n"
            "            task_id=task_id,\n"
            "            run_id=run_id,\n"
            "            outcome=outcome,\n"
            "            expected_turn=expected_turn,\n",
            1,
        )
    if "usage_source: str = \"chat\"," not in source:
        begin_anchor = (
            "    async def _begin_chat(\n"
            '        self, agent_id: str, thread_id: str, user_id: int, *, turn_id: str = "", resume: str = ""\n'
            "    ) -> ChatTurn:\n"
        )
        if begin_anchor not in source:
            raise RuntimeError("processor 1.0.3 _begin_chat anchor not found")
        source = source.replace(
            begin_anchor,
            "    async def _begin_chat(\n"
            "        self,\n"
            "        agent_id: str,\n"
            "        thread_id: str,\n"
            "        user_id: int,\n"
            "        *,\n"
            '        turn_id: str = "",\n'
            '        resume: str = "",\n'
            '        usage_source: str = "chat",\n'
            "        usage_trace_id: str | None = None,\n"
            "        usage_task_id: str | None = None,\n"
            "        usage_run_id: str | None = None,\n"
            "    ) -> ChatTurn:\n",
            1,
        )
        turn_anchor = (
            "        turn = ChatTurn(\n"
            "            turn_id or new_ulid(),\n"
            "            agent_id,\n"
            "            thread_id,\n"
            "            user_id,\n"
            "            expected if isinstance(expected, str) else None,\n"
            "        )\n"
        )
        if turn_anchor not in source:
            raise RuntimeError("processor 1.0.3 ChatTurn anchor not found")
        source = source.replace(
            turn_anchor,
            turn_anchor
            + "        turn.usage_source = usage_source\n"
            + "        turn.usage_trace_id = usage_trace_id\n"
            + "        turn.usage_task_id = usage_task_id\n"
            + "        turn.usage_run_id = usage_run_id\n",
            1,
        )
    if 'getattr(turn, "usage_source"' not in source:
        anchor_with_outcome = (
            "                    usage=turn.usage.usage,\n"
            "                    outcome=turn.result,\n"
        )
        replacement_with_outcome = (
            "                    usage=turn.usage.usage,\n"
            '                    source=getattr(turn, "usage_source", "chat"),\n'
            '                    trace_id=getattr(turn, "usage_trace_id", None),\n'
            '                    task_id=getattr(turn, "usage_task_id", None),\n'
            '                    run_id=getattr(turn, "usage_run_id", None),\n'
            "                    outcome=turn.result,\n"
        )
        anchor_without_outcome = (
            "                        usage=turn.usage.usage,\n"
            "                    )\n"
        )
        replacement_without_outcome = (
            "                        usage=turn.usage.usage,\n"
            '                        source=getattr(turn, "usage_source", "chat"),\n'
            '                        trace_id=getattr(turn, "usage_trace_id", None),\n'
            '                        task_id=getattr(turn, "usage_task_id", None),\n'
            '                        run_id=getattr(turn, "usage_run_id", None),\n'
            "                    )\n"
        )
        if anchor_with_outcome not in source or anchor_without_outcome not in source:
            raise RuntimeError("processor 1.0.3 finish_chat usage anchor not found")
        source = source.replace(
            anchor_with_outcome, replacement_with_outcome, 1
        ).replace(anchor_without_outcome, replacement_without_outcome, 1)
    if "usage_source=str(meta.get(\"usage_source\") or \"chat\")" not in source:
        begin_call = (
            "        turn = await self._begin_chat(\n"
            "            agent_id,\n"
            "            thread_id,\n"
            "            user_id,\n"
            '            turn_id=str(meta.get("_turn_id") or ""),\n'
            '            resume=str(meta.get("_resume_of") or ""),\n'
            "        )\n"
        )
        if begin_call not in source:
            raise RuntimeError("processor 1.0.3 dashboard _begin_chat anchor not found")
        source = source.replace(
            begin_call,
            "        turn = await self._begin_chat(\n"
            "            agent_id,\n"
            "            thread_id,\n"
            "            user_id,\n"
            '            turn_id=str(meta.get("_turn_id") or ""),\n'
            '            resume=str(meta.get("_resume_of") or ""),\n'
            '            usage_source=str(meta.get("usage_source") or "chat"),\n'
            '            usage_trace_id=str(meta.get("trace_id") or "").strip() or None,\n'
            '            usage_task_id=str(meta.get("task_id") or "").strip() or None,\n'
            '            usage_run_id=str(meta.get("run_id") or "").strip() or None,\n'
            "        )\n",
            1,
        )
        call_anchor = "        turn = await self._begin_chat(agent_id, thread_id, user_id)\n"
        if call_anchor in source:
            meta_anchor = (
                "        im_meta = session_metadata_from_message(msg)\n"
                "\n"
                "        cmd = parse_slash(msg.text)\n"
            )
            if meta_anchor not in source:
                raise RuntimeError("processor 1.0.3 __call__ meta anchor not found")
            source = source.replace(
                meta_anchor,
                "        im_meta = session_metadata_from_message(msg)\n"
                "        meta = msg.metadata or {}\n"
                '        usage_source = str(meta.get("usage_source") or "chat")\n'
                '        usage_trace_id = str(meta.get("trace_id") or "").strip() or None\n'
                '        usage_task_id = str(meta.get("task_id") or "").strip() or None\n'
                '        usage_run_id = str(meta.get("run_id") or "").strip() or None\n'
                "\n"
                "        cmd = parse_slash(msg.text)\n",
                1,
            )
            source = source.replace(
                call_anchor,
                "        turn = await self._begin_chat(\n"
                "            agent_id,\n"
                "            thread_id,\n"
                "            user_id,\n"
                "            usage_source=usage_source,\n"
                "            usage_trace_id=usage_trace_id,\n"
                "            usage_task_id=usage_task_id,\n"
                "            usage_run_id=usage_run_id,\n"
                "        )\n",
                1,
            )
    return source


def _patch_server_103(source: str) -> str:
    if "router_worker_service: Any | None = None" not in source:
        anchor = "    bridge_manager: Any | None = None\n"
        if anchor not in source:
            raise RuntimeError("server 1.0.3 AppRuntime anchor not found")
        source = source.replace(
            anchor,
            anchor + "    router_worker_service: Any | None = None\n",
            1,
        )
    if "self.router_worker_service.retarget_services(services)" not in source:
        anchor = (
            "        if self.trajectory_service is not None:\n"
            "            from octop.infra.history.trajectory.store import TrajectoryStore  # noqa: PLC0415\n"
            "\n"
            "            self.trajectory_service.replace_store(TrajectoryStore(services.trajectory_event_repo))\n"
        )
        if anchor not in source:
            raise RuntimeError("server 1.0.3 replace_services anchor not found")
        source = source.replace(
            anchor,
            anchor
            + "        if self.router_worker_service is not None:\n"
            + "            self.router_worker_service.retarget_services(services)\n",
            1,
        )
    if "router_worker_service = RouterWorkerService(self)" not in source:
        anchor = "            bridge_manager=bridge_mgr,\n        )\n"
        if anchor not in source:
            raise RuntimeError("server 1.0.3 AppRuntime construction anchor not found")
        source = source.replace(
            anchor,
            anchor
            + "        from octop.infra.conversation.orchestrator import RouterWorkerService  # noqa: PLC0415\n"
            + "\n"
            + "        router_worker_service = RouterWorkerService(self)\n"
            + "        self.app_runtime.router_worker_service = router_worker_service\n"
            + "        await router_worker_service.start()\n",
            1,
        )
    if "rt.router_worker_service.shutdown()" not in source:
        anchor = "                await rt.proactive_scheduler.shutdown()\n"
        if anchor not in source:
            raise RuntimeError("server 1.0.3 teardown anchor not found")
        source = source.replace(
            anchor,
            "                if getattr(rt, \"router_worker_service\", None) is not None:\n"
            "                    await rt.router_worker_service.shutdown()\n"
            + anchor,
            1,
        )
    return source


def patch_server(source: str) -> str:
    if "thread_message_repo=self.services.repos.thread_message_repo" in source:
        return _patch_server_103(source)
    source = _replace(
        source,
        marker="router_worker_service: Any | None = None",
        old="    bridge_manager: Any | None = None\n",
        new="    bridge_manager: Any | None = None\n    router_worker_service: Any | None = None\n",
        label="server worker runtime field",
    )
    source = _replace(
        source,
        marker="self.router_worker_service.retarget_services(services)",
        old="""\
        if self.trajectory_service is not None:
            from octop.infra.history.trajectory.store import TrajectoryStore  # noqa: PLC0415

            self.trajectory_service.replace_store(TrajectoryStore(services.trajectory_event_repo))
""",
        new="""\
        if self.trajectory_service is not None:
            from octop.infra.history.trajectory.store import TrajectoryStore  # noqa: PLC0415

            self.trajectory_service.replace_store(TrajectoryStore(services.trajectory_event_repo))
        if self.router_worker_service is not None:
            self.router_worker_service.retarget_services(services)
""",
        label="server worker runtime rebind",
    )
    source = _replace(
        source,
        marker="router_worker_service = RouterWorkerService(self)",
        old="""\
        self.app_runtime = AppRuntime(
            agent_registry=registry,
            gateway=gateway,
            cron_manager=cron_mgr,
            user_manager=user_mgr,
            proactive_scheduler=proactive_scheduler,
            trajectory_service=trajectory_service,
            history_archive=history_archive,
            bridge_manager=bridge_mgr,
        )
""",
        new="""\
        self.app_runtime = AppRuntime(
            agent_registry=registry,
            gateway=gateway,
            cron_manager=cron_mgr,
            user_manager=user_mgr,
            proactive_scheduler=proactive_scheduler,
            trajectory_service=trajectory_service,
            history_archive=history_archive,
            bridge_manager=bridge_mgr,
        )
        from octop.infra.conversation.orchestrator import RouterWorkerService  # noqa: PLC0415

        router_worker_service = RouterWorkerService(self)
        self.app_runtime.router_worker_service = router_worker_service
        await router_worker_service.start()
""",
        label="server worker startup",
    )
    return _replace(
        source,
        marker="await rt.router_worker_service.shutdown()",
        old="""\
            if self.app_runtime is not None:
                rt = self.app_runtime
                await rt.proactive_scheduler.shutdown()
""",
        new="""\
            if self.app_runtime is not None:
                rt = self.app_runtime
                if rt.router_worker_service is not None:
                    await rt.router_worker_service.shutdown()
                await rt.proactive_scheduler.shutdown()
""",
        label="server worker shutdown",
    )


def main() -> None:
    site = octop_site()
    source_paths = {
        site / "infra/gateway/threads.py": patch_thread_registry,
        site / "infra/db/repos/threads.py": patch_thread_repo,
        site / "infra/gateway/process/message_keys.py": patch_message_keys,
        site / "infra/gateway/process/processor.py": patch_processor,
        site / "infra/server.py": patch_server,
    }
    source_updates = {
        path: patcher(path.read_text(encoding="utf-8"))
        for path, patcher in source_paths.items()
    }
    module_targets = {
        site / "infra/conversation/service.py": PACK_DIR / "router_phase0_service.py",
        site / "api/routers/conversation_router.py": PACK_DIR / "router_phase0_api.py",
        site / "infra/conversation/orchestrator.py": PACK_DIR
        / "router_phase3_orchestrator.py",
    }
    changed_modules = {
        target: source
        for target, source in module_targets.items()
        if not target.exists() or target.read_bytes() != source.read_bytes()
    }
    changed_sources = {
        path: patched
        for path, patched in source_updates.items()
        if patched != path.read_text(encoding="utf-8")
    }
    if not changed_modules and not changed_sources:
        print(site / "infra/conversation/orchestrator.py")
        return

    backup = backups_dir() / f"router-phase3-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    for path in changed_sources:
        shutil.copy2(path, backup / path.name)
    for target in changed_modules:
        if target.exists():
            shutil.copy2(target, backup / target.name)
    for target, source in changed_modules.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    for path, patched in changed_sources.items():
        path.write_text(patched, encoding="utf-8")
    print(site / "infra/conversation/orchestrator.py")


if __name__ == "__main__":
    main()
