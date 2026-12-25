#!/usr/bin/env python3
"""Build redacted work/profile observations from Magpie session history.

This is intentionally a dry-run-first tool. It reads only the configured
project roots, never writes raw conversations, and does not upload anything.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator


MAGPIE_DB = Path("~/.cache/magpie/said-v3.db").expanduser()
MAGPIE_CHAT_URL = "http://127.0.0.1:3425/v1/chat/completions"
DEFAULT_MODEL = "llm/xiaomi/mimo-v2.6-flash"
DEFAULT_CONFIG = Path(__file__).with_name("magpie_work_profile_projects.json")
DEFAULT_OUTPUT = Path("~/.local/state/octop-work-profile/observations.json").expanduser()

_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key)\s*[:=]\s*[^\s,;]{4,}"),
    re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"),
)

_PROMPT = """\
你是一个谨慎的长期画像整理器。输入是用户与 AI 在某个项目里的脱敏会话摘要。

目标：只提炼“用户本人”的项目重点、决策方式、协作偏好和反复出现的判断习惯。
不要提炼 AI 的观点，不要把 AI 生成的方案当成用户偏好，不要猜测心理或人格。

要求：
- 只输出有会话证据支持的观察；证据不足就不写。
- 一条观察只表达一个事实或模式，尽量具体。
- 至少两次出现，或有一次明确选择/纠正，才可称为“偏好/习惯”；否则用“这次倾向于”。
- 不写客户名、内部域名、账号、密钥、价格明细、代码实现细节。
- kind 只能是 project_focus / decision_style / collaboration / interest。
- confidence 只能是 low / medium / high。
- 3-6 条观察，中文，单条不超过 70 字。
- 输出 JSON，不要 Markdown。

输出格式：
{"observations":[{"kind":"collaboration","assertion":"...","confidence":"medium"}]}

