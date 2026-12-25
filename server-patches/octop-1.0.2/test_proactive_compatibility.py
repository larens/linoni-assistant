from __future__ import annotations

import inspect
import unittest

from octop.infra.proactive.scheduler import ProactiveCareScheduler
from octop.infra.proactive.service import ProactiveCareService


class ProactiveUpstreamCompatibilityTest(unittest.TestCase):
    def test_service_accepts_upstream_rebind_and_delivery_arguments(self) -> None:
        init = inspect.signature(ProactiveCareService.__init__)
        self.assertIn("thread_message_repo", init.parameters)
        rebound = inspect.signature(ProactiveCareService.replace_care_push_repo)
        self.assertIn("thread_message_repo", rebound.parameters)
        run = inspect.signature(ProactiveCareService.run)
        self.assertIn("config", run.parameters)
        self.assertIn("can_send", run.parameters)
        self.assertTrue(hasattr(ProactiveCareService, "_deliver"))

    def test_scheduler_accepts_upstream_runtime_dependencies(self) -> None:
        init = inspect.signature(ProactiveCareScheduler.__init__)
        for name in (
            "thread_repo",
            "thread_message_repo",
            "care_push_repo",
            "is_agent_busy",
            "has_pending_hitl",
        ):
            self.assertIn(name, init.parameters)
        rebound = inspect.signature(ProactiveCareScheduler.replace_persistence)
        self.assertIn("thread_repo", rebound.parameters)
        self.assertIn("thread_message_repo", rebound.parameters)


if __name__ == "__main__":
    unittest.main()
