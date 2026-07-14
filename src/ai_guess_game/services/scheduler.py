from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any


class DeadlineScheduler:
    """Small restartable in-process scheduler; deadlines themselves live in PostgreSQL."""

    def __init__(self) -> None:
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def schedule(
        self,
        key: str,
        deadline: datetime,
        callback: Callable[..., Awaitable[None]],
        *args: Any,
    ) -> None:
        self.cancel(key)
        self._tasks[key] = asyncio.create_task(
            self._wait_and_run(key, deadline, callback, *args),
            name=f"deadline:{key}",
        )

    def cancel(self, key: str) -> None:
        task = self._tasks.pop(key, None)
        if task and not task.done():
            task.cancel()

    async def close(self) -> None:
        tasks = tuple(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _wait_and_run(
        self,
        key: str,
        deadline: datetime,
        callback: Callable[..., Awaitable[None]],
        *args: Any,
    ) -> None:
        try:
            now = datetime.now(UTC)
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=UTC)
            await asyncio.sleep(max(0.0, (deadline - now).total_seconds()))
            await callback(*args)
        except asyncio.CancelledError:
            raise
        finally:
            current = self._tasks.get(key)
            if current is asyncio.current_task():
                self._tasks.pop(key, None)
