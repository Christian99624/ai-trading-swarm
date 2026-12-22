#!/usr/bin/env bash
# Enter the Hyperliquid wallet address and API-wallet key on the server without showing the key anywhere.
# Run on the Mac: bash hl-keys.sh   (needs the SSH key that reaches the VPS)
# Writes .env.hyperliquid (readable by root only, used by this service alone), leaves real orders OFF
# and restarts only the hyperliquid service.
set -euo pipefail
HOST="${SWARM_HOST:-root@184.174.37.36}"
DIR="${SWARM_DIR:-/opt/ai-trading-swarm}"

echo "Нужен ключ API-кошелька со страницы app.hyperliquid.xyz/API."
echo "Ключ основного кошелька и сид-фразу сюда вводить нельзя."
read -r -p "Адрес основного кошелька (0x...): " ADDRESS
read -r -s -p "Приватный ключ API-кошелька (не показывается): " KEY; echo
[[ "$ADDRESS" =~ ^0x[0-9a-fA-F]{40}$ ]] || { echo "Адрес должен быть 0x и 40 символов"; exit 1; }
[[ "$KEY" =~ ^(0x)?[0-9a-fA-F]{64}$ ]] || { echo "Ключ должен быть 64 символа (0-9, a-f)"; exit 1; }

printf 'HL_ENABLED=true\nHL_LIVE_ORDERS=false\nHL_ADDRESS=%s\nHL_AGENT_KEY=%s\n' "$ADDRESS" "$KEY" |
  ssh "$HOST" "cd '$DIR' && umask 077 && cat > .env.hyperliquid.new && mv .env.hyperliquid.new .env.hyperliquid &&
    docker compose -p ai-trading-swarm up -d --no-deps hyperliquid >/dev/null &&
    echo 'Готово: Hyperliquid подключён, реальные ордера выключены'"
unset KEY
