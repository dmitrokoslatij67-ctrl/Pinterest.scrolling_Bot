# Pinterest Scrolling Bot

A Telegram bot that searches Pinterest for pictures and lets you browse them with ⬅️ / ➡️ buttons.

## Features
- **Search** — send any text, or use `/search` and type a topic.
- **/random** — random pictures: pick one or more topics (or add your own) and tap «▶️ Watch».
- Browse pictures with ⬅️ Back / Next ➡️ buttons inside a single message.
- Command menu to the left of the input field.
- **/donate** — users can support the bot with Telegram Stars ⭐ (10 / 50 / 100 / 500, or `/donate 250`). `/paysupport` answers payment questions.
- Ready for many users: updates are handled in parallel, Pinterest results are cached for 10 minutes,
  each user may run at most 5 searches per minute, and galleries are stored in SQLite (`bot.db`),
  so the ⬅️ / ➡️ buttons keep working after a restart.
- Spam protection: too-fast messages and button taps are ignored, at most 4 Pinterest searches run at
  once for the whole bot, /random allows up to 6 topics (5 custom), queries are cut to 100 characters,
  and Telegram's "Too Many Requests" limits are handled automatically (wait and retry).

## Running
1. Install Python 3.10+.
2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```
3. Get a token from [@BotFather](https://t.me/BotFather) and create a `.env` file (see `.env.example`):
   ```
   BOT_TOKEN=your_token
   ```
4. Start the bot:
   ```
   python bot.py
   ```

> ⚠️ The `.env` file with your token is excluded from the repository (`.gitignore`). Never publish your token.

## Running 24/7 on FadeHost (free, no credit card)
1. Sign up at https://laplace.fadehost.com/register with your email.
2. Apps → Host something → Telegram bot → GitHub repo → this repository.
3. Start file: `bot.py`.
4. Environment variables: add `TELEGRAM_BOT_TOKEN` (or `BOT_TOKEN`) with your token.
5. Optional: add `DATA_DIR=/data` so the database is kept on FadeHost's persistent disk across redeploys.
6. Start the app. Every push to `main` redeploys the bot.

## Settings (environment variables)
| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` / `TELEGRAM_BOT_TOKEN` | — | Token from @BotFather (required) |
| `DATA_DIR` | bot folder | Where `bot.db` is stored |
| `SEARCH_LIMIT` | `5` | Max searches per user per minute |
| `PINTEREST_CONCURRENCY` | `4` | Max Pinterest searches running at the same time |
| `SUPPORT_CONTACT` | — | Who to contact about payments, shown by /paysupport (e.g. `@your_username`) |
