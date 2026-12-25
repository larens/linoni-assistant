from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

_MODULE_PATH = (
    Path(__file__).parent
    / "backport/octop/infra/today/github_work.py"
)
_SPEC = importlib.util.spec_from_file_location("github_work", _MODULE_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)
compute_project_pulse = _MODULE.compute_project_pulse

NOW = int(datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc).timestamp())


class GithubProjectPulseTest(unittest.TestCase):
    def test_pull_requests_drive_review_and_risk_actions(self) -> None:
        snapshot = {
            "repos": [
                {
                    "full_name": "larens/octop-android",
                    "html_url": "https://github.com/larens/octop-android",
                    "pushed_at": "2026-12-19T01:30:00Z",
                }
            ],
            "pulls": {
                "larens/octop-android": [
                    {
                        "number": 42,
                        "title": "Refactor Today cards",
                        "html_url": "https://github.com/larens/octop-android/pull/42",
                        "updated_at": "2026-12-18T10:00:00Z",
                        "requested_reviewers": [{"login": "larens"}],
                        "comments": 2,
                        "review_comments": 1,
                        "additions": 700,
                        "deletions": 120,
                    }
                ]
            },
            "issues": {
                "larens/octop-android": [
                    {
                        "number": 8,
                        "title": "Add project pulse",
                        "labels": [{"name": "good first issue"}],
                        "assignees": [],
                    }
                ]
            },
            "commits": {"larens/octop-android": 5},
        }

        pulse = compute_project_pulse(snapshot, now=NOW)

        self.assertIsNotNone(pulse)
        assert pulse is not None
        self.assertIn("等你评审", pulse.title)
        self.assertIn("【项目概览】", pulse.summary)
        self.assertIn("820 行", pulse.summary)
        self.assertIn("先评审", pulse.summary)
        self.assertIn("不要直接改代码", pulse.action_prompt)
        self.assertGreaterEqual(len(pulse.evidence), 2)

    def test_empty_snapshot_stays_silent(self) -> None:
        self.assertIsNone(
            compute_project_pulse(
                {"repos": [], "pulls": {}, "issues": {}, "commits": {}},
                now=NOW,
            )
        )


if __name__ == "__main__":
    unittest.main()