项目：{project}
会话摘要：
{digest}
"""


@dataclass(frozen=True)
class Session:
    key: str
    path: Path
    root: str
    modified: float


def _load_roots(path: Path) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    roots = payload.get("roots")
    if not isinstance(roots, list) or not all(isinstance(item, str) for item in roots):
        raise ValueError("config must contain a string array named 'roots'")
    return [os.path.normpath(os.path.expanduser(item)) for item in roots]


def _matching_root(cwd: str, roots: list[str]) -> str | None:
    for root in roots:
        if cwd == root or cwd.startswith(root + os.sep):
            return root
    return None


def _read_first_json_line(path: Path) -> dict[str, Any] | None:
    try:
        if path.suffix == ".zst":
            raw = subprocess.check_output(
                ["zstdcat", str(path)],
                stderr=subprocess.DEVNULL,
                timeout=20,
            ).splitlines()
            line = raw[0] if raw else b""
        else:
            with path.open("rb") as handle:
                line = handle.readline()
        parsed = json.loads(line)
        return parsed if isinstance(parsed, dict) else None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, IndexError):
        return None


def _codex_cwd(path: Path) -> str | None:
    record = _read_first_json_line(path)
    if not record:
        return None
    payload = record.get("payload")
    if isinstance(payload, dict):
        cwd = payload.get("cwd")
        return cwd if isinstance(cwd, str) else None
    return None


def _encoded_claude_cwd(path: Path, roots: list[str]) -> str | None:
    encoded = path.parent.name
    for root in roots:
        if encoded == root.replace(os.sep, "-"):
            return root
    return None


def _session_cwd(key: str, path: Path, roots: list[str]) -> str | None:
    if key.startswith("codex:"):
        return _codex_cwd(path)
    if key.startswith("claude:"):
        return _encoded_claude_cwd(path, roots)
    if key.startswith("workbuddy:"):
        return _encoded_claude_cwd(path, roots)
    return None


def _catalog(roots: list[str], *, days: int) -> list[Session]:
    if not MAGPIE_DB.exists():
        raise FileNotFoundError(f"Magpie session index not found: {MAGPIE_DB}")
    cutoff = time.time() - days * 86400
    selected: list[Session] = []
    connection = sqlite3.connect(f"file:{MAGPIE_DB}?mode=ro", uri=True)
    try:
        rows = connection.execute("SELECT key, path FROM files").fetchall()
    finally:
        connection.close()
    for key, raw_path in rows:
        path = Path(raw_path)
        if not path.exists():
            continue
        modified = path.stat().st_mtime
        if modified < cutoff:
            continue
        cwd = _session_cwd(str(key), path, roots)
        root = _matching_root(cwd, roots) if cwd else None
        if root:
            selected.append(
                Session(key=str(key), path=path, root=root, modified=modified)
            )
    return sorted(selected, key=lambda item: item.modified, reverse=True)


def _iter_lines(path: Path) -> Iterator[bytes]:
    if path.suffix == ".zst":
        process = subprocess.Popen(
            ["zstdcat", str(path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        assert process.stdout is not None
        try:
            for line in process.stdout:
                yield line
        finally:
            process.stdout.close()
            process.kill()
            process.wait()
        return
    with path.open("rb") as handle:
        yield from handle


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") in {
            "text",
            "input_text",
            "output_text",
        }:
            text = block.get("text")
            if isinstance(text, str):
                parts.append(text)
    return "\n".join(parts)


def _strip_boilerplate(text: str) -> str:
    text = re.sub(
        r"(?s)^# AGENTS\.md instructions.*?</INSTRUCTIONS>",
        "",
        text,
    )
    text = re.sub(r"(?s)<environment_context>.*?</environment_context>", "", text)
    text = re.sub(r"(?s)<app-context>.*?</app-context>", "", text)
    text = re.sub(r"(?s)<memory>.*?</memory>", "", text)
    text = re.sub(r"(?s)<system-reminder.*?>.*?</system-reminder>", "", text)
    text = re.sub(r"(?s)```.*?```", "[code omitted]", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _redact(text: str, roots: list[str]) -> str:
    for root in roots:
        text = text.replace(root, "[project]")
    text = text.replace(str(Path.home()), "[home]")
    text = re.sub(r"https?://\S+", "[url]", text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[redacted]", text)
    return _strip_boilerplate(text)


def _message_pair(role: str, text: str) -> tuple[str, str] | None:
    text = text.strip()
    if role not in {"user", "assistant"} or not text:
        return None
    if role == "user" and (
        "AGENTS.md instructions" in text[:120]
        or text.startswith("<environment_context>")
        or text.startswith("<permissions instructions>")
    ):
        text = _strip_boilerplate(text)
    if not text:
        return None
    return role, text[:4000]


def _codex_messages(path: Path) -> Iterable[tuple[str, str]]:
    for line in _iter_lines(path):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict) or record.get("type") != "response_item":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("type") != "message":
            continue
        pair = _message_pair(str(payload.get("role") or ""), _content_text(payload.get("content")))
        if pair:
            yield pair


def _jsonl_messages(path: Path) -> Iterable[tuple[str, str]]:
    for line in _iter_lines(path):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(record, dict):
            continue
        role = record.get("role")
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else record.get("content")
        if role not in {"user", "assistant"} and isinstance(message, dict):
            role = message.get("role")
        pair = _message_pair(str(role or ""), _content_text(content))
        if pair:
            yield pair


def _session_excerpt(session: Session, roots: list[str]) -> dict[str, Any]:
    if session.key.startswith("codex:"):
        messages = _codex_messages(session.path)
    elif session.key.startswith(("claude:", "workbuddy:")):
        messages = _jsonl_messages(session.path)
    else:
        return {}

    first: list[tuple[str, str]] = []
    last: list[tuple[str, str]] = []
    seen: set[str] = set()
    for role, text in messages:
        text = _redact(text, roots)
        if len(text) < 20 or text in seen:
            continue
        seen.add(text)
        item = (role, text)
        if len(first) < 10:
            first.append(item)
        last.append(item)
        if len(last) > 10:
            last.pop(0)

    merged = first + [item for item in last if item not in first]
    if not merged:
        return {}
    return {
        "session": session.key.rsplit(":", 1)[-1][-8:],
        "root": os.path.basename(session.root),
        "messages": [
            {"role": role, "text": text[:1800]}
            for role, text in merged[:18]
        ],
    }


def _pick_sessions(sessions: list[Session], limit: int) -> list[Session]:
    by_root: dict[str, list[Session]] = defaultdict(list)
    for session in sessions:
        by_root[session.root].append(session)
    picked: list[Session] = []
    for items in by_root.values():
        picked.extend(items[:2])
    remaining = [item for item in sessions if item not in picked]
    slots = max(0, limit - len(picked))
    picked.extend(remaining[:slots])
    return sorted(picked, key=lambda item: item.modified)


def _call_magpie(model: str, prompt: str) -> tuple[str, dict[str, Any]]:
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.1,
            "max_tokens": 1200,
            "response_format": {"type": "json_object"},
        }
    ).encode()
    request = urllib.request.Request(
        MAGPIE_CHAT_URL,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = json.loads(response.read())
    content = payload["choices"][0]["message"].get("content") or ""
    return str(content), payload.get("usage") or {}


def _parse_observations(raw: str) -> list[dict[str, Any]]:
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    payload = json.loads(text)
    items = payload.get("observations") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    result: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        assertion = str(item.get("assertion") or "").strip()
        kind = str(item.get("kind") or "").strip()
        confidence = str(item.get("confidence") or "").strip()
        if not assertion or kind not in {
            "project_focus",
            "decision_style",
            "collaboration",
            "interest",
        }:
            continue
        result.append(
            {
                "kind": kind,
                "assertion": assertion[:300],
                "confidence": confidence if confidence in {"low", "medium", "high"} else "low",
            }
        )
    return result


def _group_excerpts(
    sessions: list[Session],
    roots: list[str],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for session in sessions:
        excerpt = _session_excerpt(session, roots)
        if excerpt:
            grouped[session.root].append(excerpt)
    return grouped


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--max-sessions", type=int, default=28)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()

    roots = _load_roots(args.config)
    sessions = _catalog(roots, days=args.days)
    picked = _pick_sessions(sessions, args.max_sessions)
    grouped = _group_excerpts(picked, roots)
    if not grouped:
        print("No sessions matched the configured project roots.", file=sys.stderr)
        return 1

    print(f"Matched {len(sessions)} sessions; selected {sum(map(len, grouped.values()))}.")
    for root, excerpts in sorted(grouped.items(), key=lambda item: -len(item[1])):
        print(f"  {len(excerpts):2d}  {root}")
    if args.no_llm:
        return 0

    generated: list[dict[str, Any]] = []
    for root, excerpts in grouped.items():
        digest = json.dumps(excerpts, ensure_ascii=False, indent=2)
        prompt = _PROMPT.replace("{project}", os.path.basename(root)).replace(
            "{digest}", digest[:24000]
        )
        try:
            raw, usage = _call_magpie(args.model, prompt)
            observations = _parse_observations(raw)
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            print(f"  skip {root}: {exc}", file=sys.stderr)
            continue
        for item in observations:
            item["project"] = root
            item["evidence_sessions"] = [
                excerpt["session"] for excerpt in excerpts[:6]
            ]
            generated.append(item)
        print(
            f"  {os.path.basename(root)}: {len(observations)} observations "
            f"({(usage.get('total_tokens') or 0)} tokens)"
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "days": args.days,
        "model": args.model,
        "roots": roots,
        "observations": generated,
    }
    temporary = args.output.with_suffix(args.output.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(args.output)
    print(f"Wrote {len(generated)} observations to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
