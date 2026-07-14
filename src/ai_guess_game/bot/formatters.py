from __future__ import annotations

from aiogram.utils.markdown import hbold, hcode

from ai_guess_game.services.views import RoomView


def room_text(view: RoomView, *, bot_username: str | None = None) -> str:
    invite = ""
    if bot_username:
        invite = (
            "\n\nПриглашение: "
            f"{hcode(f'https://t.me/{bot_username}?start=join_{view.room_code}')}"
        )

    players = "\n".join(f"• {name}" for name in view.player_names) or "Пока никого"
    return (
        f"Комната {hcode(view.room_code)}\n"
        f"Игроки ({view.player_count}/{view.min_players} минимум):\n{players}"
        f"{invite}\n\n"
        "Все играют в личном чате с ботом. Создатель может начать игру, "
        "когда соберётся минимум четыре человека."
    )


def score_table(rows: list[tuple[str, int]]) -> str:
    if not rows:
        return "Очков пока нет."
    lines = [hbold("Итоговая таблица")]
    for position, (name, score) in enumerate(rows, start=1):
        lines.append(f"{position}. {name} — {score}")
    return "\n".join(lines)
