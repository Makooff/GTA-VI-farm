#!/usr/bin/env bash
# Installe les dependances de GTA-VI-farm (Debian/Ubuntu ou macOS).
set -euo pipefail

cd "$(dirname "$0")/.."
echo "==> Repertoire : $(pwd)"

# --- ffmpeg -----------------------------------------------------------------
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "==> Installation de ffmpeg"
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update && sudo apt-get install -y ffmpeg fonts-dejavu-core
  elif command -v brew >/dev/null 2>&1; then
    brew install ffmpeg
  else
    echo "!! Installe ffmpeg manuellement puis relance." >&2
    exit 1
  fi
else
  echo "==> ffmpeg deja present"
fi

# --- environnement Python ---------------------------------------------------
if [ ! -d .venv ]; then
  echo "==> Creation du virtualenv"
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt

echo "==> Extras recommandes (transcription + telechargement)"
python -m pip install faster-whisper yt-dlp || \
  echo "!! Extras non installes — le pipeline marche quand meme (transcribe.backend: none)"

# --- Ollama -----------------------------------------------------------------
if ! command -v ollama >/dev/null 2>&1; then
  echo "==> Ollama absent. Installe-le : https://ollama.com/download"
else
  echo "==> Telechargement des modeles (plusieurs Go, une seule fois)"
  ollama pull qwen2.5vl:7b        || echo "!! echec du pull vision"
  ollama pull qwen2.5:14b-instruct || echo "!! echec du pull texte"
fi

# --- configuration ----------------------------------------------------------
[ -f config.yaml ] || { cp config.example.yaml config.yaml; echo "==> config.yaml cree"; }
[ -f .env ]        || { cp .env.example .env;               echo "==> .env cree"; }
mkdir -p assets/music assets/fonts

cat <<'EOF'

===========================================================================
Installation terminee.

  1. Renseigne `source.video` dans config.yaml (chemin de ta video 30 min)
  2. Remplis .env (SMTP pour recevoir les shorts par email)
  3. source .venv/bin/activate && set -a && source .env && set +a
  4. python -m gta6farm doctor
  5. python -m gta6farm all
===========================================================================
EOF
