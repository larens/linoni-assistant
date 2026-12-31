#!/usr/bin/env python3
"""Enable token streaming for OpenAI-compatible harness models."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, site_packages


_MARKER = "# [octop streaming-models]"


def patch_factory_source(source: str) -> str:
    if _MARKER in source:
        return source
    old = '        "stream_usage": provider.stream_usage,\n'
    if old not in source:
        raise RuntimeError("streaming factory anchor not found")
    new = (
        old
        + _MARKER
        + "\n"
        + '        "streaming": True,\n'
    )
    return source.replace(old, new, 1)


def main() -> None:
    factory_path = site_packages() / "octop_harness/llm/factory.py"
    source = factory_path.read_text(encoding="utf-8")
    patched = patch_factory_source(source)
    if patched == source:
        print(factory_path)
        return

    backup = backups_dir() / f"streaming-models-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(factory_path, backup / "factory.py")
    factory_path.write_text(patched, encoding="utf-8")
    print(factory_path)


if __name__ == "__main__":
    main()
