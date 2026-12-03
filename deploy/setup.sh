#!/usr/bin/env bash
# Installs the bot on an Ubuntu server and runs it 24/7 as a systemd service.
# Usage on the server:
#   git clone https://github.com/dmitrokoslatij67-ctrl/Pinterest.scrolling_Bot.git
#   bash Pinterest.scrolling_Bot/deploy/setup.sh
# Re-run it any time to update the bot to the latest code from GitHub.
set -euo pipefail

REPO_URL="https://github.com/dmitrokoslatij67-ctrl/Pinterest.scrolling_Bot.git"
APP_DIR="$HOME/Pinterest.scrolling_Bot"
SERVICE=pinterest-bot

echo "==> Installing system packages"
sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip git

echo "==> Getting the code"
if [ -d "$APP_DIR/.git" ]; then
    git -C "$APP_DIR" pull --ff-only
else
    git clone "$REPO_URL" "$APP_DIR"
fi
cd "$APP_DIR"

echo "==> Installing Python dependencies"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

if [ ! -f .env ]; then
    echo "==> Bot token"
    read -rsp "Paste your BOT_TOKEN from @BotFather (input is hidden): " TOKEN < /dev/tty
    echo
    (umask 077 && printf 'BOT_TOKEN=%s\n' "$TOKEN" > .env)
fi
chmod 600 .env  # only this user can read the token

echo "==> Creating systemd service"
sudo tee "/etc/systemd/system/$SERVICE.service" > /dev/null <<EOF
[Unit]
Description=Pinterest scrolling Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python bot.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE"
sudo systemctl restart "$SERVICE"
sleep 3
sudo systemctl status "$SERVICE" --no-pager || true

echo
echo "Done! The bot runs 24/7 and restarts automatically after crashes and reboots."
echo "Logs:    journalctl -u $SERVICE -f"
echo "Restart: sudo systemctl restart $SERVICE"
