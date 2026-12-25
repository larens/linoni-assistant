from __future__ import annotations

import importlib.util
import io
import json
import sqlite3
import tarfile
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest.mock import patch

import verify_runtime
from prepare_candidate import _isolate_agent_workspaces


def _load_memory_health():
    candidates = (
        Path(__file__).parent / "ops/memory_health_check.py",
        Path(__file__).parent.parent / "ops/memory_health_check.py",
    )
    script = next(path for path in candidates if path.is_file())
    spec = importlib.util.spec_from_file_location("memory_health_check", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _add_bytes(handle: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    handle.addfile(info, io.BytesIO(data))


class RuntimeAcceptanceTest(unittest.TestCase):
    def test_disk_capacity_rejects_low_free_space(self) -> None:
        usage = namedtuple("usage", "total used free")
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(
                verify_runtime.shutil,
                "disk_usage",
                return_value=usage(100, 96, 4),
            ):
                with self.assertRaises(verify_runtime.AcceptanceFailure):
                    verify_runtime.check_disk_capacity(
                        Path(tmp),
                        min_free_bytes=10,
                        min_free_percent=10,
                    )
            with patch.object(
                verify_runtime.shutil,
                "disk_usage",
                return_value=usage(100, 50, 50),
            ):
                result = verify_runtime.check_disk_capacity(
                    Path(tmp),
                    min_free_bytes=10,
                    min_free_percent=10,
                )
                self.assertEqual(50, result["free_percent"])

    def test_database_contract_requires_cron_and_usage_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "octop.db"
            with sqlite3.connect(database) as conn:
                conn.execute(
                    "CREATE TABLE cron_jobs ("
                    "script_path TEXT, script_lang TEXT, script_source TEXT, "
                    "task_type TEXT, consecutive_failures INTEGER, "
                    "next_retry_at INTEGER, last_status TEXT, last_error TEXT)"
                )
                conn.execute(
                    "CREATE TABLE usage_log ("
                    "trace_id TEXT, task_id TEXT, run_id TEXT)"
                )
            result = verify_runtime.check_database_contract(database)
            self.assertEqual("ok", result["quick_check"])

            with sqlite3.connect(database) as conn:
                conn.execute("ALTER TABLE cron_jobs DROP COLUMN next_retry_at")
            with self.assertRaises(verify_runtime.AcceptanceFailure):
                verify_runtime.check_database_contract(database)

    def test_backup_archive_requires_manifest_database_and_memory_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "backup.tar.gz"
            manifest = json.dumps(
                {
                    "manifest_version": 1,
                    "schema_version": 42,
                    "db_file": "db/octop.db",
                    "database_driver": "sqlite",
                }
            ).encode("utf-8")
            with tarfile.open(archive, mode="w:gz") as handle:
                _add_bytes(handle, "manifest.json", manifest)
                _add_bytes(handle, "db/octop.db", b"sqlite")
                _add_bytes(
                    handle,
                    "workspaces/AGENT/runtime-closure.txt",
                    b"ok",
                )
            result = verify_runtime.validate_backup_archive(
                archive,
                expected_workspace="AGENT",
            )
            self.assertTrue(result["workspace_included"])

            broken = Path(tmp) / "broken.tar.gz"
            with tarfile.open(broken, mode="w:gz") as handle:
                _add_bytes(handle, "manifest.json", manifest)
            with self.assertRaises(verify_runtime.AcceptanceFailure):
                verify_runtime.validate_backup_archive(broken)

    def test_memory_fixture_passes_candidate_health_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            workspace_root = Path(tmp) / "workspace-root"
            memory = verify_runtime.create_memory_fixture(workspace_root, "AGENT")
            result = _load_memory_health()._check_database(memory)
            self.assertTrue(result["ok"], result)

    def test_workspace_isolation_rewrites_local_backend(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "octop.db"
            workspace_root = root / "workspace-root"
            with sqlite3.connect(database) as conn:
                conn.execute("CREATE TABLE agents (agent_id TEXT, config_json TEXT)")
                conn.execute(
                    "INSERT INTO agents(agent_id, config_json) VALUES (?, ?)",
                    (
                        "AGENT",
                        json.dumps(
                            {
                                "workspace_dir": "/.octop/workspaces/AGENT",
                                "backend": {
                                    "type": "local_shell",
                                    "virtual_mode": True,
                                    "root_dir": "/data/agent-workspace",
                                },
                            }
                        ),
                    ),
                )
            _isolate_agent_workspaces(database, workspace_root)
            with sqlite3.connect(database) as conn:
                config = json.loads(
                    conn.execute(
                        "SELECT config_json FROM agents WHERE agent_id = 'AGENT'"
                    ).fetchone()[0]
                )
            self.assertEqual(
                str(workspace_root),
                config["backend"]["root_dir"],
            )
            self.assertEqual(
                "/.octop/workspaces/AGENT",
                config["workspace_dir"],
            )
            self.assertTrue(
                (workspace_root / ".octop/workspaces/AGENT").is_dir()
            )


if __name__ == "__main__":
    unittest.main()
