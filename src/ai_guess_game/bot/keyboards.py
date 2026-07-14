from __future__ import annotations

from uuid import UUID

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def main_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Создать комнату", callback_data="menu:create")
    builder.button(text="Моя комната", callback_data="menu:room")
    builder.adjust(1)
    return builder.as_markup()


def room_lobby(*, can_start: bool, is_owner: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if is_owner:
        builder.button(
            text="Начать игру" if can_start else "Нужно минимум 4 игрока",
            callback_data="room:start" if can_start else "room:need_players",
        )
    builder.button(text="Обновить", callback_data="room:refresh")
    builder.button(text="Выйти из комнаты", callback_data="room:leave")
    builder.adjust(1)
    return builder.as_markup()


def host_review(guess_id: UUID) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Засчитать", callback_data=f"review:accept:{guess_id}")
    builder.button(text="Отклонить", callback_data=f"review:reject:{guess_id}")
    builder.adjust(2)
    return builder.as_markup()


def generation_failed(round_id: UUID) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Изменить описание", callback_data=f"host:retry:{round_id}")
    builder.button(text="Пропустить раунд", callback_data=f"host:skip:{round_id}")
    builder.adjust(1)
    return builder.as_markup()
