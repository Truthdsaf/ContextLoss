"""Round ORM model, including image-generation and review state."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ai_guess_game.db.base import Base
from ai_guess_game.db.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin
from ai_guess_game.domain.enums import RoundFinishReason, RoundStatus

if TYPE_CHECKING:
    from ai_guess_game.db.models.game import Game, GamePlayer
    from ai_guess_game.db.models.guess import Guess


def _round_status_values(enum_class: type[RoundStatus]) -> list[str]:
    return [member.value for member in enum_class]


def _round_finish_reason_values(enum_class: type[RoundFinishReason]) -> list[str]:
    return [member.value for member in enum_class]


class Round(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A single turn where one game player hosts an image-guessing round."""

    __tablename__ = "rounds"
    __table_args__ = (
        UniqueConstraint("game_id", "round_number", name="uq_rounds_game_round_number"),
        CheckConstraint("round_number > 0", name="ck_rounds_round_number_positive"),
        CheckConstraint(
            "image_generation_attempts >= 0",
            name="ck_rounds_image_generation_attempts_nonnegative",
        ),
        CheckConstraint(
            "winner_game_player_id IS NULL OR winner_game_player_id <> host_game_player_id",
            name="ck_rounds_winner_not_host",
        ),
        CheckConstraint(
            "provisional_winner_game_player_id IS NULL "
            "OR provisional_winner_game_player_id <> host_game_player_id",
            name="ck_rounds_provisional_winner_not_host",
        ),
        Index("ix_rounds_host_game_player_id", "host_game_player_id"),
        Index("ix_rounds_winner_game_player_id", "winner_game_player_id"),
        Index(
            "ix_rounds_host_input_deadline",
            "host_input_deadline_at",
            postgresql_where=text("status IN ('waiting_prompt', 'waiting_answer')"),
        ),
        Index(
            "ix_rounds_guess_deadline",
            "guess_deadline_at",
            postgresql_where=text("status IN ('guessing', 'reviewing')"),
        ),
        Index(
            "ix_rounds_review_deadline",
            "review_deadline_at",
            postgresql_where=text("status = 'reviewing'"),
        ),
    )

    game_id: Mapped[UUID] = mapped_column(
        ForeignKey("games.id", ondelete="CASCADE"), nullable=False
    )
    round_number: Mapped[int] = mapped_column(Integer, nullable=False)
    host_game_player_id: Mapped[UUID] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[RoundStatus] = mapped_column(
        Enum(
            RoundStatus,
            name="round_status",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_round_status_values,
        ),
        nullable=False,
        default=RoundStatus.WAITING_PROMPT,
        server_default=text("'waiting_prompt'"),
    )
    finish_reason: Mapped[RoundFinishReason | None] = mapped_column(
        Enum(
            RoundFinishReason,
            name="round_finish_reason",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_round_finish_reason_values,
        ),
        nullable=True,
    )

    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_variants: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    normalized_answer_variants: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )

    image_file_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_aspect_ratio: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_generation_attempts: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )
    image_generation_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    image_generation_finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    image_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    image_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    image_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    broadcast_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    broadcast_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    broadcast_state: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )

    host_input_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    guess_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    host_review_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    review_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provisional_winner_game_player_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"), nullable=True
    )
    winner_game_player_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"), nullable=True
    )
    winner_declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    game: Mapped[Game] = relationship("Game", back_populates="rounds")
    host_game_player: Mapped[GamePlayer] = relationship(
        "GamePlayer", back_populates="hosted_rounds", foreign_keys=[host_game_player_id]
    )
    provisional_winner_game_player: Mapped[GamePlayer | None] = relationship(
        "GamePlayer",
        back_populates="provisional_round_wins",
        foreign_keys=[provisional_winner_game_player_id],
    )
    winner_game_player: Mapped[GamePlayer | None] = relationship(
        "GamePlayer", back_populates="rounds_won", foreign_keys=[winner_game_player_id]
    )
    guesses: Mapped[list[Guess]] = relationship(
        "Guess", back_populates="round", cascade="all, delete-orphan"
    )
