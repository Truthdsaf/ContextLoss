from __future__ import annotations

import pytest
from pydantic import ValidationError

from ai_guess_game.domain.answers import (
    AIAnswerJudgement,
    AIAnswerVerdict,
    AnswerGuardReason,
    AnswerMatchMethod,
    LocalAnswerVerdict,
    evaluate_answer,
    normalize_answer,
    normalize_variants,
)


def test_normalize_answer_applies_unicode_casefold_punctuation_and_spaces() -> None:
    assert normalize_answer("  ЁЖИК — в\tтумане!!!  ") == "ежик в тумане"
    assert normalize_answer("ﬁSH / ЧАЙ") == "fish чай"


def test_normalize_variants_deduplicates_after_normalization() -> None:
    assert normalize_variants(["Ёлка", " елка! ", "", "Сосна"]) == ("елка", "сосна")


def test_exact_normalized_match_is_accepted_without_fuzzy_matching() -> None:
    result = evaluate_answer("  ЁЖИК, В ТУМАНЕ! ", ["ежик в тумане"])

    assert result.verdict is LocalAnswerVerdict.CORRECT
    assert result.method is AnswerMatchMethod.EXACT
    assert result.score == 100.0
    assert not result.requires_ai


def test_high_score_long_fuzzy_match_is_accepted() -> None:
    result = evaluate_answer("красный воздушный шор", ["красный воздушный шар"])

    assert result.verdict is LocalAnswerVerdict.CORRECT
    assert result.method is AnswerMatchMethod.FUZZY
    assert result.score is not None and result.score >= 92


def test_middle_fuzzy_band_requires_ai() -> None:
    result = evaluate_answer("красный шар", ["синий шар"])

    assert result.verdict is LocalAnswerVerdict.NEEDS_AI
    assert result.requires_ai
    assert result.score is not None and 55 <= result.score < 92


def test_short_texts_are_never_auto_accepted() -> None:
    result = evaluate_answer("кот", ["котя"])

    assert result.verdict is LocalAnswerVerdict.NEEDS_AI
    assert result.score is not None and result.score >= 70


def test_low_fuzzy_score_is_rejected() -> None:
    result = evaluate_answer("самолет", ["карандаш"])

    assert result.verdict is LocalAnswerVerdict.INCORRECT
    assert result.method is AnswerMatchMethod.NO_MATCH
    assert result.score is not None and result.score < 55


@pytest.mark.parametrize(
    ("guess", "expected", "guard"),
    [
        (
            "не очень большой красивый пушистый белый кот",
            "очень большой красивый пушистый белый кот",
            AnswerGuardReason.NEGATION_MISMATCH,
        ),
        (
            "на столе 12 красных яблок",
            "на столе 13 красных яблок",
            AnswerGuardReason.NUMBER_MISMATCH,
        ),
    ],
)
def test_negation_and_numeric_mismatches_block_fuzzy_auto_accept(
    guess: str, expected: str, guard: AnswerGuardReason
) -> None:
    result = evaluate_answer(guess, [expected])

    assert result.score is not None and result.score >= 92
    assert result.verdict is LocalAnswerVerdict.NEEDS_AI
    assert guard in result.guard_reasons


def test_empty_guess_is_rejected() -> None:
    result = evaluate_answer("  !?! ", ["ответ"])

    assert result.verdict is LocalAnswerVerdict.INCORRECT
    assert result.method is AnswerMatchMethod.EMPTY


def test_missing_expected_answer_is_a_programming_or_validation_error() -> None:
    with pytest.raises(ValueError, match="expected answer"):
        evaluate_answer("ответ", [" ; "])


def test_ai_answer_judgement_validates_confidence_and_extra_fields() -> None:
    judgement = AIAnswerJudgement.model_validate(
        {"verdict": "correct", "confidence": 0.95, "reason": "Синоним."}
    )

    assert judgement.verdict is AIAnswerVerdict.CORRECT
    assert judgement.is_confident
    with pytest.raises(ValidationError):
        AIAnswerJudgement.model_validate(
            {"verdict": "correct", "confidence": 1.1, "reason": "x", "extra": True}
        )
