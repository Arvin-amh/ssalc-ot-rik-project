#!/bin/sh
# Store the bot token in .env and restart. The token is typed hidden, so it stays out of the screen and shell history.
set -eu
umask 077
cd "$(dirname "$0")"
[ -f .env ] || { echo "Create .env first. See .env.example." >&2; exit 1; }
trap 'stty echo 2>/dev/null || true; rm -f .env.new' EXIT
printf 'Bot token from @BotFather (hidden): '
stty -echo 2>/dev/null || true
IFS= read -r token
stty echo 2>/dev/null || true
echo
# Copying from Telegram often brings spaces or words along, so pick the token out of whatever was pasted.
size=${#token}
token=$(printf '%s' "$token" | grep -Eo '[0-9]{6,}:[A-Za-z0-9_-]{30,}' | head -n 1 || true)
[ -n "$token" ] || { echo "No bot token in the $size characters received. It looks like 123456789:AA... Nothing was changed." >&2; exit 1; }
{ grep -v '^TELEGRAM_BOT_TOKEN=' .env || true; printf 'TELEGRAM_BOT_TOKEN=%s\n' "$token"; } > .env.new
mv .env.new .env
docker compose up -d app
sleep 6
docker compose logs --since 10s app | grep -E 'Telegram|SystemExit|token' || echo "Started. See: docker compose logs app"
