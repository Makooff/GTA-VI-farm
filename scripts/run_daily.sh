#!/usr/bin/env bash
# Execution quotidienne autonome. Appele par cron ou par un timer systemd.
#
#   crontab -e
#   0 9 * * *  /chemin/vers/GTA-VI-farm/scripts/run_daily.sh >> /tmp/gta6farm.log 2>&1
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

# Ollama doit tourner ; cron n'herite pas de la session graphique.
if ! curl -sf --max-time 5 "http://localhost:11434/api/tags" >/dev/null; then
  echo "[$(date -Is)] Ollama injoignable, demarrage..."
  (ollama serve >/tmp/ollama-gta6farm.log 2>&1 &)
  for _ in $(seq 1 30); do
    curl -sf --max-time 2 "http://localhost:11434/api/tags" >/dev/null && break
    sleep 2
  done
fi

# shellcheck disable=SC1091
[ -d .venv ] && source .venv/bin/activate
# shellcheck disable=SC1091
[ -f .env ] && { set -a; source .env; set +a; }

echo "[$(date -Is)] Debut du run quotidien"

# `prepare` est idempotent : il ne refait rien si la video est deja analysee.
# Depose simplement une nouvelle video et mets a jour source.video pour repartir.
python -m gta6farm prepare
python -m gta6farm daily

echo "[$(date -Is)] Run termine"
