"""Long-polling application entry point."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from ai_guess_game.bot.middleware import DependenciesMiddleware
from ai_guess_game.bot.routers import router
from ai_guess_game.config import get_settings
from ai_guess_game.db.session import dispose_engine, get_sessionmaker
from ai_guess_game.integrations.openrouter import OpenRouterClient
from ai_guess_game.services.game import GameService
from ai_guess_game.services.scheduler import DeadlineScheduler


async def main() -> None:
    """Start the bot and cleanly close every async resource on shutdown."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    settings = get_settings()
    bot = Bot(
        token=settings.telegram_bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    scheduler = DeadlineScheduler()
    openrouter = OpenRouterClient(
        api_key=settings.openrouter_api_key.get_secret_value(),
        base_url=settings.openrouter_base_url,
        image_model=settings.openrouter_image_model,
        answer_model=settings.openrouter_answer_model,
        image_resolution=settings.image_resolution,
        image_aspect_ratio=settings.image_aspect_ratio,
    )
    game_service = GameService(
        session_factory=get_sessionmaker(),
        bot=bot,
        settings=settings,
        openrouter=openrouter,
        scheduler=scheduler,
    )

    dispatcher = Dispatcher()
    dispatcher.update.outer_middleware(DependenciesMiddleware(game_service=game_service))
    dispatcher.include_router(router)

    try:
        await game_service.recover()
        await bot.delete_webhook(drop_pending_updates=False)
        await dispatcher.start_polling(
            bot,
            allowed_updates=dispatcher.resolve_used_update_types(),
        )
    finally:
        await game_service.close()
        await scheduler.close()
        await openrouter.aclose()
        await bot.session.close()
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
