"""SQLAlchemy ORM model exports.

Importing this module registers every table on :class:`ai_guess_game.db.base.Base`
for Alembic metadata discovery.
"""

from ai_guess_game.db.base import Base
from ai_guess_game.db.models.game import Game, GamePlayer
from ai_guess_game.db.models.guess import Guess
from ai_guess_game.db.models.room import Room, RoomPlayer
from ai_guess_game.db.models.round import Round
from ai_guess_game.db.models.user import User

__all__ = [
    "Base",
    "Game",
    "GamePlayer",
    "Guess",
    "Room",
    "RoomPlayer",
    "Round",
    "User",
]
