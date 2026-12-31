#!/usr/bin/env python3
"""Install the two-turn model-facing conversation window into Octop."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site


PACK_DIR = Path(__file__).resolve().parent
_MARKER = "# [octop conversation-window]"


def _replace_once(source: str, old: str, new: str, *, label: str) -> str:
    if old not in source:
        raise RuntimeError(f"conversation window anchor not found: {label}")
    return source.replace(old, new, 1)


def patch_manager_source(source: str) -> str:
    if _MARKER in source:
        return source

    source = _replace_once(
        source,
        "        from octop.infra.agents.middleware.octop_ui_offload import OctopUiOffloadMiddleware\n",
        "        from octop.infra.agents.middleware.octop_ui_offload import OctopUiOffloadMiddleware\n"
        + _MARKER
        + "\n"
        "        from octop.infra.agents.middleware.conversation_window import (\n"
        "            ConversationWindowMiddleware,\n"
        "        )\n",
        label="import",
    )
    source = _replace_once(
        source,
        "            ReasoningRequestMiddleware(),\n",
        "            ReasoningRequestMiddleware(),\n"
        "            ConversationWindowMiddleware(),\n",
        label="middleware",
    )
    return source


def main() -> None:
    site = octop_site()
    middleware_path = site / "infra/agents/middleware/conversation_window.py"
    manager_path = site / "infra/agents/manager.py"
    middleware_source = (PACK_DIR / "conversation_window.py").read_text(encoding="utf-8")
    manager_source = manager_path.read_text(encoding="utf-8")
    patched_manager = patch_manager_source(manager_source)

    changed: list[Path] = []
    if not middleware_path.exists() or middleware_path.read_text(encoding="utf-8") != middleware_source:
        changed.append(middleware_path)
    if patched_manager != manager_source:
        changed.append(manager_path)
    if not changed:
        print(middleware_path)
        return

    backup = backups_dir() / f"conversation-window-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    if manager_path.exists():
        shutil.copy2(manager_path, backup / "manager.py")

    middleware_path.parent.mkdir(parents=True, exist_ok=True)
    middleware_path.write_text(middleware_source, encoding="utf-8")
    manager_path.write_text(patched_manager, encoding="utf-8")
    print(middleware_path)


if __name__ == "__main__":
    main()
