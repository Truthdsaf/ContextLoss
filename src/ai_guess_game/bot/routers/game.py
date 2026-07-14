"""Private-chat handlers for the game lobby and active rounds.

The router deliberately knows only about ``GameService`` return values.  State
transitions, authorization, and all persistence remain in the service layer.
"""

from __future__ import annotations

from uuid import UUID

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from ai_guess_game.bot.formatters import room_text
from ai_guess_game.bot.keyboards import main_menu, room_lobby
from ai_guess_game.services.errors import DomainError
from ai_guess_game.services.game import GameService
from ai_guess_game.services.views import RoomView

router = Router(name="game")
router.message.filter(F.chat.type == "private")
router.callback_query.filter(F.message.chat.type == "private")

_GENERIC_DOMAIN_ERROR = "Не удалось выполнить действие. Попробуйте ещё раз."
_MISSING_ROOM = "У вас нет активной комнаты."
_STALE_CALLBACK = "Эта кнопка больше недоступна."


def _domain_error_text(error: DomainError) -> str:
    """Return a safe fallback when a domain exception has no explanatory text."""
    return str(error).strip() or _GENERIC_DOMAIN_ERROR


def _start_join_code(argument: str | None) -> str | None:
    """Extract a room code from the public ``join_CODE`` deep-link payload."""
    if not argument:
        return None

    prefix, separator, code = argument.strip().partition("_")
    if prefix.casefold() != "join" or not separator or not code:
        return None
    return code


def _callback_uuid(value: str) -> UUID | None:
    """Parse persistent UUIDs embedded by inline keyboards."""
    try:
        return UUID(value)
    except ValueError:
        return None


async def _bot_username(message: Message) -> str | None:
    """Fetch the username used for the room deep link without blocking the lobby."""
    try:
        return (await message.bot.get_me()).username
    except TelegramAPIError:
        return None


async def _edit_or_ignore_unchanged(
    message: Message, text: str, reply_markup: InlineKeyboardMarkup
) -> None:
    """Replace a bot message, silently accepting Telegram's no-op response."""
    try:
        await message.edit_text(text, reply_markup=reply_markup)
    except TelegramBadRequest as error:
        if "message is not modified" not in str(error).lower():
            raise


async def _show_room(message: Message, room: RoomView, *, replace: bool = False) -> None:
    """Render the service DTO with no dependency on ORM entities."""
    text = room_text(room, bot_username=await _bot_username(message))
    reply_markup = room_lobby(can_start=room.can_start, is_owner=room.is_owner)
    if replace:
        await _edit_or_ignore_unchanged(message, text, reply_markup)
        return
    await message.answer(text, reply_markup=reply_markup)


async def _show_current_room(
    message: Message, game_service: GameService, telegram_id: int, *, replace: bool = False
) -> None:
    """Show a user's current room or return them to the main menu."""
    room = await game_service.room_for_user(telegram_id)
    if room is None:
        if replace:
            await _edit_or_ignore_unchanged(message, _MISSING_ROOM, main_menu())
            return
        await message.answer(_MISSING_ROOM, reply_markup=main_menu())
        return
    await _show_room(message, room, replace=replace)


async def _answer_message_domain_error(message: Message, error: DomainError) -> None:
    await message.answer(_domain_error_text(error), reply_markup=main_menu())


async def _callback_message(callback: CallbackQuery) -> Message | None:
    """Return the keyboard's source message, or close an expired callback."""
    if isinstance(callback.message, Message):
        return callback.message
    await callback.answer(_STALE_CALLBACK, show_alert=True)
    return None


async def _answer_callback_domain_error(callback: CallbackQuery, error: DomainError) -> None:
    """Domain failures from buttons should be visible without creating extra spam."""
    await callback.answer(_domain_error_text(error)[:200], show_alert=True)


@router.message(CommandStart())
async def start_command(
    message: Message,
    command: CommandObject,
    game_service: GameService,
) -> None:
    """Open the main menu or join a room via ``/start join_CODE``."""
    user = message.from_user
    if user is None:
        return

    argument = (command.args or "").strip()
    if argument:
        code = _start_join_code(argument)
        if code is None:
            await message.answer(
                "Некорректная ссылка приглашения. Откройте новую ссылку от создателя комнаты.",
                reply_markup=main_menu(),
            )
            return

        try:
            room = await game_service.join_room(user, code)
        except DomainError as error:
            await _answer_message_domain_error(message, error)
            return

        await message.answer("Вы присоединились к комнате.")
        await _show_room(message, room)
        return

    try:
        await _show_current_room(message, game_service, user.id)
    except DomainError as error:
        await _answer_message_domain_error(message, error)


@router.message(Command("create"))
async def create_command(message: Message, game_service: GameService) -> None:
    """Create a lobby owned by the sender."""
    user = message.from_user
    if user is None:
        return

    try:
        room = await game_service.create_room(user)
    except DomainError as error:
        await _answer_message_domain_error(message, error)
        return
    await _show_room(message, room, replace=True)


