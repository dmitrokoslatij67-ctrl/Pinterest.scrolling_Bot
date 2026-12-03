# Pinterest Scrolling Bot

A Telegram bot that searches Pinterest for pictures and lets you browse them with ⬅️ / ➡️ buttons.

## Features
- **Search** — send any text, or use `/search` and type a topic.
- **/random** — random pictures: pick one or more topics (or add your own) and tap «▶️ Watch».
- Browse pictures with ⬅️ Back / Next ➡️ buttons inside a single message.
- Command menu to the left of the input field.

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

## Running 24/7 on Cloudflare Workers (free, no credit card)
See [cloudflare/README.md](cloudflare/README.md).

## Running 24/7 on FadeHost (free, no credit card)
1. Sign up at https://laplace.fadehost.com/register with your email.
2. Apps → Host something → Telegram bot → GitHub repo → this repository.
3. Start file: `bot.py`.
4. Environment variables: add `TELEGRAM_BOT_TOKEN` (or `BOT_TOKEN`) with your token.
5. Start the app. Every push to `main` redeploys the bot.

## Running 24/7 on a server (Ubuntu, e.g. Oracle Cloud Always Free)
```
git clone https://github.com/dmitrokoslatij67-ctrl/Pinterest.scrolling_Bot.git
bash Pinterest.scrolling_Bot/deploy/setup.sh
```
The script installs everything, asks for the token (hidden input) and starts the bot as a `systemd` service that restarts after crashes and reboots. Run it again to update to the latest code. Logs: `journalctl -u pinterest-bot -f`.
