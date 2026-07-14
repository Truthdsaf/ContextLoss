"""Player-guess ORM model with deterministic, AI, and host-review audit fields."""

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
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ai_guess_game.db.base import Base
from ai_guess_game.db.models.mixins import TimestampMixin, UUIDPrimaryKeyMixin
from ai_guess_game.domain.enums import (
    GeminiVerdict,
    GuessMatchMethod,
    GuessStatus,
    HostDecision,
)

if TYPE_CHECKING:
    from ai_guess_game.db.models.game import GamePlayer
    from ai_guess_game.db.models.round import Round


def _guess_status_values(enum_class: type[GuessStatus]) -> list[str]:
    return [member.value for member in enum_class]


def _match_method_values(enum_class: type[GuessMatchMethod]) -> list[str]:
    return [member.value for member in enum_class]


def _gemini_verdict_values(enum_class: type[GeminiVerdict]) -> list[str]:
    return [member.value for member in enum_class]


def _host_decision_values(enum_class: type[HostDecision]) -> list[str]:
    return [member.value for member in enum_class]


class Guess(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One submitted answer and the full path used to determine its result."""

    __tablename__ = "guesses"
    __table_args__ = (
        UniqueConstraint("round_id", "sequence_number", name="uq_guesses_round_sequence_number"),
        CheckConstraint("sequence_number > 0", name="ck_guesses_sequence_number_positive"),
        CheckConstraint(
            "fuzzy_score IS NULL OR fuzzy_score BETWEEN 0 AND 100",
            name="ck_guesses_fuzzy_score_range",
        ),
        CheckConstraint(
            "gemini_confidence IS NULL OR gemini_confidence BETWEEN 0 AND 1",
            name="ck_guesses_gemini_confidence_range",
        ),
        Index("ix_guesses_game_player_id", "game_player_id"),
        Index("ix_guesses_round_status_sequence", "round_id", "status", "sequence_number"),
        Index(
            "ix_guesses_pending_host_queue",
            "round_id",
            "sequence_number",
            postgresql_where=text("status = 'pending_host'"),
        ),
        Index(
            "ix_guesses_round_player_received_at",
            "round_id",
            "game_player_id",
            "received_at",
        ),
    )

    round_id: Mapped[UUID] = mapped_column(
        ForeignKey("rounds.id", ondelete="CASCADE"), nullable=False
    )
    game_player_id: Mapped[UUID] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"), nullable=False
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_text: Mapped[str] = mapped_column(Text, nullable=False)
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[GuessStatus] = mapped_column(
        Enum(
            GuessStatus,
            name="guess_status",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_guess_status_values,
        ),
        nullable=False,
        default=GuessStatus.RECEIVED,
        server_default=text("'received'"),
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    check_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    fuzzy_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    match_method: Mapped[GuessMatchMethod | None] = mapped_column(
        Enum(
            GuessMatchMethod,
            name="guess_match_method",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_match_method_values,
        ),
        nullable=True,
    )

    gemini_verdict: Mapped[GeminiVerdict | None] = mapped_column(
        Enum(
            GeminiVerdict,
            name="gemini_verdict",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_gemini_verdict_values,
        ),
        nullable=True,
    )
    gemini_confidence: Mapped[Decimal | None] = mapped_column(Numeric(4, 3), nullable=True)
    gemini_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    gemini_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    gemini_request_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    gemini_usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    gemini_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    gemini_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    host_decision: Mapped[HostDecision | None] = mapped_column(
        Enum(
            HostDecision,
            name="host_decision",
            native_enum=True,
            create_constraint=False,
            validate_strings=True,
            values_callable=_host_decision_values,
        ),
        nullable=True,
    )
    host_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    host_review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    round: Mapped[Round] = relationship("Round", back_populates="guesses")
    game_player: Mapped[GamePlayer] = relationship("GamePlayer", back_populates="guesses")
