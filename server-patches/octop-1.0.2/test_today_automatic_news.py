from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import sqlite3
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
AUTOMATIC_PATH = ROOT / "backport/octop/infra/today/automatic.py"


def _stub_module(name: str, **attributes: object) -> None:
    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        sys.modules[name] = module
    for key, value in attributes.items():
        setattr(module, key, value)


def _load_automatic_module():
    for package in (
        "octop",
        "octop.infra",
        "octop.infra.connectors",
        "octop.infra.connectors.gateway",
        "octop.infra.db",
        "octop.infra.db.repos",
        "octop.infra.today",
    ):
        _stub_module(package, __path__=[])
    _stub_module(
        "octop.infra.connectors.crypto",
        decrypt_credentials=lambda value: value,
    )
    _stub_module(
        "octop.infra.connectors.gateway.registry",
        call_gateway_tool=lambda *args, **kwargs: "{}",
    )
    _stub_module("octop.infra.db.pool", DatabasePool=object)
    _stub_module("octop.infra.db.repos.connectors", ConnectorRepo=object)
    _stub_module("octop.infra.db.repos.secrets", SecretRepo=object)
    _stub_module(
        "octop.infra.today.cron_cards",
        cron_result_has_new_information=lambda *args, **kwargs: False,
        has_cron_card_kind=lambda *args, **kwargs: False,
    )
    _stub_module(
        "octop.infra.today.recommendations",
        has_usable_news_cron_card=lambda *args, **kwargs: False,
    )
    _stub_module(
        "octop.infra.today.github_work",
        compute_project_pulse=lambda *args, **kwargs: None,
        fetch_github_snapshot=lambda *args, **kwargs: None,
    )

    spec = importlib.util.spec_from_file_location(
        "_octop_automatic_under_test",
        AUTOMATIC_PATH,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("automatic.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


AUTOMATIC = _load_automatic_module()


class AutomaticNewsCardsTest(unittest.TestCase):
    def test_news_keeps_one_highlight_and_aggregates_the_rest(self) -> None:
        now = 1_766_000_000
        calls: list[tuple[str, dict[str, object]]] = []

        def fake_gateway_tool(
            connector: str,
            credentials: dict[str, object],
            tool: str,
            payload: dict[str, object],
        ) -> str:
            calls.append((tool, payload))
            return json.dumps(
                {
                    "news_list": [
                        {
                            "id": "a",
                            "title": "AI Agent 工具更新",
                            "url": "https://example.com/a",
                            "source": "Example",
                        },
                        {
                            "title": "AI Agent 工具更新（转载）",
                            "url": "https://example.com/a",
                        },
                        {
                            "id": "b",
                            "title": "FinOps 新变化",
                            "url": "https://example.com/b",
                            "abstract": "成本治理出现了新的做法。",
                        },
                    ]
                }
            )

        with (
            patch.object(
                AUTOMATIC,
                "_connector_credentials",
                return_value={"api_key": "test"},
            ),
            patch.object(
                AUTOMATIC,
                "_news_queries",
                return_value=("AI Agent 工具",),
            ),
            patch.object(
                AUTOMATIC,
                "call_gateway_tool",
                side_effect=fake_gateway_tool,
            ),
        ):
            result = asyncio.run(
                AUTOMATIC._load_news(
                    object(),
                    agent_id="agent-1",
                    user_id=2,
                    now=now,
                )
            )

        self.assertEqual(2, len(result.cards))
        highlight, digest = result.cards
        self.assertEqual(
            "auto:news:"
            + hashlib.sha256(b"https://example.com/a").hexdigest()[:20],
            highlight.dedupe_key,
        )
        self.assertEqual(1, len(highlight.evidence))
        self.assertIn("AI Agent 工具", highlight.why_now)
        self.assertIn("https://example.com/a", highlight.action_prompt)
        self.assertEqual(f"auto:news:digest:{AUTOMATIC._today_key(now)}", digest.dedupe_key)
        self.assertIn("另外 1 条", digest.title)
        self.assertEqual(["https://example.com/b"], [item.url for item in digest.evidence])
        self.assertEqual([("search_news", {"query": "AI Agent 工具", "limit": 3})], calls)

    def test_refresh_only_archives_news_urls_missing_from_current_batch(self) -> None:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE today_cards ("
            "agent_id TEXT, user_id INTEGER, dedupe_key TEXT, kind TEXT, "
            "lifecycle TEXT, snoozed_until INTEGER, updated_at INTEGER)"
        )
        conn.executemany(
            "INSERT INTO today_cards VALUES (?, ?, ?, ?, 'unread', NULL, ?)",
            (
                ("agent-1", 2, "auto:news:a", "news", 1),
                ("agent-1", 2, "auto:news:b", "news", 1),
                ("agent-1", 2, "auto:news:c", "news", 1),
                ("agent-1", 2, "auto:mail:x", "mail", 1),
            ),
        )

        AUTOMATIC._dismiss_previous(
            conn,
            agent_id="agent-1",
            user_id=2,
            kind="news",
            current_keys={"auto:news:a", "auto:news:b"},
            now=2,
        )
        states = {
            row["dedupe_key"]: row["lifecycle"]
            for row in conn.execute("SELECT dedupe_key, lifecycle FROM today_cards")
        }
        self.assertEqual("unread", states["auto:news:a"])
        self.assertEqual("unread", states["auto:news:b"])
        self.assertEqual("dismissed", states["auto:news:c"])
        self.assertEqual("unread", states["auto:mail:x"])

        AUTOMATIC._dismiss_previous(
            conn,
            agent_id="agent-1",
            user_id=2,
            kind="news",
            current_keys={"auto:news:a"},
            now=3,
        )
        states = {
            row["dedupe_key"]: row["lifecycle"]
            for row in conn.execute("SELECT dedupe_key, lifecycle FROM today_cards")
        }
        self.assertEqual("unread", states["auto:news:a"])
        self.assertEqual("dismissed", states["auto:news:b"])


if __name__ == "__main__":
    unittest.main()
