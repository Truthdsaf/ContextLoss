"""Room lobby and membership ORM models."""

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
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ai_guess_game.db.base import Base
from ai_guess_game.db.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin
from ai_guess_game.domain.enums import RoomStatus

if TYPE_CHECKING:
    from ai_guess_game.db.models.game import Game, GamePlayer
    from ai_guess_game.db.models.user import User


def _enum_values(enum_class: type[RoomStatus]) -> list[str]:
    return [member.value for member in enum_class]


class Room(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A private, joinable lobby that can host one game at a time."""

    __tablename__ = "rooms"
    __table_args__ = (
        UniqueConstraint("code", name="uq_rooms_code"),
        CheckConstraint(
            "char_length(code) BETWEEN 4 AND 12", name="ck_rooms_code_length"
        ),
        CheckConstraint("code = upper(code)", name="ck_rooms_code_uppercase"),
        CheckConstraint(
            "max_players BETWEEN 4 AND 12", name="ck_rooms_max_players_range"
        ),
        Index("ix_rooms_owner_id", "owner_id"),
        Index("ix_rooms_status_created_at", "status", "created_at"),
    )

    code: Mapped[str] = mapped_column(String(12), nullable=False)
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[RoomStatus] = mapped_column(
        Enum(
            RoomStatus,
            name="room_status",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_enum_values,
        ),
        nullable=False,
        default=RoomStatus.OPEN,
        server_default=text("'open'"),
    )
    max_players: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=12, server_default=text("12")
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped[User] = relationship("User", back_populates="rooms_owned")
    players: Mapped[list[RoomPlayer]] = relationship(
        "RoomPlayer", back_populates="room", cascade="all, delete-orphan"
    )
    games: Mapped[list[Game]] = relationship("Game", back_populates="room")


class RoomPlayer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A user's durable membership record in a room lobby."""

    __tablename__ = "room_players"
    __table_args__ = (
        UniqueConstraint("room_id", "user_id", name="uq_room_players_room_user"),
        UniqueConstraint("room_id", "joined_order", name="uq_room_players_room_joined_order"),
        CheckConstraint("joined_order > 0", name="ck_room_players_joined_order_positive"),
        Index("ix_room_players_user_id", "user_id"),
        Index(
            "ix_room_players_room_active_joined",
            "room_id",
            "joined_at",
            postgresql_where=text("is_active"),
        ),
    )

    room_id: Mapped[UUID] = mapped_column(
        ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    joined_order: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    room: Mapped[Room] = relationship("Room", back_populates="players")
    user: Mapped[User] = relationship("User", back_populates="room_memberships")
    game_players: Mapped[list[GamePlayer]] = relationship(
        "GamePlayer", back_populates="room_player"
    )
