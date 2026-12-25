"""Install consistent SQLite snapshots for memory databases in system backups."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site


def _replace_required(source: str, old: str, new: str, anchor: str) -> str:
    if new in source:
        return source
    if old not in source:
        raise RuntimeError(f"system_archive.py anchor not found: {anchor}")
    return source.replace(old, new, 1)


def patch_system_archive(source: str) -> str:
    if "snapshot_memory_db: bool = False" in source:
        return source

    source = _replace_required(
        source,
        '_MIGRATION_VERSION_SUFFIX = "-migrated-from-lightclaw"\n',
        '_MIGRATION_VERSION_SUFFIX = "-migrated-from-lightclaw"\n'
        '_MEMORY_DB_NAME = "memory.sqlite"\n'
        "_MEMORY_DB_SIDECARS = frozenset(\n"
        "    {\n"
        '        f"{_MEMORY_DB_NAME}-journal",\n'
        '        f"{_MEMORY_DB_NAME}-shm",\n'
        '        f"{_MEMORY_DB_NAME}-wal",\n'
        "    }\n"
        ")\n",
        "memory database constants",
    )
    source = _replace_required(
        source,
        "    if any(part in _SKIP_DIR_NAMES for part in rel.parts):\n"
        "        return True\n"
        "    return skip_chats and is_chat_workspace_rel(\n",
        "    if any(part in _SKIP_DIR_NAMES for part in rel.parts):\n"
        "        return True\n"
        "    if skip_chats and rel.name in _MEMORY_DB_SIDECARS:\n"
        "        return True\n"
        "    return skip_chats and is_chat_workspace_rel(\n",
        "_should_skip_path memory sidecars",
    )
    source = _replace_required(
        source,
        "    skip_chats: bool,\n"
        '    system_files_path: str = "",\n'
        ") -> None:\n"
        "    if not src.is_dir():\n"
        "        return\n",
        "    skip_chats: bool,\n"
        '    system_files_path: str = "",\n'
        "    snapshot_memory_db: bool = False,\n"
        "    scratch_dir: Path | None = None,\n"
        ") -> None:\n"
        "    if not src.is_dir():\n"
        "        return\n"
        "    if snapshot_memory_db and scratch_dir is None:\n"
        '        raise ValueError("scratch_dir is required when snapshot_memory_db is enabled")\n',
        "_add_dir signature",
    )
    source = _replace_required(
        source,
        "        if _should_skip_path(\n"
        "            rel,\n"
        "            skip_chats=skip_chats,\n"
        "            system_files_path=system_files_path,\n"
        "        ):\n"
        "            continue\n"
        '        tf.add(path, arcname=f"{arc_root}/{rel.as_posix()}")\n',
        "        if _should_skip_path(\n"
        "            rel,\n"
        "            skip_chats=skip_chats,\n"
        "            system_files_path=system_files_path,\n"
        "        ):\n"
        "            continue\n"
        "        if snapshot_memory_db and path.name in _MEMORY_DB_SIDECARS:\n"
        "            continue\n"
        "        if snapshot_memory_db and path.name == _MEMORY_DB_NAME:\n"
        "            assert scratch_dir is not None\n"
        "            snapshot = scratch_dir / rel\n"
        "            snapshot_sqlite_file(path, snapshot)\n"
        '            tf.add(snapshot, arcname=f"{arc_root}/{rel.as_posix()}")\n'
        "            continue\n"
        '        tf.add(path, arcname=f"{arc_root}/{rel.as_posix()}")\n',
        "_add_dir memory snapshot",
    )
    source = _replace_required(
        source,
        "                            _add_dir(\n"
        "                                tf,\n"
        "                                ws,\n"
        '                                f"{_WORKSPACES_DIR}/{agent_id}",\n'
        "                                skip_chats=not include_chats,\n"
        "                                system_files_path=_system_files_path_from_row(row),\n"
        "                            )\n",
        "                            _add_dir(\n"
        "                                tf,\n"
        "                                ws,\n"
        '                                f"{_WORKSPACES_DIR}/{agent_id}",\n'
        "                                skip_chats=not include_chats,\n"
        "                                system_files_path=_system_files_path_from_row(row),\n"
        "                                snapshot_memory_db=True,\n"
        '                                scratch_dir=root / "_memory_snapshots" / agent_id,\n'
        "                            )\n",
        "workspace snapshot call",
    )
    source = _replace_required(
        source,
        "            shutil.copy2(src_file, dest)\n"
        "            restored_workspaces += 1\n",
        "            if dest.name == _MEMORY_DB_NAME:\n"
        '                for suffix in ("-journal", "-shm", "-wal"):\n'
        "                    dest.with_name(dest.name + suffix).unlink(missing_ok=True)\n"
        "            shutil.copy2(src_file, dest)\n"
        "            restored_workspaces += 1\n",
        "workspace restore sidecar cleanup",
    )
    return source


def main() -> None:
    target = octop_site() / "infra/backup/system_archive.py"
    backup = backups_dir() / f"memory-backup-safety-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, backup / target.name)
    original = target.read_text(encoding="utf-8")
    patched = patch_system_archive(original)
    if patched != original:
        target.write_text(patched, encoding="utf-8")
    print(target)


if __name__ == "__main__":
    main()
