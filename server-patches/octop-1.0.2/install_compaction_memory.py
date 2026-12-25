#!/usr/bin/env python3
"""Install compaction-summary persistence into the active Octop release."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir

PACK_DIR = Path(__file__).resolve().parent

_MARKER = "# [octop compaction-memory]"
_INSTALL_BODY = (
    f'{_MARKER}\n'
    '            from octop_harness.middleware.compaction_memory import install_compaction_memory\n'
    '            mw = install_compaction_memory(\n'
    '                mw,\n'
    '                memory_runtime=getattr(self, "_memory_runtime", None),\n'
    '                agent_id=getattr(self, "_agent_id", None),\n'
    '            )\n'
)

_ANCHOR = "            mw = install_rolling_summary(mw)\n"
_ANCHOR_103 = (
    "            mw = build_configured_summarization_middleware("
    "orig_factory, args, factory_kwargs, self._config)\n"
)


def patch_agent_source(source: str) -> str:
    if _MARKER in source:
        return source
    anchor = _ANCHOR if _ANCHOR in source else _ANCHOR_103
    if anchor not in source:
        raise RuntimeError("install anchor missing")
    return source.replace(anchor, anchor + _INSTALL_BODY, 1)


def _harness_site(site: Path) -> Path:
    candidates = [
        site.parent / "octop_harness",
        site / ".." / "octop_harness",
    ]
    for candidate in candidates:
        resolved = candidate.resolve()
        if (resolved / "agent.py").exists():
            return resolved
    raise FileNotFoundError("octop_harness package not found next to octop site-packages")


def _octop_site() -> Path:
    from patch_paths import octop_site

    return octop_site()


def main() -> None:
    site = _octop_site()
    harness = _harness_site(site)
    agent_py = harness / "agent.py"
    module_py = harness / "middleware" / "compaction_memory.py"
    source = agent_py.read_text(encoding="utf-8")
    module_source = (PACK_DIR / "compaction_memory.py").read_text(encoding="utf-8")

    changed: dict[Path, str] = {}
    if _MARKER not in source:
        changed[agent_py] = patch_agent_source(source)
    if not module_py.exists() or module_py.read_text(encoding="utf-8") != module_source:
        changed[module_py] = module_source

    if not changed:
        print(agent_py)
        return

    backup = backups_dir() / f"compaction-memory-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    for target in changed:
        if target.exists():
            shutil.copy2(target, backup / target.name)

    for target, content in changed.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    print(agent_py)


if __name__ == "__main__":
    main()
