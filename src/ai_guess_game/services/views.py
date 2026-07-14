from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RoomView:
    room_code: str
    status: str
    owner_telegram_id: int
    player_names: tuple[str, ...]
    player_count: int
    min_players: int
    is_owner: bool

    @property
    def can_start(self) -> bool:
        return self.player_count >= self.min_players and self.status == "open"


@dataclass(frozen=True, slots=True)
class SubmissionResult:
    message: str | None = None
    is_guess: bool = False
