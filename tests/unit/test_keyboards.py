from __future__ import annotations

from ai_guess_game.bot.keyboards import room_lobby


def test_lobby_start_requirement_uses_dedicated_callback() -> None:
    markup = room_lobby(can_start=False, is_owner=True)

    start_button = markup.inline_keyboard[0][0]
    assert start_button.text == "Нужно минимум 4 игрока"
    assert start_button.callback_data == "room:need_players"


def test_lobby_start_button_starts_game_when_requirements_are_met() -> None:
    markup = room_lobby(can_start=True, is_owner=True)

    assert markup.inline_keyboard[0][0].callback_data == "room:start"
