"""Transactional application service for the Telegram guessing game.

The service deliberately owns all state transitions.  Telegram handlers are
thin adapters, while PostgreSQL remains the source of truth across restarts.
"""

from __future__ import annotations

import asyncio
import logging
import random
import string
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, User as TelegramUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from ai_guess_game.bot.formatters import score_table
from ai_guess_game.bot.keyboards import generation_failed, host_review
from ai_guess_game.config import Settings
from ai_guess_game.db.models import Game, GamePlayer, Guess, Room, RoomPlayer, Round, User
from ai_guess_game.domain.answers import (
    AIAnswerVerdict,
    AnswerMatchMethod,
    LocalAnswerVerdict,
    evaluate_answer,
    normalize_answer,
    normalize_variants,
)
from ai_guess_game.domain.enums import (
    GameStatus,
    GeminiVerdict,
    GuessMatchMethod,
    GuessStatus,
    HostDecision,
    RoomStatus,
    RoundFinishReason,
    RoundStatus,
)
from ai_guess_game.integrations.openrouter import OpenRouterClient, OpenRouterError
from ai_guess_game.services.errors import InvalidState, NotFound, PermissionDenied, ValidationError
from ai_guess_game.services.scheduler import DeadlineScheduler
from ai_guess_game.services.views import RoomView

if TYPE_CHECKING:
    from ai_guess_game.integrations.openrouter import AnswerJudgementResponse, ImageGenerationResult


logger = logging.getLogger(__name__)

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TERMINAL_GUESS_STATUSES = frozenset(
    {
        GuessStatus.INCORRECT,
        GuessStatus.WINNER,
        GuessStatus.SUPERSEDED,
        GuessStatus.LATE,
    }
)
_UNRESOLVED_GUESS_STATUSES = frozenset(
    {GuessStatus.RECEIVED, GuessStatus.CHECKING, GuessStatus.PENDING_HOST}
)
_NOTIFIED_MARKER = "__host_review_notification_sent__"


@dataclass(frozen=True, slots=True)
class _RoundCompletion:
    round_id: UUID
    round_number: int
    answer: str
    winner_name: str | None
    winner_telegram_id: int | None
    recipient_ids: tuple[int, ...]
    next_round_id: UUID | None
    game_finished: bool
    score_rows: tuple[tuple[str, int], ...]


