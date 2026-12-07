#!/usr/bin/env python3
"""Bound synchronous peer calls so one Worker cannot block a conversation forever."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site


HARNESS_TEAM = octop_site().parent / "octop_harness" / "teams" / "team_manager.py"
DEFAULT_PEER_TIMEOUT_SECONDS = 120.0
DEFAULT_PEER_RECURSION_LIMIT = 60

HELPERS = '''\
PEER_TIMEOUT_ENV = "OCTOP_PEER_TIMEOUT_SECONDS"
PEER_RECURSION_ENV = "OCTOP_PEER_RECURSION_LIMIT"
DEFAULT_PEER_TIMEOUT_SECONDS = 120.0
DEFAULT_PEER_RECURSION_LIMIT = 60


def _peer_timeout_seconds() -> float:
    """Return the hard wall-clock limit for one synchronous peer call."""
    raw = os.environ.get(PEER_TIMEOUT_ENV)
    if raw is None:
        return DEFAULT_PEER_TIMEOUT_SECONDS
    try:
        value = float(raw)
    except ValueError:
        logger.warning("invalid %s=%r; using default", PEER_TIMEOUT_ENV, raw)
        return DEFAULT_PEER_TIMEOUT_SECONDS
    return value if value > 0 else 0.0


def _peer_recursion_limit() -> int:
    """Cap LangGraph steps for peer turns; zero disables the cap."""
    raw = os.environ.get(PEER_RECURSION_ENV)
    if raw is None:
        return DEFAULT_PEER_RECURSION_LIMIT
    try:
        value = int(raw)
    except ValueError:
        logger.warning("invalid %s=%r; using default", PEER_RECURSION_ENV, raw)
        return DEFAULT_PEER_RECURSION_LIMIT
    return value if value > 0 else 0
'''

OLD_RETURN = '''\
        return build_one_shot_request(
            user_id=user_id,
            agent_id=to_agent_id,
            text=message,
            source=source,
            thread_id=thread_id,
            session_key=session_key,
            configurable=extra or None,
        )
'''

NEW_RETURN = '''\
        request = build_one_shot_request(
            user_id=user_id,
            agent_id=to_agent_id,
            text=message,
            source=source,
            thread_id=thread_id,
            session_key=session_key,
            configurable=extra or None,
        )
        limit = _peer_recursion_limit()
        if limit > 0 and (request.recursion_limit is None or request.recursion_limit > limit):
            request.recursion_limit = limit
        return request
'''

OLD_CALL = '''\
        request, result = await self._invoke_peer(
            from_agent_id=from_agent_id,
            to_agent_id=to_agent_id,
            message=message,
            user_id=user_id,
            source=source,
            source_thread_id=source_thread_id,
            source_session_key=session_key,
        )
'''

NEW_CALL = '''\
        timeout = _peer_timeout_seconds()
        call = self._invoke_peer(
            from_agent_id=from_agent_id,
            to_agent_id=to_agent_id,
            message=message,
            user_id=user_id,
            source=source,
            source_thread_id=source_thread_id,
            source_session_key=session_key,
        )
        if timeout > 0:
            task = asyncio.create_task(call)
            done, _ = await asyncio.wait({task}, timeout=timeout)
            if task not in done:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:  # timeout cleanup must not mask the timeout
                    logger.debug(
                        "peer task raised during timeout cleanup: %s -> %s",
                        from_agent_id,
                        to_agent_id,
                        exc_info=True,
                    )
                logger.warning(
                    "peer call timed out after %ss: %s -> %s",
                    timeout,
                    from_agent_id,
                    to_agent_id,
                )
                return PeerResult(
                    mode="sync",
                    agent_id=to_agent_id,
                    name=self.peer_display_name(entry),
                    thread_id=(
                        derive_peer_thread_id(source_thread_id, to_agent_id)
                        if source_thread_id
                        else None
                    ),
                    status="timeout",
                    response=(
                        f"子任务在 {timeout:g} 秒内未完成，已自动中止。"
                        "请先向用户返回已完成的只读结果，并明确说明未完成的部分；"
                        "不要把超时当作完成。"
                    ),
                    message=f"peer timed out after {timeout:g}s",
                )
            request, result = task.result()
        else:
            request, result = await call
'''


def patch_team_manager_source(source: str) -> str:
    """Apply the peer timeout and recursion cap to harness TeamManager."""
    if "import asyncio\n" not in source:
        anchor = "import logging\n"
        if anchor not in source:
            raise RuntimeError("harness team_manager import anchor not found")
        source = source.replace(anchor, "import asyncio\n" + anchor, 1)
    if "import os\n" not in source:
        anchor = "import logging\n"
        if anchor not in source:
            raise RuntimeError("harness team_manager os import anchor not found")
        source = source.replace(anchor, anchor + "import os\n", 1)
    if "def _peer_timeout_seconds()" not in source:
        anchor = "logger = logging.getLogger(__name__)\n"
        if anchor not in source:
            raise RuntimeError("harness team_manager logger anchor not found")
        source = source.replace(anchor, anchor + "\n" + HELPERS, 1)
    if "request.recursion_limit = limit" not in source:
        if OLD_RETURN not in source:
            raise RuntimeError("harness team_manager request return anchor not found")
        source = source.replace(OLD_RETURN, NEW_RETURN, 1)
    if "_peer_timeout_seconds()" not in source:
        raise RuntimeError("peer timeout helper was not installed")
    if "status=\"timeout\"" not in source:
        if OLD_CALL not in source:
            raise RuntimeError("harness team_manager call_peer anchor not found")
        source = source.replace(OLD_CALL, NEW_CALL, 1)
    return source


def main() -> None:
    path = HARNESS_TEAM
    if not path.is_file():
        raise RuntimeError(f"harness TeamManager not found: {path}")
    original = path.read_text(encoding="utf-8")
    updated = patch_team_manager_source(original)
    if updated == original:
        print(path)
        return
    backup = backups_dir() / f"peer-budget-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, backup / path.name)
    path.write_text(updated, encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
