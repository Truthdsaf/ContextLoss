from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware


class DependenciesMiddleware(BaseMiddleware):
    """Inject application services into every Telegram update handler."""

    def __init__(self, **dependencies: Any) -> None:
        self._dependencies = dependencies

    async def __call__(
        self,
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: dict[str, Any],
    ) -> Any:
        data.update(self._dependencies)
        return await handler(event, data)
