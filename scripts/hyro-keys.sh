#!/usr/bin/env bash
# Enter the HyroTrader Bybit demo sub-account API key on the server without showing it anywhere.
# Run on the Mac: bash hyro-keys.sh   (needs the SSH key that reaches the VPS)
# Writes HYRO_API_KEY / HYRO_API_SECRET / HYRO_PROGRAM / HYRO_INITIAL_BALANCE into the server .env,
# keeps HYRO_DRY_RUN=true (test mode, no orders) and restarts only the prop-hyro service.
set -euo pipefail
HOST="${SWARM_HOST:-root@184.174.37.36}"
DIR="${SWARM_DIR:-/opt/ai-trading-swarm}"

read -r -p "Программа HyroTrader (two_step / one_step / core / instant) [two_step]: " PROGRAM
PROGRAM="${PROGRAM:-two_step}"
read -r -p "Размер челленджа, USDT (например 10000): " INITIAL
read -r -s -p "API Key субсчёта HyroTrader: " KEY; echo
read -r -s -p "API Secret: " SECRET; echo
[[ -n "$KEY" && -n "$SECRET" && "$INITIAL" =~ ^[0-9]+$ ]] || { echo "Пустой ключ или неверный размер"; exit 1; }

printf '%s\n%s\n%s\n%s\n' "$PROGRAM" "$INITIAL" "$KEY" "$SECRET" | ssh "$HOST" "cd '$DIR' && python3 -c '
import sys, re
program, initial, key, secret = [l.strip() for l in sys.stdin.read().splitlines()[:4]]
want = {\"HYRO_ENABLED\": \"true\", \"HYRO_PROGRAM\": program, \"HYRO_INITIAL_BALANCE\": initial,
        \"HYRO_API_KEY\": key, \"HYRO_API_SECRET\": secret}
lines = open(\".env\").read().splitlines()
out, seen = [], set()
for l in lines:
    k = l.split(\"=\", 1)[0]
    if k in want:
        out.append(f\"{k}={want[k]}\"); seen.add(k)
    else:
        out.append(l)
out += [f\"{k}={v}\" for k, v in want.items() if k not in seen]
if not any(l.startswith(\"HYRO_DRY_RUN=\") for l in out):
    out.append(\"HYRO_DRY_RUN=true\")
open(\".env\", \"w\").write(\"\\n\".join(out) + \"\\n\")
' && docker compose -p ai-trading-swarm up -d --no-deps prop-hyro >/dev/null && echo 'Готово: prop-hyro перезапущен'"
unset KEY SECRET
