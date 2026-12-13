"""Periodic runner for user-owned interest monitors."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

logger = logging.getLogger(__name__)


class InterestMonitorScheduler:
    """Run due interest monitors on a small fixed cadence."""

    def __init__(self, service: Any, *, interval_seconds: float = 60.0) -> None:
        self._service = service
        self._interval = max(5.0, float(interval_seconds))
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(
            self._run_loop(), name="interest_monitor_scheduler"
        )
        logger.info("InterestMonitorScheduler: started")

    async def shutdown(self) -> None:
        task = self._task
        self._task = None
        if task is None or task.done():
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        logger.info("InterestMonitorScheduler: stopped")

    async def _run_loop(self) -> None:
        while True:
            try:
                await self._service.run_due()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "InterestMonitorScheduler: run_due failed", exc_info=True
                )
            await asyncio.sleep(self._interval)
