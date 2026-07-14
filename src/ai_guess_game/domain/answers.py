"""Deterministic and AI-assisted answer matching primitives.

The module deliberately contains no database or Telegram concerns.  The game
service can persist the result of :func:`evaluate_answer` and only call an AI
judge when ``requires_ai`` is true.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator
from rapidfuzz import fuzz

FUZZY_AUTO_ACCEPT_SCORE = 92.0
FUZZY_REVIEW_SCORE = 55.0
SHORT_TEXT_REVIEW_SCORE = 70.0
SHORT_TEXT_LENGTH = 5

NEGATION_TOKENS = frozenset({"не", "нет", "без"})
_NUMBER_RE = re.compile(r"\d+")


class LocalAnswerVerdict(StrEnum):
    """The outcome produced without a model call."""

    CORRECT = "correct"
    INCORRECT = "incorrect"
    NEEDS_AI = "needs_ai"


class AnswerMatchMethod(StrEnum):
    """How a local answer decision was reached."""

    EXACT = "exact"
    FUZZY = "fuzzy"
    NO_MATCH = "no_match"
    EMPTY = "empty"


class AnswerGuardReason(StrEnum):
    """Signals that a high fuzzy score must not be auto-accepted."""

    NEGATION_MISMATCH = "negation_mismatch"
    NUMBER_MISMATCH = "number_mismatch"


class AIAnswerVerdict(StrEnum):
    """The constrained verdict returned by the semantic answer judge."""

    CORRECT = "correct"
    INCORRECT = "incorrect"
    UNCERTAIN = "uncertain"


class AIAnswerJudgement(BaseModel):
    """Validated structured output from the Gemini answer judge."""

    model_config = ConfigDict(extra="forbid")

    verdict: AIAnswerVerdict
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def reason_must_contain_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("reason must contain non-whitespace text")
        return value

    @property
    def is_confident(self) -> bool:
        """Whether the planned 0.90 confidence threshold is met."""

        return self.confidence >= 0.90


class LocalAnswerCheck(BaseModel):
    """Auditable result of exact and deterministic fuzzy matching."""

    model_config = ConfigDict(frozen=True)

    verdict: LocalAnswerVerdict
    method: AnswerMatchMethod
    normalized_guess: str
    normalized_variants: tuple[str, ...]
    matched_variant: str | None = None
    score: float | None = Field(default=None, ge=0.0, le=100.0)
    guard_reasons: tuple[AnswerGuardReason, ...] = ()

    @property
    def is_correct(self) -> bool:
        return self.verdict is LocalAnswerVerdict.CORRECT

    @property
    def requires_ai(self) -> bool:
        return self.verdict is LocalAnswerVerdict.NEEDS_AI


def normalize_answer(value: str) -> str:
    """Normalize a user answer for deterministic comparison.

    NFKC is applied before case folding.  All Unicode punctuation is replaced
    with spaces rather than deleted, so words separated by a dash or slash do
    not become one word.  This intentionally does not stem, transliterate, or
    otherwise alter the meaning of an answer.
    """

    if not isinstance(value, str):
        raise TypeError("answer must be a string")

    normalized = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    without_punctuation = "".join(
        " " if unicodedata.category(character).startswith("P") else character
        for character in normalized
    )
    return " ".join(without_punctuation.split())


def normalize_variants(variants: Iterable[str]) -> tuple[str, ...]:
    """Normalize answer variants, drop blanks, and preserve first occurrence."""

    seen: set[str] = set()
    result: list[str] = []
    for variant in variants:
        normalized = normalize_answer(variant)
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return tuple(result)


def evaluate_answer(guess: str, expected_variants: Sequence[str] | str) -> LocalAnswerCheck:
    """Apply the MVP's local answer-checking policy.

    Exact normalized matches always win.  Other strings use the maximum of
    RapidFuzz's ``ratio`` and ``token_sort_ratio``.  High fuzzy matches are
    accepted only for strings of at least five characters and only when their
    negation and numeric tokens agree.  The remaining middle band is delegated
    to Gemini by returning ``NEEDS_AI``.
    """

    normalized_guess = normalize_answer(guess)
    if isinstance(expected_variants, str):
        expected_variants = (expected_variants,)
    normalized_variants = normalize_variants(expected_variants)
    if not normalized_variants:
        raise ValueError("at least one non-empty expected answer variant is required")

    if not normalized_guess:
        return LocalAnswerCheck(
            verdict=LocalAnswerVerdict.INCORRECT,
            method=AnswerMatchMethod.EMPTY,
            normalized_guess=normalized_guess,
            normalized_variants=normalized_variants,
        )

    if normalized_guess in normalized_variants:
        return LocalAnswerCheck(
            verdict=LocalAnswerVerdict.CORRECT,
            method=AnswerMatchMethod.EXACT,
            normalized_guess=normalized_guess,
            normalized_variants=normalized_variants,
            matched_variant=normalized_guess,
            score=100.0,
        )

    matched_variant, score = _best_fuzzy_match(normalized_guess, normalized_variants)
    guard_reasons = _semantic_guard_reasons(normalized_guess, matched_variant)
    is_short = len(normalized_guess) < SHORT_TEXT_LENGTH or len(matched_variant) < SHORT_TEXT_LENGTH

    if is_short:
        verdict = (
            LocalAnswerVerdict.NEEDS_AI
            if score >= SHORT_TEXT_REVIEW_SCORE
            else LocalAnswerVerdict.INCORRECT
        )
    elif score >= FUZZY_AUTO_ACCEPT_SCORE and not guard_reasons:
        verdict = LocalAnswerVerdict.CORRECT
    elif score >= FUZZY_REVIEW_SCORE:
        verdict = LocalAnswerVerdict.NEEDS_AI
    else:
        verdict = LocalAnswerVerdict.INCORRECT

    return LocalAnswerCheck(
        verdict=verdict,
        method=(
            AnswerMatchMethod.FUZZY
            if score >= FUZZY_REVIEW_SCORE
            else AnswerMatchMethod.NO_MATCH
        ),
        normalized_guess=normalized_guess,
        normalized_variants=normalized_variants,
        matched_variant=matched_variant,
        score=score,
        guard_reasons=guard_reasons,
    )


def _best_fuzzy_match(guess: str, variants: Sequence[str]) -> tuple[str, float]:
    """Return the first highest-scoring variant for deterministic tie handling."""

    best_variant = variants[0]
    best_score = _fuzzy_score(guess, best_variant)
    for variant in variants[1:]:
        score = _fuzzy_score(guess, variant)
        if score > best_score:
            best_variant = variant
            best_score = score
    return best_variant, best_score


def _fuzzy_score(left: str, right: str) -> float:
    return float(max(fuzz.ratio(left, right), fuzz.token_sort_ratio(left, right)))


def _semantic_guard_reasons(guess: str, variant: str) -> tuple[AnswerGuardReason, ...]:
    """Return safeguards that block an otherwise automatic fuzzy acceptance."""

    reasons: list[AnswerGuardReason] = []
    if _negations(guess) != _negations(variant):
        reasons.append(AnswerGuardReason.NEGATION_MISMATCH)
    if _numbers(guess) != _numbers(variant):
        reasons.append(AnswerGuardReason.NUMBER_MISMATCH)
    return tuple(reasons)


def _negations(value: str) -> frozenset[str]:
    return frozenset(value.split()).intersection(NEGATION_TOKENS)


def _numbers(value: str) -> Counter[str]:
    return Counter(_NUMBER_RE.findall(value))
