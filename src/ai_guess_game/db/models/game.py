"""Game-run and fixed-roster ORM models."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ai_guess_game.db.base import Base
from ai_guess_game.db.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin
from ai_guess_game.domain.enums import GameStatus

if TYPE_CHECKING:
    from ai_guess_game.db.models.guess import Guess
    from ai_guess_game.db.models.room import Room, RoomPlayer
    from ai_guess_game.db.models.round import Round
    from ai_guess_game.db.models.user import User


def _enum_values(enum_class: type[GameStatus]) -> list[str]:
    return [member.value for member in enum_class]


class Game(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One immutable roster-based game run inside a room."""

    __tablename__ = "games"
    __table_args__ = (
        Index(
            "uq_games_room_in_progress",
            "room_id",
            unique=True,
            postgresql_where=text("status = 'in_progress'"),
        ),
        Index("ix_games_started_by_id", "started_by_id"),
        Index("ix_games_status_started_at", "status", "started_at"),
    )

    room_id: Mapped[UUID] = mapped_column(
        ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False
    )
    started_by_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[GameStatus] = mapped_column(
        Enum(
            GameStatus,
            name="game_status",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_enum_values,
        ),
        nullable=False,
        default=GameStatus.IN_PROGRESS,
        server_default=text("'in_progress'"),
    )
    settings_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    room: Mapped[Room] = relationship("Room", back_populates="games")
    started_by: Mapped[User] = relationship("User", back_populates="games_started")
    players: Mapped[list[GamePlayer]] = relationship(
        "GamePlayer", back_populates="game", cascade="all, delete-orphan"
    )
    rounds: Mapped[list[Round]] = relationship(
        "Round", back_populates="game", cascade="all, delete-orphan"
    )


class GamePlayer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Snapshot of a user participating in one game, including score and host order."""

    __tablename__ = "game_players"
    __table_args__ = (
        UniqueConstraint("game_id", "user_id", name="uq_game_players_game_user"),
        UniqueConstraint("game_id", "host_order", name="uq_game_players_game_host_order"),
        CheckConstraint("host_order > 0", name="ck_game_players_host_order_positive"),
        CheckConstraint("score >= 0", name="ck_game_players_score_nonnegative"),
        Index("ix_game_players_user_id", "user_id"),
        Index("ix_game_players_room_player_id", "room_player_id"),
        Index(
            "ix_game_players_game_active_host_order",
            "game_id",
            "host_order",
            postgresql_where=text("is_active"),
        ),
    )

    game_id: Mapped[UUID] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    room_player_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("room_players.id", ondelete="SET NULL"), nullable=True
    )
    host_order: Mapped[int] = mapped_column(Integer, nullable=False)
    score: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    game: Mapped[Game] = relationship("Game", back_populates="players")
    user: Mapped[User] = relationship("User", back_populates="game_players")
    room_player: Mapped[RoomPlayer | None] = relationship(
        "RoomPlayer", back_populates="game_players"
    )
    hosted_rounds: Mapped[list[Round]] = relationship(
        "Round", back_populates="host_game_player", foreign_keys="Round.host_game_player_id"
    )
    rounds_won: Mapped[list[Round]] = relationship(
        "Round", back_populates="winner_game_player", foreign_keys="Round.winner_game_player_id"
    )
    provisional_round_wins: Mapped[list[Round]] = relationship(
        "Round",
        back_populates="provisional_winner_game_player",
        foreign_keys="Round.provisional_winner_game_player_id",
    )
    guesses: Mapped[list[Guess]] = relationship("Guess", back_populates="game_player")
