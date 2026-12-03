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
