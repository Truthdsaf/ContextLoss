# AI Guess Game

Telegram-бот для игры, в которой ведущий загадывает ситуацию, а остальные игроки
угадывают её по изображению, сгенерированному AI.

## Требования

- Python 3.13+
- [uv](https://docs.astral.sh/uv/)
- PostgreSQL 17+ для локального запуска либо Docker Compose
- Telegram Bot token и OpenRouter API key

## Настройка локально

```bash
cp .env.example .env
# Заполните TELEGRAM_BOT_TOKEN, OPENROUTER_API_KEY и POSTGRES_PASSWORD.
uv sync --all-groups
uv run alembic upgrade head
uv run python -m ai_guess_game.main
```

Для локального PostgreSQL `DATABASE_URL` из `.env` должен указывать на доступную
базу. URL обязан использовать async-драйвер, например:

```text
postgresql+asyncpg://ai_guess_game:password@localhost:5432/ai_guess_game
```

## Запуск в Docker

```bash
cp .env.example .env
# Заполните TELEGRAM_BOT_TOKEN, OPENROUTER_API_KEY и смените POSTGRES_PASSWORD.
docker compose up --build -d
docker compose logs -f bot
```

Контейнер бота применяет Alembic-миграции перед запуском long polling. Данные
PostgreSQL хранятся в именованном volume `postgres_data`.

## AI-конфигурация

По умолчанию изображение генерируется через OpenRouter моделью
`google/gemini-3.1-flash-image` (Nano Banana 2), а спорные ответы проверяются
`google/gemini-3.1-flash-lite`. Эти значения можно изменить в `.env` через
`OPENROUTER_IMAGE_MODEL` и `OPENROUTER_ANSWER_MODEL`.
