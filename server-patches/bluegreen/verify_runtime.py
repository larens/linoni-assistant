#!/usr/bin/env python3
"""Verify post-start business workflows against an isolated candidate server."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote


MIN_FREE_BYTES = 2 * 1024**3
MIN_FREE_PERCENT = 10.0
CRON_REQUIRED_COLUMNS = frozenset(
    {
        "script_path",
        "script_lang",
        "script_source",
        "task_type",
        "consecutive_failures",
        "next_retry_at",
        "last_status",
        "last_error",
    }
)
USAGE_REQUIRED_COLUMNS = frozenset({"trace_id", "task_id", "run_id"})
CRON_MARKER = "octop-candidate-cron-ok"
WORKSPACE_SENTINEL = "runtime-closure.txt"


class AcceptanceFailure(RuntimeError):
    pass


def check_disk_capacity(
    path: Path,
    *,
    min_free_bytes: int = MIN_FREE_BYTES,
    min_free_percent: float = MIN_FREE_PERCENT,
) -> dict[str, Any]:
    if not path.exists():
        raise AcceptanceFailure(f"disk capacity path does not exist: {path}")
    usage = shutil.disk_usage(path)
    free_percent = usage.free / usage.total * 100 if usage.total else 0.0
    result = {
        "path": str(path),
        "total_bytes": usage.total,
        "free_bytes": usage.free,
        "free_percent": round(free_percent, 1),
        "min_free_bytes": min_free_bytes,
        "min_free_percent": min_free_percent,
    }
    if usage.free < min_free_bytes or free_percent < min_free_percent:
        raise AcceptanceFailure(
            f"insufficient disk capacity at {path}: "
            f"free={usage.free} bytes ({free_percent:.1f}%), "
            f"required>={min_free_bytes} bytes and {min_free_percent:.1f}%"
        )
    return result


def _decode(payload: bytes) -> Any:
    if not payload:
        return None
    text = payload.decode("utf-8", errors="replace")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _request(
    base_url: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    method: str | None = None,
    expected: frozenset[int] = frozenset({200}),
    timeout: int = 60,
) -> Any:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        base_url + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return _decode(response.read())
    except urllib.error.HTTPError as exc:
        payload = exc.read().decode("utf-8", errors="replace")
        if exc.code in expected:
            return _decode(payload.encode("utf-8"))
        raise AcceptanceFailure(
            f"{path}: HTTP {exc.code}: {payload[:800]}"
        ) from exc
    except urllib.error.URLError as exc:
        raise AcceptanceFailure(f"{path}: {exc}") from exc


def _login(base_url: str, username: str, password: str) -> str:
    payload = _request(
        base_url,
        "/api/auth/login",
        body={"username": username, "password": password},
    )
    if not isinstance(payload, dict) or not payload.get("access_token"):
        raise AcceptanceFailure(f"login failed for {username}: {payload}")
    return str(payload["access_token"])


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f'PRAGMA table_info("{table}")')}


def check_database_contract(db_path: Path) -> dict[str, Any]:
    uri = f"file:{quote(db_path.resolve().as_posix(), safe='/')}?mode=ro"
    try:
        with sqlite3.connect(uri, uri=True, timeout=30) as conn:
            quick_rows = [str(row[0]) for row in conn.execute("PRAGMA quick_check")]
            quick_check = quick_rows[0] if quick_rows else "missing"
            if quick_check != "ok":
                raise AcceptanceFailure(f"candidate database quick_check: {quick_rows[:10]}")
            for table, required in (
                ("cron_jobs", CRON_REQUIRED_COLUMNS),
                ("usage_log", USAGE_REQUIRED_COLUMNS),
            ):
                columns = _table_columns(conn, table)
                if not columns:
                    raise AcceptanceFailure(f"candidate database is missing table {table}")
                missing = sorted(required - columns)
                if missing:
                    raise AcceptanceFailure(
                        f"candidate database table {table} is missing columns: {missing}"
                    )
    except sqlite3.DatabaseError as exc:
        raise AcceptanceFailure(f"candidate database contract check failed: {exc}") from exc
    return {
        "quick_check": quick_check,
        "cron_jobs_required_columns": sorted(CRON_REQUIRED_COLUMNS),
        "usage_log_required_columns": sorted(USAGE_REQUIRED_COLUMNS),
    }


def check_cron_channel_contract() -> dict[str, Any]:
    try:
        from octop.infra.gateway.threads import ThreadRegistry
    except Exception as exc:
        raise AcceptanceFailure(f"could not import ThreadRegistry: {exc}") from exc
    channel = getattr(ThreadRegistry, "CHANNEL_CRON", None)
    is_virtual = getattr(ThreadRegistry, "is_virtual_channel", None)
    if channel != "cron" or not callable(is_virtual) or not is_virtual("cron"):
        raise AcceptanceFailure(
            "candidate runtime does not register the legacy cron channel as virtual"
        )
    return {"channel": channel, "virtual": True}


def create_memory_fixture(workspace_root: Path, agent_id: str) -> Path:
    workspace = workspace_root / ".octop" / "workspaces" / agent_id
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / WORKSPACE_SENTINEL).write_text(CRON_MARKER + "\n", encoding="utf-8")
    memory = workspace / ".octop" / "memory.sqlite"
    if memory.exists():
        return memory
    memory.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(memory) as conn:
        conn.executescript(
            """
            CREATE TABLE agent_candidate_atoms (
                id TEXT PRIMARY KEY,
                assertion TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE agent_candidate_atoms_fts USING fts5(id, assertion);
            INSERT INTO agent_candidate_atoms(id, assertion)
            VALUES ('atom-candidate-ok', 'memory');
            INSERT INTO agent_candidate_atoms_fts(id, assertion)
            VALUES ('atom-candidate-ok', 'memory');
            CREATE TABLE checkpoints (id INTEGER PRIMARY KEY);
            CREATE TABLE writes (id INTEGER PRIMARY KEY);
            """
        )
        conn.commit()
    return memory


def validate_backup_archive(
    archive: Path,
    *,
    expected_workspace: str | None = None,
) -> dict[str, Any]:
    if not archive.is_file():
        raise AcceptanceFailure(f"backup archive was not created: {archive}")
    try:
        with tarfile.open(archive, mode="r:gz") as handle:
            names = set(handle.getnames())
            if "manifest.json" not in names:
                raise AcceptanceFailure("backup archive is missing manifest.json")
            manifest_file = handle.extractfile("manifest.json")
            if manifest_file is None:
                raise AcceptanceFailure("backup archive manifest is unreadable")
            manifest = json.loads(manifest_file.read().decode("utf-8"))
            if not isinstance(manifest, dict):
                raise AcceptanceFailure("backup archive manifest is not a JSON object")
            db_member = str(manifest.get("db_file") or "db/octop.db")
            if db_member not in names:
                raise AcceptanceFailure(f"backup archive is missing {db_member}")
            if manifest.get("database_driver") != "sqlite":
                raise AcceptanceFailure(
                    f"backup archive database driver is {manifest.get('database_driver')!r}"
                )
            workspace_included = False
            if expected_workspace:
                workspace_member = (
                    f"workspaces/{expected_workspace}/{WORKSPACE_SENTINEL}"
                )
                workspace_included = workspace_member in names
                if not workspace_included:
                    raise AcceptanceFailure(
                        f"backup archive is missing workspace file: {workspace_member}"
                    )
    except (OSError, tarfile.TarError, json.JSONDecodeError) as exc:
        raise AcceptanceFailure(f"backup archive is unreadable: {exc}") from exc
    return {
        "name": archive.name,
        "bytes": archive.stat().st_size,
        "manifest_version": manifest.get("manifest_version"),
        "schema_version": manifest.get("schema_version"),
        "workspace_included": workspace_included,
    }


def run_memory_health(
    release: Path,
    workspace_root: Path,
    *,
    timeout: int = 120,
) -> dict[str, Any]:
    script = release / "ops" / "memory_health_check.py"
    if not script.is_file():
        raise AcceptanceFailure(f"candidate memory health script is missing: {script}")
    roots = workspace_root / ".octop" / "workspaces"
    with tempfile.TemporaryDirectory(prefix="octop-runtime-health-") as tmp:
        state_file = Path(tmp) / "health.json"
        alert_state = Path(tmp) / "alert.json"
        try:
            result = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    "--root",
                    str(roots),
                    "--skip-service-check",
                    "--state-file",
                    str(state_file),
                    "--alert-state-file",
                    str(alert_state),
                    "--alert-webhook",
                    "",
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AcceptanceFailure(
                f"candidate memory health timed out after {timeout}s"
            ) from exc
        if result.returncode != 0:
            raise AcceptanceFailure(
                "candidate memory health failed: "
                f"rc={result.returncode} stderr={result.stderr[-800:]} "
                f"stdout={result.stdout[-800:]}"
            )
        try:
            payload = json.loads(state_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise AcceptanceFailure(f"candidate memory health state is unreadable: {exc}") from exc
    if payload.get("ok") is not True or payload.get("errors"):
        raise AcceptanceFailure(f"candidate memory health is not clean: {payload}")
    databases = payload.get("databases") or []
    if not databases:
        raise AcceptanceFailure("candidate memory health found no memory.sqlite files")
    return {
        "ok": True,
        "database_count": len(databases),
        "warnings": payload.get("warnings") or [],
        "alerting_configured": bool((payload.get("alerting") or {}).get("configured")),
    }


def run_cron_closure(
    base_url: str,
    token: str,
    agent_id: str,
    *,
    timeout: int = 180,
) -> dict[str, Any]:
    session_key = f"{agent_id}:cron:candidate-{time.time_ns()}:dm"
    created = _request(
        base_url,
        f"/api/agents/{agent_id}/cron",
        token=token,
        body={
            "name": "candidate-runtime-closure",
            "trigger": "date:2099-01-01T00:00:00",
            "prompt": f'print("{CRON_MARKER}")',
            "session_key": session_key,
            "enabled": True,
            "task_type": "script",
            "script_lang": "python",
            "script_source": "inline",
            "mcp_servers": [],
        },
        expected=frozenset({201}),
    )
    if not isinstance(created, dict):
        raise AcceptanceFailure(f"cron create returned an unexpected payload: {created}")
    cron_id = str(created.get("id") or created.get("cron_id") or "")
    if not cron_id:
        raise AcceptanceFailure(f"cron create returned no id: {created}")

    try:
        _request(
            base_url,
            f"/api/agents/{agent_id}/cron/{cron_id}/run-now",
            token=token,
            body={},
            expected=frozenset({204}),
        )
        deadline = time.monotonic() + timeout
        row: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            current = _request(
                base_url,
                f"/api/agents/{agent_id}/cron/{cron_id}",
                token=token,
            )
            if isinstance(current, dict):
                row = current
                status = row.get("last_status")
                if status == "ok":
                    break
                if status == "error":
                    raise AcceptanceFailure(
                        f"candidate cron run failed: {row.get('last_error')}"
                    )
            time.sleep(2)
        else:
            raise AcceptanceFailure(
                f"candidate cron run did not finish within {timeout}s: {row}"
            )
        runs = _request(
            base_url,
            f"/api/agents/{agent_id}/cron/{cron_id}/runs?page=1&page_size=1",
            token=token,
        )
        items = runs.get("items") if isinstance(runs, dict) else None
        if not isinstance(items, list) or not items:
            raise AcceptanceFailure(f"candidate cron run history is empty: {runs}")
        run = items[0]
        if run.get("status") != "succeeded":
            raise AcceptanceFailure(f"candidate cron run did not succeed: {run}")
        summary = str(run.get("summary") or "")
        if CRON_MARKER not in summary:
            raise AcceptanceFailure(
                f"candidate cron run did not produce the expected response: {run}"
            )
        return {
            "cron_id": cron_id,
            "last_status": row.get("last_status"),
            "consecutive_failures": row.get("consecutive_failures"),
            "last_error": row.get("last_error"),
            "run_status": run.get("status"),
            "thread_id": run.get("thread_id"),
            "summary": summary,
        }
    finally:
        try:
            _request(
                base_url,
                f"/api/agents/{agent_id}/cron/{cron_id}",
                token=token,
                method="DELETE",
                expected=frozenset({204}),
            )
        except AcceptanceFailure:
            pass


def run_backup_closure(
    base_url: str,
    admin_token: str,
    home: Path,
    agent_id: str,
) -> dict[str, Any]:
    response = _request(
        base_url,
        "/api/admin/backup/create",
        token=admin_token,
        body={
            "include_config": False,
            "include_workspaces": True,
            "include_skill_packages": False,
            "include_plugins": False,
            "include_knowledge": False,
            "include_chats": False,
        },
        timeout=180,
    )
    if not isinstance(response, dict) or response.get("ok") is not True:
        raise AcceptanceFailure(f"candidate backup create failed: {response}")
    item = response.get("item")
    if not isinstance(item, dict) or not item.get("name"):
        raise AcceptanceFailure(f"candidate backup response has no archive name: {response}")
    archive = home / "backups" / str(item["name"])
    try:
        return validate_backup_archive(archive, expected_workspace=agent_id)
    finally:
        archive.unlink(missing_ok=True)


def run(
    base_url: str,
    credentials_path: Path,
    home: Path,
    release: Path,
    *,
    timeout: int = 180,
) -> dict[str, Any]:
    credentials = json.loads(credentials_path.read_text(encoding="utf-8"))
    agent_id = str(credentials.get("agent_id") or "")
    if not agent_id:
        raise AcceptanceFailure("candidate credentials do not include an agent id")
    workspace_root = Path(
        credentials.get("workspace_root") or home.parent / "workspace-root"
    )
    if not workspace_root.is_dir():
        raise AcceptanceFailure(f"candidate workspace root is missing: {workspace_root}")

    disk = check_disk_capacity(home)
    database = check_database_contract(home / "octop.db")
    channel = check_cron_channel_contract()
    memory_fixture = create_memory_fixture(workspace_root, agent_id)

    token = _login(
        base_url,
        str(credentials["username"]),
        str(credentials["password"]),
    )
    admin_username = credentials.get("admin_username")
    admin_password = credentials.get("admin_password")
    if not admin_username or not admin_password:
        raise AcceptanceFailure("candidate credentials do not include an admin login")
    admin_token = _login(base_url, str(admin_username), str(admin_password))

    cron = run_cron_closure(base_url, token, agent_id, timeout=timeout)
    backup = run_backup_closure(base_url, admin_token, home, agent_id)
    memory_health = run_memory_health(release, workspace_root, timeout=min(timeout, 120))
    return {
        "disk": disk,
        "database": database,
        "cron_channel": channel,
        "cron": cron,
        "backup": backup,
        "memory_health": memory_health,
        "memory_fixture": str(memory_fixture),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:18088")
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--check-disk-only", action="store_true")
    parser.add_argument("--disk-path", type=Path, default=Path("/opt/octop"))
    parser.add_argument("--min-free-gb", type=float, default=2.0)
    parser.add_argument("--min-free-percent", type=float, default=MIN_FREE_PERCENT)
    args = parser.parse_args()
    try:
        if args.check_disk_only:
            disk = check_disk_capacity(
                args.disk_path,
                min_free_bytes=int(args.min_free_gb * 1024**3),
                min_free_percent=args.min_free_percent,
            )
            print(json.dumps(disk, ensure_ascii=False))
            return 0
        if args.credentials is None or args.home is None or args.release is None:
            parser.error("--credentials, --home, and --release are required")
        result = run(
            args.base_url.rstrip("/"),
            args.credentials,
            args.home,
            args.release,
            timeout=args.timeout,
        )
    except AcceptanceFailure as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
