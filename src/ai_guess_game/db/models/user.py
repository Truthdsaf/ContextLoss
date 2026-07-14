"""Telegram user ORM model."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Boolean, DateTime, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ai_guess_game.db.base import Base
from ai_guess_game.db.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from ai_guess_game.db.models.game import Game, GamePlayer
    from ai_guess_game.db.models.room import Room, RoomPlayer


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A Telegram account known to the bot."""

    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("telegram_id", name="uq_users_telegram_id"),)

    telegram_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    username: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    language_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_blocked: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    rooms_owned: Mapped[list[Room]] = relationship(
        "Room", back_populates="owner", foreign_keys="Room.owner_id"
    )
    room_memberships: Mapped[list[RoomPlayer]] = relationship(
        "RoomPlayer", back_populates="user", foreign_keys="RoomPlayer.user_id"
    )
    games_started: Mapped[list[Game]] = relationship(
        "Game", back_populates="started_by", foreign_keys="Game.started_by_id"
    )
    game_players: Mapped[list[GamePlayer]] = relationship(
        "GamePlayer", back_populates="user", foreign_keys="GamePlayer.user_id"
    )
