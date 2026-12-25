"""Remove deleted files from thread artifact indexes after successful tools."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from patch_paths import backups_dir, octop_site


def patch_artifact_source(source: str) -> str:
    if '"execute",\n    }\n)' in source:
        return source
    tool_anchor = '''        "mobile_screenshot",
    }
)'''
    tool_patch = '''        "mobile_screenshot",
        "execute",
    }
)'''
    if tool_anchor in source:
        source = source.replace(tool_anchor, tool_patch, 1)
    elif '"execute",' not in source:
        raise RuntimeError("thread artifact tool list anchor not found")

    regex_anchor = '''    r"(?:^|[\\s\\"'`])((?:outbound|inbound|generated)/[^\\s\\"'<>]+)",'''
    regex_patch = '''    r"(?:^|[\\s\\"'`/])((?:outbound|inbound|generated)/[^\\s\\"'<>]+)",'''
    if regex_anchor in source:
        source = source.replace(regex_anchor, regex_patch, 1)
    elif "((?:outbound|inbound|generated)/" not in source:
        raise RuntimeError("thread artifact path regex anchor not found")
    return source


def patch_middleware(source: str) -> str:
    if "_ARTIFACT_REMOVAL_TOOL_BASES" in source:
        return source

    anchor = 'logger = logging.getLogger(__name__)\n'
    if anchor not in source:
        raise RuntimeError("thread artifact logger anchor not found")
    source = source.replace(
        anchor,
        anchor
        + '\n_ARTIFACT_REMOVAL_TOOL_BASES = frozenset({"delete", "remove_file"})\n',
        1,
    )

    record_method = source.find("    def _record(")
    record_start = source.find(
        "        tool_call = request.tool_call\n",
        max(record_method, 0),
    )
    record_end = source.find("\n    def _", record_start)
    if record_method < 0 or record_start < 0 or record_end < 0:
        raise RuntimeError("thread artifact record block not found")
    old_record = source[record_start:record_end]
    workspace = (
        "self._artifact_workspace()"
        if "self._artifact_workspace()" in old_record
        else "self._workspace_dir"
    )
    producer = (
        "        agent_id = self._producer_agent_id()\n"
        if "agent_id = self._producer_agent_id()" in old_record
        else ""
    )
    append_agent = ", agent_id=agent_id" if producer else ""
    new_record = f'''        tool_call = request.tool_call
        name = str(tool_call.get("name") or "")
        base_name = name.rsplit("/", 1)[-1].lower()
        removing = base_name in _ARTIFACT_REMOVAL_TOOL_BASES
        if not removing and not is_artifact_tool_name(name):
            return
        thread_id = current_thread_id()
        if not thread_id:
            return
        raw_args = tool_call.get("args")
        paths = extract_artifact_paths(
            tool_name="write_file" if removing else name,
            args=raw_args if isinstance(raw_args, (str, Mapping)) else None,
            result=None if removing else result.content,
            workspace_dir={workspace},
        )
        if not paths:
            return
{producer}        room = peer_room_thread_id(thread_id)
        if removing:
            self._remove(thread_id, paths)
            if room:
                self._remove(room, paths)
            return
        self._append(thread_id, paths{append_agent})
        if room:
            self._append(room, paths{append_agent})
        self._maybe_record_pending_plan(thread_id, paths)
'''
    source = source[:record_start] + new_record + source[record_end:]

    append_anchor = '''    def _maybe_record_pending_plan(self, thread_id: str, paths: Sequence[str]) -> None:
'''
    remove_method = '''    def _remove(self, thread_id: str, paths: Sequence[str]) -> None:
        agent_id = self._producer_agent_id() if hasattr(self, "_producer_agent_id") else self._agent_id
        remover = getattr(self._threads, "remove_artifacts", None)
        if remover is None:
            return
        try:
            remover(
                thread_id,
                paths,
                agent_id=agent_id,
            )
        except Exception:
            logger.warning(
                "Failed to remove thread artifacts for %s",
                thread_id,
                exc_info=True,
            )

'''
    if append_anchor not in source:
        raise RuntimeError("thread artifact pending-plan anchor not found")
    return source.replace(append_anchor, remove_method + append_anchor, 1)


def patch_thread_repo(source: str) -> str:
    if "def remove_artifacts(" in source:
        return source
    anchor = '''    def delete(self, thread_id: str) -> None:
'''
    method = '''    def remove_artifacts(
        self,
        thread_id: str,
        paths: Sequence[str],
        *,
        agent_id: str = "",
    ) -> None:
        """Remove successful deletions from the thread's artifact index."""
        aid = (agent_id or "").strip()
        targets = {
            p.strip().replace("\\\\", "/")
            for p in paths
            if isinstance(p, str) and p.strip()
        }
        if not targets or not aid:
            return
        marker = f"/.octop/workspaces/{aid}/"

        def identity(path: str) -> str:
            normalized = path.strip().replace("\\\\", "/")
            marker_at = normalized.find(marker)
            return normalized[marker_at + len(marker) :] if marker_at >= 0 else normalized

        target_ids = {identity(path) for path in targets}
        with self._db.transaction() as conn:
            row = conn.execute(
                "SELECT artifacts FROM threads WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            if row is None:
                return
            current = parse_thread_artifacts(row["artifacts"])
            remaining = [
                artifact
                for artifact in current
                if not (
                    artifact.agent_id in {"", aid}
                    and identity(artifact.path) in target_ids
                )
            ]
            if remaining == current:
                return
            conn.execute(
                "UPDATE threads SET artifacts = ? WHERE thread_id = ?",
                (
                    json.dumps(serialize_thread_artifacts(remaining), ensure_ascii=False),
                    thread_id,
                ),
            )

'''
    if anchor not in source:
        raise RuntimeError("thread repo delete anchor not found")
    return source.replace(anchor, method + anchor, 1)


def main() -> None:
    site = octop_site()
    backup = backups_dir() / f"artifact-lifecycle-{time.strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True, exist_ok=True)

    targets = (
        (
            site / "infra/agents/threads/artifact.py",
            patch_artifact_source,
            "artifact.py",
        ),
        (
            site / "infra/agents/middleware/thread_artifacts.py",
            patch_middleware,
            "thread_artifacts.py",
        ),
        (
            site / "infra/db/repos/threads.py",
            patch_thread_repo,
            "threads.py",
        ),
    )
    for path, patcher, backup_name in targets:
        source = path.read_text(encoding="utf-8")
        shutil.copy2(path, backup / backup_name)
        path.write_text(patcher(source), encoding="utf-8")
        print(path)


if __name__ == "__main__":
    main()
