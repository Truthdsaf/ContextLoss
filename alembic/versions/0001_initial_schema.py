"""Create the initial AI Guess Game schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-07-14
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


room_status = postgresql.ENUM(
    "open", "in_game", "finished", "cancelled", name="room_status", create_type=False
)
game_status = postgresql.ENUM(
    "in_progress", "finished", "cancelled", name="game_status", create_type=False
)
round_status = postgresql.ENUM(
    "waiting_prompt",
    "waiting_answer",
    "generating_image",
    "broadcasting",
    "guessing",
    "reviewing",
    "finished",
    "timed_out",
    "skipped",
    name="round_status",
    create_type=False,
)
round_finish_reason = postgresql.ENUM(
    "winner",
    "timeout",
    "skipped",
    "generation_failed",
    "host_unavailable",
    "cancelled",
    name="round_finish_reason",
    create_type=False,
)
guess_status = postgresql.ENUM(
    "received",
    "checking",
    "pending_host",
    "correct_candidate",
    "incorrect",
    "winner",
    "superseded",
    "late",
    name="guess_status",
    create_type=False,
)
guess_match_method = postgresql.ENUM(
    "exact", "fuzzy", "gemini", "host", name="guess_match_method", create_type=False
)
gemini_verdict = postgresql.ENUM(
    "correct", "incorrect", "uncertain", name="gemini_verdict", create_type=False
)
host_decision = postgresql.ENUM(
    "accepted", "rejected", name="host_decision", create_type=False
)


def upgrade() -> None:
    """Create tables, enum types, constraints, and indexes."""

    bind = op.get_bind()
    for enum_type in (
        room_status,
        game_status,
        round_status,
        round_finish_reason,
        guess_status,
        guess_match_method,
        gemini_verdict,
        host_decision,
    ):
        enum_type.create(bind, checkfirst=True)

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("telegram_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("first_name", sa.Text(), nullable=True),
        sa.Column("last_name", sa.Text(), nullable=True),
        sa.Column("language_code", sa.Text(), nullable=True),
        sa.Column("is_blocked", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("telegram_id", name="uq_users_telegram_id"),
    )

    op.create_table(
        "rooms",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=12), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", room_status, server_default=sa.text("'open'"), nullable=False),
        sa.Column("max_players", sa.SmallInteger(), server_default=sa.text("12"), nullable=False),
        sa.Column("settings", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("char_length(code) BETWEEN 4 AND 12", name="ck_rooms_code_length"),
        sa.CheckConstraint("code = upper(code)", name="ck_rooms_code_uppercase"),
        sa.CheckConstraint("max_players BETWEEN 4 AND 12", name="ck_rooms_max_players_range"),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name="fk_rooms_owner_id_users", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rooms"),
        sa.UniqueConstraint("code", name="uq_rooms_code"),
    )
    op.create_index("ix_rooms_owner_id", "rooms", ["owner_id"])
    op.create_index("ix_rooms_status_created_at", "rooms", ["status", "created_at"])

    op.create_table(
        "room_players",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("joined_order", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("joined_order > 0", name="ck_room_players_joined_order_positive"),
        sa.ForeignKeyConstraint(
            ["room_id"], ["rooms.id"], name="fk_room_players_room_id_rooms", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_room_players_user_id_users", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_room_players"),
        sa.UniqueConstraint("room_id", "user_id", name="uq_room_players_room_user"),
        sa.UniqueConstraint("room_id", "joined_order", name="uq_room_players_room_joined_order"),
    )
    op.create_index("ix_room_players_user_id", "room_players", ["user_id"])
    op.create_index(
        "ix_room_players_room_active_joined",
        "room_players",
        ["room_id", "joined_at"],
        postgresql_where=sa.text("is_active"),
    )

    op.create_table(
        "games",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("started_by_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", game_status, server_default=sa.text("'in_progress'"), nullable=False),
        sa.Column(
            "settings_snapshot", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["room_id"], ["rooms.id"], name="fk_games_room_id_rooms", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["started_by_id"], ["users.id"], name="fk_games_started_by_id_users", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_games"),
    )
    op.create_index("ix_games_started_by_id", "games", ["started_by_id"])
    op.create_index("ix_games_status_started_at", "games", ["status", "started_at"])
    op.create_index(
        "uq_games_room_in_progress",
        "games",
        ["room_id"],
        unique=True,
        postgresql_where=sa.text("status = 'in_progress'"),
    )

    op.create_table(
        "game_players",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("game_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("room_player_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("host_order", sa.Integer(), nullable=False),
        sa.Column("score", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("host_order > 0", name="ck_game_players_host_order_positive"),
        sa.CheckConstraint("score >= 0", name="ck_game_players_score_nonnegative"),
        sa.ForeignKeyConstraint(
            ["game_id"], ["games.id"], name="fk_game_players_game_id_games", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["room_player_id"],
            ["room_players.id"],
            name="fk_game_players_room_player_id_room_players",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name="fk_game_players_user_id_users", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_game_players"),
        sa.UniqueConstraint("game_id", "user_id", name="uq_game_players_game_user"),
        sa.UniqueConstraint("game_id", "host_order", name="uq_game_players_game_host_order"),
    )
    op.create_index("ix_game_players_user_id", "game_players", ["user_id"])
    op.create_index("ix_game_players_room_player_id", "game_players", ["room_player_id"])
    op.create_index(
        "ix_game_players_game_active_host_order",
        "game_players",
        ["game_id", "host_order"],
        postgresql_where=sa.text("is_active"),
    )

    op.create_table(
        "rounds",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("game_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("host_game_player_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", round_status, server_default=sa.text("'waiting_prompt'"), nullable=False),
        sa.Column("finish_reason", round_finish_reason, nullable=True),
        sa.Column("prompt", sa.Text(), nullable=True),
        sa.Column("answer_variants", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column(
            "normalized_answer_variants",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("image_file_id", sa.Text(), nullable=True),
        sa.Column("image_model", sa.Text(), nullable=True),
        sa.Column("image_resolution", sa.Text(), nullable=True),
        sa.Column("image_aspect_ratio", sa.Text(), nullable=True),
        sa.Column(
            "image_generation_attempts", sa.SmallInteger(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("image_generation_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("image_generation_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("image_request_id", sa.Text(), nullable=True),
        sa.Column("image_usage", postgresql.JSONB(), nullable=True),
        sa.Column("image_cost", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("image_error_code", sa.Text(), nullable=True),
        sa.Column("image_error_message", sa.Text(), nullable=True),
        sa.Column("broadcast_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("broadcast_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("broadcast_state", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("host_input_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("guess_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("host_review_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provisional_winner_game_player_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("winner_game_player_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("winner_declared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("round_number > 0", name="ck_rounds_round_number_positive"),
        sa.CheckConstraint(
            "image_generation_attempts >= 0", name="ck_rounds_image_generation_attempts_nonnegative"
        ),
        sa.CheckConstraint(
            "winner_game_player_id IS NULL OR winner_game_player_id <> host_game_player_id",
            name="ck_rounds_winner_not_host",
        ),
        sa.CheckConstraint(
            "provisional_winner_game_player_id IS NULL "
            "OR provisional_winner_game_player_id <> host_game_player_id",
            name="ck_rounds_provisional_winner_not_host",
        ),
        sa.ForeignKeyConstraint(
            ["game_id"], ["games.id"], name="fk_rounds_game_id_games", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["host_game_player_id"],
            ["game_players.id"],
            name="fk_rounds_host_game_player_id_game_players",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["provisional_winner_game_player_id"],
            ["game_players.id"],
            name="fk_rounds_provisional_winner_game_player_id_game_players",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["winner_game_player_id"],
            ["game_players.id"],
            name="fk_rounds_winner_game_player_id_game_players",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_rounds"),
        sa.UniqueConstraint("game_id", "round_number", name="uq_rounds_game_round_number"),
    )
    op.create_index("ix_rounds_host_game_player_id", "rounds", ["host_game_player_id"])
    op.create_index("ix_rounds_winner_game_player_id", "rounds", ["winner_game_player_id"])
    op.create_index(
        "ix_rounds_host_input_deadline",
        "rounds",
        ["host_input_deadline_at"],
        postgresql_where=sa.text("status IN ('waiting_prompt', 'waiting_answer')"),
    )
    op.create_index(
        "ix_rounds_guess_deadline",
        "rounds",
        ["guess_deadline_at"],
        postgresql_where=sa.text("status IN ('guessing', 'reviewing')"),
    )
    op.create_index(
        "ix_rounds_review_deadline",
        "rounds",
        ["review_deadline_at"],
        postgresql_where=sa.text("status = 'reviewing'"),
    )

    op.create_table(
        "guesses",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("round_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("game_player_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sequence_number", sa.Integer(), nullable=False),
        sa.Column("raw_text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("status", guess_status, server_default=sa.text("'received'"), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("check_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fuzzy_score", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("match_method", guess_match_method, nullable=True),
        sa.Column("gemini_verdict", gemini_verdict, nullable=True),
        sa.Column("gemini_confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("gemini_reason", sa.Text(), nullable=True),
        sa.Column("gemini_model", sa.Text(), nullable=True),
        sa.Column("gemini_request_id", sa.Text(), nullable=True),
        sa.Column("gemini_usage", postgresql.JSONB(), nullable=True),
        sa.Column("gemini_cost", sa.Numeric(precision=12, scale=6), nullable=True),
        sa.Column("gemini_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("host_decision", host_decision, nullable=True),
        sa.Column("host_reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("host_review_note", sa.Text(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("sequence_number > 0", name="ck_guesses_sequence_number_positive"),
        sa.CheckConstraint(
            "fuzzy_score IS NULL OR fuzzy_score BETWEEN 0 AND 100",
            name="ck_guesses_fuzzy_score_range",
        ),
        sa.CheckConstraint(
            "gemini_confidence IS NULL OR gemini_confidence BETWEEN 0 AND 1",
            name="ck_guesses_gemini_confidence_range",
        ),
        sa.ForeignKeyConstraint(
            ["game_player_id"],
            ["game_players.id"],
            name="fk_guesses_game_player_id_game_players",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["round_id"], ["rounds.id"], name="fk_guesses_round_id_rounds", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guesses"),
        sa.UniqueConstraint("round_id", "sequence_number", name="uq_guesses_round_sequence_number"),
    )
    op.create_index("ix_guesses_game_player_id", "guesses", ["game_player_id"])
    op.create_index(
        "ix_guesses_round_status_sequence", "guesses", ["round_id", "status", "sequence_number"]
    )
    op.create_index(
        "ix_guesses_pending_host_queue",
        "guesses",
        ["round_id", "sequence_number"],
        postgresql_where=sa.text("status = 'pending_host'"),
    )
    op.create_index(
        "ix_guesses_round_player_received_at",
        "guesses",
        ["round_id", "game_player_id", "received_at"],
    )


def downgrade() -> None:
    """Drop all application tables and their enum types."""

    op.drop_table("guesses")
    op.drop_table("rounds")
    op.drop_table("game_players")
    op.drop_table("games")
    op.drop_table("room_players")
    op.drop_table("rooms")
    op.drop_table("users")

    bind = op.get_bind()
    for enum_type in (
        host_decision,
        gemini_verdict,
        guess_match_method,
        guess_status,
        round_finish_reason,
        round_status,
        game_status,
        room_status,
    ):
        enum_type.drop(bind, checkfirst=True)