class GameService:
    """Use-case facade consumed by the Telegram router and deadline scheduler."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        bot: Bot,
        settings: Settings,
        openrouter: OpenRouterClient,
        scheduler: DeadlineScheduler,
    ) -> None:
        self._session_factory = session_factory
        self._bot = bot
        self._settings = settings
        self._openrouter = openrouter
        self._scheduler = scheduler
        self._background_tasks: set[asyncio.Task[None]] = set()

    async def create_room(self, telegram_user: TelegramUser) -> RoomView:
        """Create the caller's only active lobby and add its owner as player one."""
        async with self._session_factory() as session:
            async with session.begin():
                user = await self._upsert_user(session, telegram_user)
                existing = await self._active_room_for_user(session, telegram_user.id)
                if existing is not None:
                    raise InvalidState("Сначала выйдите из текущей активной комнаты.")

                room = Room(
                    code=await self._new_room_code(session),
                    owner_id=user.id,
                    status=RoomStatus.OPEN,
                    max_players=self._settings.max_players,
                    settings={"min_players": self._settings.min_players},
                )
                session.add(room)
                await session.flush()
                session.add(
                    RoomPlayer(
                        room_id=room.id,
                        user_id=user.id,
                        joined_order=1,
                        is_active=True,
                    )
                )

        view = await self.room_for_user(telegram_user.id)
        assert view is not None
        return view

    async def join_room(self, telegram_user: TelegramUser, code: str) -> RoomView:
        """Join a private open lobby by code or deep link payload."""
        normalized_code = code.strip().upper()
        if not 4 <= len(normalized_code) <= 12:
            raise ValidationError("Код комнаты должен содержать от 4 до 12 символов.")

        async with self._session_factory() as session:
            async with session.begin():
                user = await self._upsert_user(session, telegram_user)
                existing = await self._active_room_for_user(session, telegram_user.id)
                if existing is not None and existing.code != normalized_code:
                    raise InvalidState("Сначала выйдите из текущей активной комнаты.")

                room = await session.scalar(
                    select(Room)
                    .where(Room.code == normalized_code)
                    .options(selectinload(Room.players))
                    .with_for_update()
                )
                if room is None or room.status is not RoomStatus.OPEN:
                    raise NotFound("Комната не найдена или игра уже началась.")

                membership = next(
                    (item for item in room.players if item.user_id == user.id),
                    None,
                )
                if membership is not None and membership.is_active:
                    # Deep-link presses are idempotent.
                    pass
                elif membership is not None:
                    membership.is_active = True
                    membership.left_at = None
                else:
                    active_count = sum(item.is_active for item in room.players)
                    if active_count >= room.max_players:
                        raise InvalidState("В комнате уже максимальное число игроков.")
                    session.add(
                        RoomPlayer(
                            room_id=room.id,
                            user_id=user.id,
                            joined_order=max((item.joined_order for item in room.players), default=0)
                            + 1,
                            is_active=True,
                        )
                    )

        view = await self.room_for_user(telegram_user.id)
        assert view is not None
        return view

    async def room_for_user(self, telegram_id: int) -> RoomView | None:
        """Return a presentation-safe view of the user's current room."""
        async with self._session_factory() as session:
            room = await self._active_room_for_user(session, telegram_id)
            if room is None:
                return None
            return self._room_view(room, telegram_id)

    async def leave_room(self, telegram_id: int) -> None:
        """Leave a lobby or mark a running-game player inactive."""
        host_round_to_skip: UUID | None = None
        async with self._session_factory() as session:
            async with session.begin():
                room = await self._active_room_for_user(session, telegram_id, lock=True)
                if room is None:
                    raise NotFound("У вас нет активной комнаты.")
                membership = next(
                    (
                        item
                        for item in room.players
                        if item.is_active and item.user.telegram_id == telegram_id
                    ),
                    None,
                )
                if membership is None:
                    raise NotFound("У вас нет активной комнаты.")

                membership.is_active = False
                membership.left_at = self._now()
                if room.status is RoomStatus.OPEN and room.owner.telegram_id == telegram_id:
                    room.status = RoomStatus.CANCELLED
                    room.cancelled_at = self._now()
                    for player in room.players:
                        player.is_active = False
                        player.left_at = self._now()
                    return

                if room.status is not RoomStatus.IN_GAME:
                    return

                game = await session.scalar(
                    select(Game)
                    .where(Game.room_id == room.id, Game.status == GameStatus.IN_PROGRESS)
                    .options(selectinload(Game.players).selectinload(GamePlayer.user))
                    .with_for_update()
                )
                if game is None:
                    return
                game_player = next(
                    (item for item in game.players if item.user.telegram_id == telegram_id),
                    None,
                )
                if game_player is None:
                    return
                game_player.is_active = False
                game_player.deactivated_at = self._now()

                current_round = await session.scalar(
                    select(Round)
                    .where(
                        Round.game_id == game.id,
                        Round.status.in_(
                            [RoundStatus.WAITING_PROMPT, RoundStatus.WAITING_ANSWER]
                        ),
                        Round.host_game_player_id == game_player.id,
                    )
                    .with_for_update()
                )
                if current_round is not None:
                    host_round_to_skip = current_round.id

        if host_round_to_skip is not None:
            await self._complete_round(
                host_round_to_skip,
                reason=RoundFinishReason.HOST_UNAVAILABLE,
            )

    async def start_game(self, telegram_id: int) -> None:
        """Freeze an open room into a game and appoint the first host."""
        first_round_id: UUID | None = None
        async with self._session_factory() as session:
            async with session.begin():
                room = await self._active_room_for_user(session, telegram_id, lock=True)
                if room is None:
                    raise NotFound("У вас нет активной комнаты.")
                if room.status is not RoomStatus.OPEN:
                    raise InvalidState("Эта комната уже не ожидает запуска.")
                if room.owner.telegram_id != telegram_id:
                    raise PermissionDenied("Запустить игру может только создатель комнаты.")

                active_members = sorted(
                    (member for member in room.players if member.is_active),
                    key=lambda member: member.joined_order,
                )
                if len(active_members) < self._settings.min_players:
                    raise InvalidState(
                        f"Нужно минимум {self._settings.min_players} игрока для старта."
                    )

                shuffled_members = list(active_members)
                random.SystemRandom().shuffle(shuffled_members)
                game = Game(
                    room_id=room.id,
                    started_by_id=room.owner_id,
                    status=GameStatus.IN_PROGRESS,
                    settings_snapshot={
                        "round_timeout_seconds": self._settings.round_timeout_seconds,
                        "host_input_timeout_seconds": self._settings.host_input_timeout_seconds,
                        "host_review_timeout_seconds": self._settings.host_review_timeout_seconds,
                    },
                )
                session.add(game)
                await session.flush()

                game_players: list[GamePlayer] = []
                for position, member in enumerate(shuffled_members, start=1):
                    game_player = GamePlayer(
                        game_id=game.id,
                        user_id=member.user_id,
                        room_player_id=member.id,
                        host_order=position,
                        is_active=True,
                    )
                    session.add(game_player)
                    game_players.append(game_player)
                await session.flush()

                first_host = min(game_players, key=lambda player: player.host_order)
                first_round = self._new_round(game, first_host, round_number=1)
                session.add(first_round)
                await session.flush()
                room.status = RoomStatus.IN_GAME
                room.started_at = self._now()
                first_round_id = first_round.id

        if first_round_id is not None:
            await self._announce_waiting_prompt(first_round_id)

    async def handle_text(self, telegram_user: TelegramUser, text: str) -> str | None:
        """Route ordinary private text to host input or a player guess."""
        cleaned = text.strip()
        if not cleaned:
            return "Отправьте непустой текст."

        async with self._session_factory() as session:
            host_round = await self._host_round_for_user(
                session,
                telegram_user.id,
                [RoundStatus.WAITING_PROMPT, RoundStatus.WAITING_ANSWER],
            )
            if host_round is not None:
                if host_round.status is RoundStatus.WAITING_PROMPT:
                    return await self._submit_prompt(telegram_user.id, cleaned)
                return await self._submit_answer(telegram_user.id, cleaned)

            guess_round = await self._guess_round_for_user(session, telegram_user.id)
            if guess_round is None:
                return None
            if guess_round.status is RoundStatus.REVIEWING:
                return "Раунд уже проверяется ведущим; новые ответы не принимаются."

        return await self._submit_guess(telegram_user.id, cleaned)

    async def retry_generation(self, telegram_id: int, round_id: UUID) -> str:
        """Let a host enter a replacement prompt after image-generation failure."""
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await self._host_owned_round(session, telegram_id, round_id, lock=True)
                if round_.status not in {RoundStatus.WAITING_PROMPT, RoundStatus.WAITING_ANSWER}:
                    raise InvalidState("Этот раунд нельзя перезапустить сейчас.")
                round_.status = RoundStatus.WAITING_PROMPT
                round_.prompt = None
                round_.answer_variants = []
                round_.normalized_answer_variants = []
                round_.image_error_code = None
                round_.image_error_message = None
                round_.host_input_deadline_at = self._now() + timedelta(
                    seconds=self._settings.host_input_timeout_seconds
                )
                deadline = round_.host_input_deadline_at

        self._schedule_host_deadline(round_id, deadline)
        return "Пришлите новое описание для изображения."

    async def skip_round(self, telegram_id: int, round_id: UUID) -> str:
        """Allow the current host to skip a failed round explicitly."""
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await self._host_owned_round(session, telegram_id, round_id, lock=True)
                if round_.status in {
                    RoundStatus.FINISHED,
                    RoundStatus.TIMED_OUT,
                    RoundStatus.SKIPPED,
                }:
                    raise InvalidState("Этот раунд уже завершён.")
        await self._complete_round(round_id, reason=RoundFinishReason.SKIPPED)
        return "Раунд пропущен."

    async def review_guess(self, telegram_id: int, guess_id: UUID, *, accepted: bool) -> str:
        """Apply a host decision to a disputed answer, idempotently and in order."""
        round_id: UUID
        async with self._session_factory() as session:
            async with session.begin():
                guess = await session.scalar(
                    select(Guess)
                    .where(Guess.id == guess_id)
                    .options(selectinload(Guess.round).selectinload(Round.host_game_player))
                    .with_for_update()
                )
                if guess is None:
                    raise NotFound("Ответ для проверки не найден.")
                round_ = guess.round
                host_user = await session.scalar(
                    select(User).where(User.id == round_.host_game_player.user_id)
                )
                if host_user is None or host_user.telegram_id != telegram_id:
                    raise PermissionDenied("Подтверждать ответы может только ведущий.")
                if guess.status is not GuessStatus.PENDING_HOST:
                    raise InvalidState("Этот ответ уже обработан.")
                if accepted:
                    guess.status = GuessStatus.CORRECT_CANDIDATE
                    guess.host_decision = HostDecision.ACCEPTED
                    guess.match_method = GuessMatchMethod.HOST
                else:
                    guess.status = GuessStatus.INCORRECT
                    guess.host_decision = HostDecision.REJECTED
                guess.host_reviewed_at = self._now()
                guess.checked_at = self._now()
                round_id = round_.id

        await self._resolve_round(round_id)
        await self._notify_next_host_review(round_id)
        return "Решение сохранено."

    async def recover(self) -> None:
        """Recreate in-memory timers and resume recoverable work after restart."""
        now = self._now()
        async with self._session_factory() as session:
            rounds = list(
                (
                    await session.scalars(
                        select(Round).where(
                            Round.status.in_(
                                [
                                    RoundStatus.WAITING_PROMPT,
                                    RoundStatus.WAITING_ANSWER,
                                    RoundStatus.GENERATING_IMAGE,
                                    RoundStatus.BROADCASTING,
                                    RoundStatus.GUESSING,
                                    RoundStatus.REVIEWING,
                                ]
                            )
                        )
                    )
                ).all()
            )

        for round_ in rounds:
            if round_.status in {RoundStatus.WAITING_PROMPT, RoundStatus.WAITING_ANSWER}:
                if round_.host_input_deadline_at is not None:
                    self._schedule_host_deadline(round_.id, round_.host_input_deadline_at)
            elif round_.status in {RoundStatus.GENERATING_IMAGE, RoundStatus.BROADCASTING}:
                if round_.image_file_id:
                    self._spawn(self._rebroadcast_saved_image(round_.id))
                else:
                    self._spawn(self._generate_and_broadcast(round_.id))
            elif round_.status is RoundStatus.GUESSING and round_.guess_deadline_at is not None:
                self._schedule_guess_deadline(round_.id, round_.guess_deadline_at)
            elif round_.status is RoundStatus.REVIEWING:
                deadline = round_.review_deadline_at or now
                self._schedule_review_deadline(round_.id, deadline)
                self._spawn(self._notify_next_host_review(round_.id))

    async def close(self) -> None:
        """Cancel outstanding provider jobs during graceful process shutdown."""
        tasks = tuple(self._background_tasks)
        self._background_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def handle_host_deadline(self, round_id: UUID) -> None:
        """Skip a turn if the designated host does not provide required input."""
        async with self._session_factory() as session:
            round_ = await session.scalar(select(Round).where(Round.id == round_id))
            if round_ is None or round_.status not in {
                RoundStatus.WAITING_PROMPT,
                RoundStatus.WAITING_ANSWER,
            }:
                return
        await self._complete_round(round_id, reason=RoundFinishReason.HOST_UNAVAILABLE)

    async def handle_round_deadline(self, round_id: UUID) -> None:
        """Freeze guessing and give the host one final fair-review window."""
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round).where(Round.id == round_id).with_for_update()
                )
                if round_ is None or round_.status is not RoundStatus.GUESSING:
                    return
                round_.status = RoundStatus.REVIEWING
                round_.host_review_started_at = self._now()
                round_.review_deadline_at = self._now() + timedelta(
                    seconds=self._settings.host_review_timeout_seconds
                )
                review_deadline = round_.review_deadline_at

        self._schedule_review_deadline(round_id, review_deadline)
        await self._resolve_round(round_id)
        await self._notify_next_host_review(round_id)

    async def handle_review_deadline(self, round_id: UUID) -> None:
        """Avoid a stuck game when a host does not resolve disputed answers."""
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round)
                    .where(Round.id == round_id)
                    .options(selectinload(Round.guesses))
                    .with_for_update()
                )
                if round_ is None or round_.status is not RoundStatus.REVIEWING:
                    return
                for guess in round_.guesses:
                    if guess.status in _UNRESOLVED_GUESS_STATUSES:
                        guess.status = GuessStatus.INCORRECT
                        guess.rejection_reason = "review_timeout"
                        guess.checked_at = self._now()

        await self._resolve_round(round_id)

    async def _submit_prompt(self, telegram_id: int, prompt: str) -> str:
        if len(prompt) > 2000:
            raise ValidationError("Описание не должно быть длиннее 2000 символов.")
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await self._host_round_for_user(
                    session, telegram_id, [RoundStatus.WAITING_PROMPT], lock=True
                )
                if round_ is None:
                    raise InvalidState("Сейчас бот не ждёт от вас описание.")
                round_.prompt = prompt
                round_.status = RoundStatus.WAITING_ANSWER
                round_.host_input_deadline_at = self._now() + timedelta(
                    seconds=self._settings.host_input_timeout_seconds
                )
                deadline = round_.host_input_deadline_at
                round_id = round_.id

        self._schedule_host_deadline(round_id, deadline)
        return "Описание принято. Теперь отправьте правильный ответ; варианты разделяйте точкой с запятой."

    async def _submit_answer(self, telegram_id: int, answer_text: str) -> str:
        raw_variants = [piece.strip() for piece in answer_text.split(";") if piece.strip()]
        if not raw_variants:
            raise ValidationError("Отправьте хотя бы один вариант правильного ответа.")
        if len(raw_variants) > 10 or any(len(item) > 200 for item in raw_variants):
            raise ValidationError("Можно указать до 10 вариантов, каждый не длиннее 200 символов.")
        normalized_variants = normalize_variants(raw_variants)
        if not normalized_variants:
            raise ValidationError("Варианты ответа не должны быть пустыми.")

        async with self._session_factory() as session:
            async with session.begin():
                round_ = await self._host_round_for_user(
                    session, telegram_id, [RoundStatus.WAITING_ANSWER], lock=True
                )
                if round_ is None:
                    raise InvalidState("Сейчас бот не ждёт от вас правильный ответ.")
                round_.answer_variants = raw_variants
                round_.normalized_answer_variants = list(normalized_variants)
                round_.status = RoundStatus.GENERATING_IMAGE
                round_.host_input_deadline_at = None
                round_.image_error_code = None
                round_.image_error_message = None
                round_id = round_.id

        self._scheduler.cancel(self._host_key(round_id))
        self._spawn(self._generate_and_broadcast(round_id))
        return "Ответ сохранён. Генерирую изображение…"

    async def _submit_guess(self, telegram_id: int, raw_text: str) -> str:
        if len(raw_text) > 300:
            raise ValidationError("Ответ не должен быть длиннее 300 символов.")
        normalized = normalize_answer(raw_text)
        if not normalized:
            raise ValidationError("Ответ не должен быть пустым.")

        local_check = None
        guess_id: UUID | None = None
        round_id: UUID | None = None
        async with self._session_factory() as session:
            async with session.begin():
                context = await self._guess_context_for_user(session, telegram_id, lock=True)
                if context is None:
                    raise InvalidState("Сейчас вы не участвуете в угадывании.")
                round_, game_player = context
                if round_.status is not RoundStatus.GUESSING:
                    raise InvalidState("Раунд уже завершён или проверяется ведущим.")

                guesses = list(
                    (
                        await session.scalars(
                            select(Guess)
                            .where(
                                Guess.round_id == round_.id,
                                Guess.game_player_id == game_player.id,
                            )
                            .order_by(Guess.sequence_number.desc())
                        )
                    ).all()
                )
                if len(guesses) >= self._settings.max_guesses_per_player:
                    raise InvalidState("Лимит ответов на этот раунд исчерпан.")
                if guesses and guesses[0].received_at is not None:
                    elapsed = (self._now() - guesses[0].received_at).total_seconds()
                    if elapsed < self._settings.guess_cooldown_seconds:
                        raise InvalidState("Отправляйте ответы не чаще одного раза в две секунды.")

                sequence_number = await session.scalar(
                    select(func.coalesce(func.max(Guess.sequence_number), 0) + 1).where(
                        Guess.round_id == round_.id
                    )
                )
                local_check = evaluate_answer(raw_text, round_.answer_variants)
                guess = Guess(
                    round_id=round_.id,
                    game_player_id=game_player.id,
                    sequence_number=int(sequence_number),
                    raw_text=raw_text,
                    normalized_text=normalized,
                    status=GuessStatus.CHECKING,
                    check_started_at=self._now(),
                    fuzzy_score=(
                        Decimal(str(round(local_check.score, 2)))
                        if local_check.score is not None
                        else None
                    ),
                    match_method=self._persisted_match_method(local_check.method),
                )
                session.add(guess)
                await session.flush()
                guess_id = guess.id
                round_id = round_.id

                if local_check.verdict is LocalAnswerVerdict.CORRECT:
                    guess.status = GuessStatus.CORRECT_CANDIDATE
                    guess.checked_at = self._now()
                elif local_check.verdict is LocalAnswerVerdict.INCORRECT:
                    guess.status = GuessStatus.INCORRECT
                    guess.checked_at = self._now()

        assert local_check is not None and guess_id is not None and round_id is not None
        if local_check.requires_ai:
            self._spawn(self._judge_guess(guess_id))
            return "Проверяю смысл ответа…"
        if local_check.is_correct:
            await self._resolve_round(round_id)
            return "Ответ принят в обработку."
        return "Пока не совпало — можно попробовать ещё."

    async def _judge_guess(self, guess_id: UUID) -> None:
        """Run Gemini only for a locally ambiguous answer and persist its audit trail."""
        async with self._session_factory() as session:
            guess = await session.scalar(
                select(Guess)
                .where(Guess.id == guess_id)
                .options(selectinload(Guess.round))
            )
            if guess is None or guess.status is not GuessStatus.CHECKING:
                return
            round_ = guess.round
            answer_variants = list(round_.answer_variants)
            raw_text = guess.raw_text
            round_id = round_.id

        response: AnswerJudgementResponse | None = None
        error_text: str | None = None
        for attempt in range(2):
            try:
                response = await self._openrouter.judge_answer(raw_text, answer_variants)
                break
            except OpenRouterError as error:
                error_text = str(error)
                if not error.retryable or attempt == 1:
                    break
                await asyncio.sleep(0.5 * (attempt + 1))

        async with self._session_factory() as session:
            async with session.begin():
                guess = await session.scalar(
                    select(Guess).where(Guess.id == guess_id).with_for_update()
                )
                if guess is None or guess.status is not GuessStatus.CHECKING:
                    return
                guess.gemini_checked_at = self._now()
                guess.checked_at = self._now()
                guess.match_method = GuessMatchMethod.GEMINI
                if response is None:
                    guess.status = GuessStatus.PENDING_HOST
                    guess.gemini_reason = error_text or "Не удалось получить ответ модели."
                else:
                    judgement = response.judgement
                    guess.gemini_verdict = GeminiVerdict(judgement.verdict.value)
                    guess.gemini_confidence = Decimal(str(judgement.confidence))
                    guess.gemini_reason = judgement.reason
                    guess.gemini_model = response.model
                    guess.gemini_request_id = response.request_id
                    guess.gemini_usage = self._usage_payload(response.usage)
                    guess.gemini_cost = self._usage_cost(response.usage)
                    if judgement.is_confident and judgement.verdict is AIAnswerVerdict.CORRECT:
                        guess.status = GuessStatus.CORRECT_CANDIDATE
                    elif judgement.is_confident and judgement.verdict is AIAnswerVerdict.INCORRECT:
                        guess.status = GuessStatus.INCORRECT
                    else:
                        guess.status = GuessStatus.PENDING_HOST

        await self._resolve_round(round_id)
        await self._notify_next_host_review(round_id)

    async def _generate_and_broadcast(self, round_id: UUID) -> None:
        """Generate an image once and then fan it out through Telegram file IDs."""
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round).where(Round.id == round_id).with_for_update()
                )
                if round_ is None or round_.status not in {
                    RoundStatus.GENERATING_IMAGE,
                    RoundStatus.BROADCASTING,
                }:
                    return
                if not round_.prompt:
                    return
                round_.status = RoundStatus.GENERATING_IMAGE
                round_.image_generation_attempts += 1
                round_.image_generation_started_at = self._now()
                prompt = round_.prompt

        result: ImageGenerationResult | None = None
        error: OpenRouterError | Exception | None = None
        for attempt in range(2):
            try:
                result = await self._openrouter.generate_image(prompt)
                break
            except OpenRouterError as caught:
                error = caught
                if not caught.retryable or attempt == 1:
                    break
                await asyncio.sleep(1 + attempt)
            except Exception as caught:  # Defensive: never let an unhandled provider error stall a game.
                logger.exception("Unexpected image generation error", exc_info=caught)
                error = caught
                break

        if result is None:
            await self._mark_generation_failed(round_id, error)
            return
        await self._broadcast_new_image(round_id, result)

    async def _broadcast_new_image(self, round_id: UUID, result: ImageGenerationResult) -> None:
        recipients = await self._round_recipients(round_id)
        if not recipients:
            await self._complete_round(round_id, reason=RoundFinishReason.SKIPPED)
            return

        file_id: str | None = None
        sent_ids: set[int] = set()
        for game_player_id, telegram_id in recipients:
            try:
                if file_id is None:
                    message = await self._bot.send_photo(
                        telegram_id,
                        BufferedInputFile(result.image_bytes, filename="round.png"),
                        caption="Угадайте историю или ситуацию. Время пошло после рассылки!",
                    )
                    file_id = message.photo[-1].file_id
                else:
                    await self._bot.send_photo(
                        telegram_id,
                        file_id,
                        caption="Угадайте историю или ситуацию. Время пошло после рассылки!",
                    )
                sent_ids.add(telegram_id)
            except TelegramAPIError:
                logger.info("Cannot deliver round image to telegram user %s", telegram_id)
                await self._deactivate_game_player(game_player_id)

        if file_id is None:
            await self._complete_round(round_id, reason=RoundFinishReason.SKIPPED)
            return

        deadline: datetime | None = None
        host_telegram_id: int | None = None
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round)
                    .where(Round.id == round_id)
                    .options(selectinload(Round.host_game_player).selectinload(GamePlayer.user))
                    .with_for_update()
                )
                if round_ is None or round_.status is not RoundStatus.GENERATING_IMAGE:
                    return
                round_.status = RoundStatus.GUESSING
                round_.image_file_id = file_id
                round_.image_model = result.model
                round_.image_resolution = self._settings.image_resolution
                round_.image_aspect_ratio = self._settings.image_aspect_ratio
                round_.image_request_id = result.request_id
                round_.image_usage = self._usage_payload(result.usage)
                round_.image_cost = self._usage_cost(result.usage)
                round_.image_generation_finished_at = self._now()
                round_.broadcast_started_at = round_.broadcast_started_at or self._now()
                round_.broadcast_finished_at = self._now()
                round_.broadcast_state = {"sent_to": sorted(sent_ids)}
                round_.guess_deadline_at = self._now() + timedelta(
                    seconds=self._settings.round_timeout_seconds
                )
                deadline = round_.guess_deadline_at
                host_telegram_id = round_.host_game_player.user.telegram_id

        assert deadline is not None
        self._schedule_guess_deadline(round_id, deadline)
        if host_telegram_id is not None:
            await self._safe_send_photo(
                host_telegram_id,
                file_id,
                "Это изображение вашего раунда. Игрокам оно уже отправлено — "
                "вы не участвуете в угадывании.",
            )

    async def _rebroadcast_saved_image(self, round_id: UUID) -> None:
        """Use Telegram's persisted file ID to recover a half-complete broadcast."""
        async with self._session_factory() as session:
            round_ = await session.scalar(select(Round).where(Round.id == round_id))
            if round_ is None or not round_.image_file_id:
                return
            file_id = round_.image_file_id

        for game_player_id, telegram_id in await self._round_recipients(round_id):
            try:
                await self._bot.send_photo(
                    telegram_id,
                    file_id,
                    caption="Изображение текущего раунда. Угадайте историю или ситуацию.",
                )
            except TelegramAPIError:
                await self._deactivate_game_player(game_player_id)

        host_telegram_id = await self._round_host_telegram_id(round_id)
        if host_telegram_id is not None:
            await self._safe_send_photo(
                host_telegram_id,
                file_id,
                "Это изображение вашего раунда. Вы не участвуете в угадывании.",
            )

    async def _mark_generation_failed(
        self, round_id: UUID, error: OpenRouterError | Exception | None
    ) -> None:
        host_telegram_id: int | None = None
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round)
                    .where(Round.id == round_id)
                    .options(selectinload(Round.host_game_player).selectinload(GamePlayer.user))
                    .with_for_update()
                )
                if round_ is None or round_.status is not RoundStatus.GENERATING_IMAGE:
                    return
                round_.status = RoundStatus.WAITING_PROMPT
                status_code = getattr(error, "status_code", None)
                round_.image_error_code = str(status_code) if status_code is not None else None
                round_.image_error_message = str(error)[:500] if error else "Неизвестная ошибка"
                round_.host_input_deadline_at = self._now() + timedelta(
                    seconds=self._settings.host_input_timeout_seconds
                )
                host_telegram_id = round_.host_game_player.user.telegram_id
                deadline = round_.host_input_deadline_at

        self._schedule_host_deadline(round_id, deadline)
        if host_telegram_id is not None:
            await self._safe_send(
                host_telegram_id,
                "Не удалось сгенерировать изображение. Измените описание или пропустите раунд.",
                reply_markup=generation_failed(round_id),
            )

    async def _resolve_round(self, round_id: UUID) -> None:
        """Select the first valid candidate only after earlier disputes resolve."""
        completion: _RoundCompletion | None = None
        review_deadline: datetime | None = None
        should_notify_host = False
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round)
                    .where(Round.id == round_id)
                    .options(
                        selectinload(Round.guesses),
                        selectinload(Round.host_game_player).selectinload(GamePlayer.user),
                        selectinload(Round.game)
                        .selectinload(Game.players)
                        .selectinload(GamePlayer.user),
                        selectinload(Round.game).selectinload(Game.room),
                        selectinload(Round.game).selectinload(Game.rounds),
                    )
                    .with_for_update()
                )
                if round_ is None or round_.status not in {RoundStatus.GUESSING, RoundStatus.REVIEWING}:
                    return

                guesses = sorted(round_.guesses, key=lambda item: item.sequence_number)
                candidate = next(
                    (item for item in guesses if item.status is GuessStatus.CORRECT_CANDIDATE),
                    None,
                )
                if candidate is not None:
                    earlier = [item for item in guesses if item.sequence_number < candidate.sequence_number]
                    blockers = [item for item in earlier if item.status in _UNRESOLVED_GUESS_STATUSES]
                    if blockers:
                        should_notify_host = True
                        if round_.status is RoundStatus.GUESSING:
                            round_.status = RoundStatus.REVIEWING
                            round_.host_review_started_at = self._now()
                            round_.review_deadline_at = self._now() + timedelta(
                                seconds=self._settings.host_review_timeout_seconds
                            )
                            review_deadline = round_.review_deadline_at
                    else:
                        completion = self._finish_with_winner(round_, candidate)
                elif round_.status is RoundStatus.REVIEWING:
                    unresolved = [item for item in guesses if item.status in _UNRESOLVED_GUESS_STATUSES]
                    if unresolved:
                        should_notify_host = True
                        if round_.review_deadline_at is None:
                            round_.review_deadline_at = self._now() + timedelta(
                                seconds=self._settings.host_review_timeout_seconds
                            )
                            review_deadline = round_.review_deadline_at
                    else:
                        completion = self._finish_without_winner(round_, RoundFinishReason.TIMEOUT)

        if review_deadline is not None:
            self._schedule_review_deadline(round_id, review_deadline)
        if should_notify_host:
            await self._notify_next_host_review(round_id)
        if completion is not None:
            await self._announce_completion(completion)

    async def _complete_round(self, round_id: UUID, *, reason: RoundFinishReason) -> None:
        completion: _RoundCompletion | None = None
        async with self._session_factory() as session:
            async with session.begin():
                round_ = await session.scalar(
                    select(Round)
                    .where(Round.id == round_id)
                    .options(
                        selectinload(Round.guesses),
                        selectinload(Round.host_game_player).selectinload(GamePlayer.user),
                        selectinload(Round.game)
                        .selectinload(Game.players)
                        .selectinload(GamePlayer.user),
                        selectinload(Round.game).selectinload(Game.room),
                        selectinload(Round.game).selectinload(Game.rounds),
                    )
                    .with_for_update()
                )
                if round_ is None or round_.status in {
                    RoundStatus.FINISHED,
                    RoundStatus.TIMED_OUT,
                    RoundStatus.SKIPPED,
                }:
                    return
                completion = self._finish_without_winner(round_, reason)

        if completion is not None:
            await self._announce_completion(completion)

    def _finish_with_winner(self, round_: Round, winning_guess: Guess) -> _RoundCompletion:
        """Mutate loaded entities to finish a round and create the next turn."""
        winning_guess.status = GuessStatus.WINNER
        winning_guess.finalized_at = self._now()
        round_.winner_game_player_id = winning_guess.game_player_id
        round_.provisional_winner_game_player_id = winning_guess.game_player_id
        round_.winner_declared_at = self._now()
        round_.status = RoundStatus.FINISHED
        round_.finish_reason = RoundFinishReason.WINNER
        round_.finished_at = self._now()
        winner = next(
            player for player in round_.game.players if player.id == winning_guess.game_player_id
        )
        winner.score += 1
        for guess in round_.guesses:
            if guess.id == winning_guess.id:
                continue
            if guess.status is GuessStatus.CORRECT_CANDIDATE:
                guess.status = GuessStatus.SUPERSEDED
            elif guess.status in _UNRESOLVED_GUESS_STATUSES:
                guess.status = GuessStatus.LATE
            guess.finalized_at = self._now()
        return self._advance_game(
            round_,
            winner_name=self._user_label(winner.user),
            winner_telegram_id=winner.user.telegram_id,
        )

    def _finish_without_winner(
        self, round_: Round, reason: RoundFinishReason
    ) -> _RoundCompletion:
        """End a skipped or timed-out turn, then proceed through the fixed roster."""
        round_.finish_reason = reason
        round_.finished_at = self._now()
        round_.status = (
            RoundStatus.SKIPPED
            if reason in {RoundFinishReason.SKIPPED, RoundFinishReason.HOST_UNAVAILABLE, RoundFinishReason.GENERATION_FAILED}
            else RoundStatus.TIMED_OUT
        )
        for guess in round_.guesses:
            if guess.status in _UNRESOLVED_GUESS_STATUSES or guess.status is GuessStatus.CORRECT_CANDIDATE:
                guess.status = GuessStatus.LATE
                guess.finalized_at = self._now()
        return self._advance_game(round_, winner_name=None, winner_telegram_id=None)

    def _advance_game(
        self,
        round_: Round,
        *,
        winner_name: str | None,
        winner_telegram_id: int | None,
    ) -> _RoundCompletion:
        """Create the next active host round or close the game with a score table."""
        game = round_.game
        ordered_players = sorted(game.players, key=lambda player: player.host_order)
        current_host_order = round_.host_game_player.host_order
        next_host = next(
            (
                player
                for player in ordered_players
                if player.is_active and player.host_order > current_host_order
            ),
            None,
        )
        next_round_id: UUID | None = None
        if next_host is not None:
            next_round = self._new_round(game, next_host, round_number=round_.round_number + 1)
            game.rounds.append(next_round)
            next_round_id = next_round.id
        else:
            game.status = GameStatus.FINISHED
            game.ended_at = self._now()
            game.room.status = RoomStatus.FINISHED
            game.room.finished_at = self._now()

        active_players = [player for player in ordered_players if player.is_active]
        answer = round_.answer_variants[0] if round_.answer_variants else "—"
        return _RoundCompletion(
            round_id=round_.id,
            round_number=round_.round_number,
            answer=answer,
            winner_name=winner_name,
            winner_telegram_id=winner_telegram_id,
            recipient_ids=tuple(player.user.telegram_id for player in active_players),
            next_round_id=next_round_id,
            game_finished=next_round_id is None,
            score_rows=tuple(
                sorted(
                    ((self._user_label(player.user), player.score) for player in ordered_players),
                    key=lambda row: (-row[1], row[0].casefold()),
                )
            ),
        )

    async def _announce_completion(self, completion: _RoundCompletion) -> None:
        """Notify players only after the finishing transaction has committed."""
        self._cancel_round_deadlines(completion.round_id)
        if completion.winner_name is not None:
            message = (
                f"Раунд {completion.round_number} завершён! Правильный ответ: «{completion.answer}».\n"
                f"Первым правильно ответил(а): {completion.winner_name}."
            )
        else:
            message = (
                f"Раунд {completion.round_number} завершён. Правильный ответ: «{completion.answer}».\n"
                "В этот раз победителя нет."
            )
        await self._send_many(completion.recipient_ids, message)

        if completion.game_finished:
            await self._send_many(completion.recipient_ids, score_table(list(completion.score_rows)))
        elif completion.next_round_id is not None:
            await self._announce_waiting_prompt(completion.next_round_id)

    async def _announce_waiting_prompt(self, round_id: UUID) -> None:
        """Tell the next host what to enter and schedule host-input timeout."""
        async with self._session_factory() as session:
            round_ = await session.scalar(
                select(Round)
                .where(Round.id == round_id)
                .options(
                    selectinload(Round.host_game_player).selectinload(GamePlayer.user),
                    selectinload(Round.game)
                    .selectinload(Game.players)
                    .selectinload(GamePlayer.user),
                )
            )
            if round_ is None or round_.status is not RoundStatus.WAITING_PROMPT:
                return
            host_id = round_.host_game_player.user.telegram_id
            other_ids = tuple(
                player.user.telegram_id
                for player in round_.game.players
                if player.is_active and player.id != round_.host_game_player_id
            )
            deadline = round_.host_input_deadline_at
            round_number = round_.round_number

        await self._safe_send(
            host_id,
            f"Вы ведущий раунда {round_number}. Отправьте описание для генерации изображения.\n"
            "Не пишите правильный ответ в описании — бот спросит его отдельно.",
        )
        await self._send_many(other_ids, f"Раунд {round_number}: ведущий готовит изображение…")
        if deadline is not None:
            self._schedule_host_deadline(round_id, deadline)

    async def _notify_next_host_review(self, round_id: UUID) -> None:
        """Show the earliest unreviewed disputed guess to the host exactly once."""
        host_telegram_id: int | None = None
        guess_id: UUID | None = None
        guess_text: str | None = None
        reason: str | None = None
        async with self._session_factory() as session:
            async with session.begin():
                row = await session.execute(
                    select(Guess, Round, User)
                    .join(Round, Guess.round_id == Round.id)
                    .join(GamePlayer, Round.host_game_player_id == GamePlayer.id)
                    .join(User, GamePlayer.user_id == User.id)
                    .where(Guess.round_id == round_id, Guess.status == GuessStatus.PENDING_HOST)
                    .order_by(Guess.sequence_number)
                    .limit(1)
                    .with_for_update()
                )
                item = row.first()
                if item is None:
                    return
                guess, _, host_user = item
                if guess.host_review_note is not None:
                    return
                guess.host_review_note = _NOTIFIED_MARKER
                host_telegram_id = host_user.telegram_id
                guess_id = guess.id
                guess_text = guess.raw_text
                reason = guess.gemini_reason

        if host_telegram_id is not None and guess_id is not None and guess_text is not None:
            suffix = f"\nПричина: {reason}" if reason else ""
            await self._safe_send(
                host_telegram_id,
                f"Спорный ответ игрока: «{guess_text}». Засчитать его?{suffix}",
                reply_markup=host_review(guess_id),
            )

    async def _host_round_for_user(
        self,
        session: AsyncSession,
        telegram_id: int,
        statuses: list[RoundStatus],
        *,
        lock: bool = False,
    ) -> Round | None:
        stmt = (
            select(Round)
            .join(Game, Round.game_id == Game.id)
            .join(GamePlayer, Round.host_game_player_id == GamePlayer.id)
            .join(User, GamePlayer.user_id == User.id)
            .where(
                User.telegram_id == telegram_id,
                Game.status == GameStatus.IN_PROGRESS,
                Round.status.in_(statuses),
            )
            .order_by(Round.created_at.desc())
        )
        if lock:
            stmt = stmt.with_for_update()
        return await session.scalar(stmt)

    async def _host_owned_round(
        self,
        session: AsyncSession,
        telegram_id: int,
        round_id: UUID,
        *,
        lock: bool = False,
    ) -> Round:
        stmt = (
            select(Round)
            .join(GamePlayer, Round.host_game_player_id == GamePlayer.id)
            .join(User, GamePlayer.user_id == User.id)
            .where(Round.id == round_id, User.telegram_id == telegram_id)
        )
        if lock:
            stmt = stmt.with_for_update()
        round_ = await session.scalar(stmt)
        if round_ is None:
            raise PermissionDenied("Это не ваш раунд.")
        return round_

    async def _guess_round_for_user(self, session: AsyncSession, telegram_id: int) -> Round | None:
        context = await self._guess_context_for_user(session, telegram_id)
        return context[0] if context is not None else None

    async def _guess_context_for_user(
        self, session: AsyncSession, telegram_id: int, *, lock: bool = False
    ) -> tuple[Round, GamePlayer] | None:
        stmt = (
            select(Round, GamePlayer)
            .join(Game, Round.game_id == Game.id)
            .join(GamePlayer, GamePlayer.game_id == Game.id)
            .join(User, GamePlayer.user_id == User.id)
            .where(
                User.telegram_id == telegram_id,
                Game.status == GameStatus.IN_PROGRESS,
                GamePlayer.is_active.is_(True),
                GamePlayer.id != Round.host_game_player_id,
                Round.status.in_([RoundStatus.GUESSING, RoundStatus.REVIEWING]),
            )
            .order_by(Round.created_at.desc())
        )
        if lock:
            stmt = stmt.with_for_update(of=Round)
        return (await session.execute(stmt)).first()

    async def _active_room_for_user(
        self, session: AsyncSession, telegram_id: int, *, lock: bool = False
    ) -> Room | None:
        stmt = (
            select(Room)
            .join(RoomPlayer, RoomPlayer.room_id == Room.id)
            .join(User, RoomPlayer.user_id == User.id)
            .where(
                User.telegram_id == telegram_id,
                RoomPlayer.is_active.is_(True),
                Room.status.in_([RoomStatus.OPEN, RoomStatus.IN_GAME]),
            )
            .options(selectinload(Room.players).selectinload(RoomPlayer.user), selectinload(Room.owner))
            .order_by(Room.created_at.desc())
        )
        if lock:
            stmt = stmt.with_for_update()
        return await session.scalar(stmt)

    async def _upsert_user(self, session: AsyncSession, telegram_user: TelegramUser) -> User:
        user = await session.scalar(
            select(User).where(User.telegram_id == telegram_user.id).with_for_update()
        )
        if user is None:
            user = User(telegram_id=telegram_user.id)
            session.add(user)
            await session.flush()
        user.username = telegram_user.username
        user.first_name = telegram_user.first_name
        user.last_name = telegram_user.last_name
        user.language_code = telegram_user.language_code
        user.last_seen_at = self._now()
        user.is_blocked = False
        return user

    async def _new_room_code(self, session: AsyncSession) -> str:
        for _ in range(20):
            code = "".join(random.SystemRandom().choice(_CODE_ALPHABET) for _ in range(6))
            exists = await session.scalar(select(Room.id).where(Room.code == code))
            if exists is None:
                return code
        raise InvalidState("Не удалось создать уникальный код комнаты. Попробуйте ещё раз.")

    def _new_round(self, game: Game, host: GamePlayer, *, round_number: int) -> Round:
        return Round(
            id=uuid4(),
            game_id=game.id,
            round_number=round_number,
            host_game_player_id=host.id,
            status=RoundStatus.WAITING_PROMPT,
            host_input_deadline_at=self._now()
            + timedelta(seconds=self._settings.host_input_timeout_seconds),
        )

    def _room_view(self, room: Room, telegram_id: int) -> RoomView:
        players = sorted(
            (player for player in room.players if player.is_active),
            key=lambda player: player.joined_order,
        )
        return RoomView(
            room_code=room.code,
            status=room.status.value,
            owner_telegram_id=room.owner.telegram_id,
            player_names=tuple(self._user_label(player.user) for player in players),
            player_count=len(players),
            min_players=int(room.settings.get("min_players", self._settings.min_players)),
            is_owner=room.owner.telegram_id == telegram_id,
        )

    async def _round_recipients(self, round_id: UUID) -> list[tuple[UUID, int]]:
        async with self._session_factory() as session:
            row = await session.execute(
                select(Round.game_id, Round.host_game_player_id).where(Round.id == round_id)
            )
            result = row.first()
            if result is None:
                return []
            game_id, host_id = result
            rows = await session.execute(
                select(GamePlayer.id, User.telegram_id)
                .join(User, GamePlayer.user_id == User.id)
                .where(
                    GamePlayer.game_id == game_id,
                    GamePlayer.is_active.is_(True),
                    GamePlayer.id != host_id,
                )
                .order_by(GamePlayer.host_order)
            )
            return list(rows.all())

    async def _round_host_telegram_id(self, round_id: UUID) -> int | None:
        """Return the host's Telegram ID without making them an answer recipient."""
        async with self._session_factory() as session:
            return await session.scalar(
                select(User.telegram_id)
                .join(GamePlayer, GamePlayer.user_id == User.id)
                .join(Round, Round.host_game_player_id == GamePlayer.id)
                .where(Round.id == round_id)
            )

    async def _deactivate_game_player(self, game_player_id: UUID) -> None:
        async with self._session_factory() as session:
            async with session.begin():
                game_player = await session.scalar(
                    select(GamePlayer).where(GamePlayer.id == game_player_id).with_for_update()
                )
                if game_player is not None:
                    game_player.is_active = False
                    game_player.deactivated_at = self._now()

    def _schedule_host_deadline(self, round_id: UUID, deadline: datetime) -> None:
        self._scheduler.schedule(self._host_key(round_id), deadline, self.handle_host_deadline, round_id)

    def _schedule_guess_deadline(self, round_id: UUID, deadline: datetime) -> None:
        self._scheduler.schedule(self._guess_key(round_id), deadline, self.handle_round_deadline, round_id)

    def _schedule_review_deadline(self, round_id: UUID, deadline: datetime) -> None:
        self._scheduler.schedule(self._review_key(round_id), deadline, self.handle_review_deadline, round_id)

    def _cancel_round_deadlines(self, round_id: UUID) -> None:
        self._scheduler.cancel(self._host_key(round_id))
        self._scheduler.cancel(self._guess_key(round_id))
        self._scheduler.cancel(self._review_key(round_id))

    @staticmethod
    def _host_key(round_id: UUID) -> str:
        return f"host:{round_id}"

    @staticmethod
    def _guess_key(round_id: UUID) -> str:
        return f"guess:{round_id}"

    @staticmethod
    def _review_key(round_id: UUID) -> str:
        return f"review:{round_id}"

    def _spawn(self, coroutine: Any) -> None:
        task = asyncio.create_task(coroutine)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        task.add_done_callback(self._log_background_exception)

    @staticmethod
    def _log_background_exception(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        exception = task.exception()
        if exception is not None:
            logger.exception("Background game task failed", exc_info=exception)

    async def _safe_send(self, telegram_id: int, text: str, **kwargs: Any) -> None:
        try:
            await self._bot.send_message(telegram_id, text, **kwargs)
        except TelegramAPIError:
            logger.info("Cannot send Telegram message to %s", telegram_id)

    async def _safe_send_photo(self, telegram_id: int, photo: Any, caption: str) -> None:
        try:
            await self._bot.send_photo(telegram_id, photo, caption=caption)
        except TelegramAPIError:
            logger.info("Cannot send Telegram photo to %s", telegram_id)

    async def _send_many(self, telegram_ids: tuple[int, ...], text: str) -> None:
        for telegram_id in telegram_ids:
            await self._safe_send(telegram_id, text)

    @staticmethod
    def _persisted_match_method(method: AnswerMatchMethod) -> GuessMatchMethod | None:
        if method is AnswerMatchMethod.EXACT:
            return GuessMatchMethod.EXACT
        if method is AnswerMatchMethod.FUZZY:
            return GuessMatchMethod.FUZZY
        return None

    @staticmethod
    def _usage_payload(usage: Any) -> dict[str, Any] | None:
        if usage is None:
            return None
        return usage.model_dump(exclude_none=True)

    @staticmethod
    def _usage_cost(usage: Any) -> Decimal | None:
        if usage is None or usage.cost is None:
            return None
        return Decimal(str(usage.cost))

    @staticmethod
    def _user_label(user: User) -> str:
        if user.first_name:
            return user.first_name
        if user.username:
            return f"@{user.username}"
        return f"Игрок {user.telegram_id}"

    @staticmethod
    def _now() -> datetime:
        return datetime.now(UTC)
