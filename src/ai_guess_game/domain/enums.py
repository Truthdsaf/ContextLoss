"""Persistent state enums for rooms, games, rounds, and answer checks."""

from __future__ import annotations

from enum import Enum


class RoomStatus(str, Enum):
    """Lifecycle state of a room lobby."""

    OPEN = "open"
    IN_GAME = "in_game"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class GameStatus(str, Enum):
    """Lifecycle state of a concrete game run."""

    IN_PROGRESS = "in_progress"
    FINISHED = "finished"
    CANCELLED = "cancelled"


class RoundStatus(str, Enum):
    """State machine for a single host turn."""

    WAITING_PROMPT = "waiting_prompt"
    WAITING_ANSWER = "waiting_answer"
    GENERATING_IMAGE = "generating_image"
    BROADCASTING = "broadcasting"
    GUESSING = "guessing"
    REVIEWING = "reviewing"
    FINISHED = "finished"
    TIMED_OUT = "timed_out"
    SKIPPED = "skipped"


class RoundFinishReason(str, Enum):
    """Auditable reason a round reached a terminal state."""

    WINNER = "winner"
    TIMEOUT = "timeout"
    SKIPPED = "skipped"
    GENERATION_FAILED = "generation_failed"
    HOST_UNAVAILABLE = "host_unavailable"
    CANCELLED = "cancelled"


class GuessStatus(str, Enum):
    """Lifecycle state of an individual player guess."""

    RECEIVED = "received"
    CHECKING = "checking"
    PENDING_HOST = "pending_host"
    CORRECT_CANDIDATE = "correct_candidate"
    INCORRECT = "incorrect"
    WINNER = "winner"
    SUPERSEDED = "superseded"
    LATE = "late"


class GuessMatchMethod(str, Enum):
    """Mechanism that produced a guess verdict."""

    EXACT = "exact"
    FUZZY = "fuzzy"
    GEMINI = "gemini"
    HOST = "host"


class GeminiVerdict(str, Enum):
    """Structured response accepted from the Gemini answer judge."""

    CORRECT = "correct"
    INCORRECT = "incorrect"
    UNCERTAIN = "uncertain"


class HostDecision(str, Enum):
    """Decision made by the round host for a disputed guess."""

    ACCEPTED = "accepted"
    REJECTED = "rejected"