@router.message(Command("join"))
async def join_command(
    message: Message,
    command: CommandObject,
    game_service: GameService,
) -> None:
    """Join an existing lobby with ``/join ROOM_CODE``."""
    user = message.from_user
    if user is None:
        return

    code = (command.args or "").strip()
    if not code:
        await message.answer("Укажите код комнаты: /join ABCD", reply_markup=main_menu())
        return

    try:
        room = await game_service.join_room(user, code)
    except DomainError as error:
        await _answer_message_domain_error(message, error)
        return

    await message.answer("Вы присоединились к комнате.")
    await _show_room(message, room)


@router.message(Command("room"))
async def room_command(message: Message, game_service: GameService) -> None:
    """Show the sender's active room."""
    user = message.from_user
    if user is None:
        return

    try:
        await _show_current_room(message, game_service, user.id)
    except DomainError as error:
        await _answer_message_domain_error(message, error)


@router.message(Command("startgame"))
async def start_game_command(message: Message, game_service: GameService) -> None:
    """Ask the owner to start the current lobby."""
    user = message.from_user
    if user is None:
        return

    try:
        await game_service.start_game(user.id)
    except DomainError as error:
        await _answer_message_domain_error(message, error)


@router.message(Command("leave"))
async def leave_command(message: Message, game_service: GameService) -> None:
    """Leave the sender's active room."""
    user = message.from_user
    if user is None:
        return

    try:
        await game_service.leave_room(user.id)
    except DomainError as error:
        await _answer_message_domain_error(message, error)
        return
    await message.answer("Вы вышли из комнаты.", reply_markup=main_menu())


@router.message(F.text & ~F.text.startswith("/"))
async def text_input(message: Message, game_service: GameService) -> None:
    """Pass host prompts, answers, and player guesses to the game service."""
    user = message.from_user
    text = message.text
    if user is None or text is None:
        return

    try:
        result = await game_service.handle_text(user, text)
    except DomainError as error:
        await _answer_message_domain_error(message, error)
        return
    if result:
        await message.answer(result)


@router.callback_query(F.data == "menu:create")
async def menu_create_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Create a room from the main menu."""
    message = await _callback_message(callback)
    if message is None:
        return

    try:
        room = await game_service.create_room(callback.from_user)
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer()
    await _show_room(message, room)


@router.callback_query(F.data == "menu:room")
async def menu_room_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Show the room from the main menu."""
    message = await _callback_message(callback)
    if message is None:
        return

    try:
        await _show_current_room(message, game_service, callback.from_user.id, replace=True)
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer()


@router.callback_query(F.data == "room:refresh")
async def room_refresh_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Render fresh lobby state after a player joins or leaves."""
    message = await _callback_message(callback)
    if message is None:
        return

    try:
        await _show_current_room(message, game_service, callback.from_user.id, replace=True)
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer()


@router.callback_query(F.data == "room:need_players")
async def room_need_players_callback(callback: CallbackQuery) -> None:
    """Explain why the inactive start button cannot start the game yet."""
    await callback.answer("Для старта нужны минимум 4 игрока.", show_alert=True)


@router.callback_query(F.data == "room:start")
async def room_start_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Start the lobby through the same service entry point as /startgame."""
    message = await _callback_message(callback)
    if message is None:
        return

    try:
        await game_service.start_game(callback.from_user.id)
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer()


@router.callback_query(F.data == "room:leave")
async def room_leave_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Leave a room from its lobby keyboard."""
    message = await _callback_message(callback)
    if message is None:
        return

    try:
        await game_service.leave_room(callback.from_user.id)
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer()
    await message.answer("Вы вышли из комнаты.", reply_markup=main_menu())


@router.callback_query(F.data.startswith("review:"))
async def review_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Apply the host's decision for one disputed guess."""
    message = await _callback_message(callback)
    if message is None:
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3 or parts[1] not in {"accept", "reject"}:
        await callback.answer(_STALE_CALLBACK, show_alert=True)
        return
    guess_id = _callback_uuid(parts[2])
    if guess_id is None:
        await callback.answer(_STALE_CALLBACK, show_alert=True)
        return

    try:
        result = await game_service.review_guess(
            callback.from_user.id,
            guess_id,
            accepted=parts[1] == "accept",
        )
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer("Решение принято")
    await message.answer(result)


@router.callback_query(F.data.startswith("host:"))
async def host_callback(callback: CallbackQuery, game_service: GameService) -> None:
    """Retry image generation or skip a failed host round."""
    message = await _callback_message(callback)
    if message is None:
        return

    parts = (callback.data or "").split(":")
    if len(parts) != 3 or parts[1] not in {"retry", "skip"}:
        await callback.answer(_STALE_CALLBACK, show_alert=True)
        return
    round_id = _callback_uuid(parts[2])
    if round_id is None:
        await callback.answer(_STALE_CALLBACK, show_alert=True)
        return

    try:
        if parts[1] == "retry":
            result = await game_service.retry_generation(callback.from_user.id, round_id)
        else:
            result = await game_service.skip_round(callback.from_user.id, round_id)
    except DomainError as error:
        await _answer_callback_domain_error(callback, error)
        return
    await callback.answer()
    await message.answer(result)
