#!/usr/bin/env python3
"""Upload redacted Magpie observations as Octop memory atoms."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import urllib.request
from pathlib import Path


def _token_from_local_db() -> str:
    from octop.infra.auth.tokens import sign_token

    connection = sqlite3.connect("/opt/octop/octop.db")
    try:
        row = connection.execute("SELECT v FROM secrets WHERE k = 'jwt'").fetchone()
    finally:
        connection.close()
    if row is None:
        raise RuntimeError("JWT secret not found")
    return sign_token(bytes(row[0]), sub=2, uname="larens", role="user", ttl_seconds=900)


def _normalize(value: str) -> str:
    return re.sub(r"[\s，。；：、,.!?！？（）()\"'`-]+", "", value).lower()


def _post(url: str, token: str, body: dict) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8088")
    parser.add_argument("--agent-id", default="18CCXQ")
    parser.add_argument(
        "--entity-id",
        default="cfeafb39-1235-4a17-81b7-86a56bd0917f",
    )
    parser.add_argument("--token", default=os.environ.get("OCTOP_TOKEN", ""))
    args = parser.parse_args()

    token = args.token or _token_from_local_db()
    payload = json.loads(args.file.read_text(encoding="utf-8"))
    observations = payload.get("observations")
    if not isinstance(observations, list):
        raise ValueError("observations file is missing 'observations'")

    base = args.base_url.rstrip("/")
    endpoint = f"{base}/api/agents/{args.agent_id}/memory/atoms"
    existing = _post(
        f"{base}/api/agents/{args.agent_id}/memory/atoms/list",
        token,
        {"entity_id": args.entity_id, "limit": 2000},
    ).get("items", [])
    existing_texts = [
        _normalize(str(item.get("assertion") or ""))
        for item in existing
        if isinstance(item, dict)
    ]

    created = 0
    skipped = 0
    failed: list[str] = []
    for item in observations:
        if not isinstance(item, dict) or item.get("confidence") not in {"high", "medium"}:
            skipped += 1
            continue
        core = str(item.get("assertion") or "").strip()
        if not core:
            continue
        normalized_core = _normalize(core)
        if any(
            normalized_core in old or old in normalized_core
            for old in existing_texts
            if old
        ):
            skipped += 1
            continue

        project = os.path.basename(str(item.get("project") or "").strip()) or "未命名项目"
        kind = item.get("kind")
        if kind == "project_focus":
            assertion = f"工作项目「{project}」：{core}"
            atom_kind = "Fact"
        elif kind == "interest":
            assertion = f"工作关注（{project}）：{core}"
            atom_kind = "Preference"
        else:
            assertion = f"工作方式（{project}）：{core}"
            atom_kind = "Preference"

        try:
            _post(
                endpoint,
                token,
                {
                    "assertion": assertion,
                    "entity_id": args.entity_id,
                    "kind": atom_kind,
                    "importance": item.get("importance")
                    or ("high" if item.get("confidence") == "high" else "medium"),
                    "confidence": item.get("confidence"),
                    "reason": "Magpie 工作会话画像试点；仅使用脱敏摘要，未写入会话原文。",
                },
            )
        except (OSError, ValueError) as exc:
            failed.append(f"{project}: {core[:40]} ({type(exc).__name__})")
            continue
        created += 1
        existing_texts.append(_normalize(assertion))

    print(
        json.dumps(
            {"created": created, "skipped": skipped, "failed": failed},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
