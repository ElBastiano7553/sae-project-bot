#!/usr/bin/env bash
# Moteur vocal de Samae (voice-engine/) sur le serveur : installation, démarrage, arrêt, état.
# Guide : docs/reunion-enregistrement.md. Aucun sudo : tout reste dans le compte de Samae.
#
#   bash deploy/voice-engine.sh installer   # dépendances Node et Python, modèle de transcription (réseau annoncé)
#   bash deploy/voice-engine.sh demarrer    # lance le moteur dans une session screen « samae-voice »
#   bash deploy/voice-engine.sh arreter
#   bash deploy/voice-engine.sh etat
#
# Le moteur lit voice-engine/voice-engine.env (clés ENGINE_* seulement, jamais de token Discord) et se connecte
# au pont de Samae en local (ws://127.0.0.1:8095/voice-bridge). Son journal : logs/voice-engine.log.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENGINE="$ROOT/voice-engine"
SESSION="samae-voice"
# Node installé sans sudo dans ~/.local/node (voir le guide), sinon celui du système.
export PATH="$HOME/.local/node/bin:$PATH"

need_node() {
  if ! command -v node >/dev/null; then
    echo "Node.js introuvable : installez-le d'abord (docs/reunion-enregistrement.md)." >&2
    exit 1
  fi
  local major
  major="$(node -p 'process.versions.node.split(".")[0]')"
  if [ "$major" -lt 22 ]; then
    echo "Node.js $major trop ancien : 22 ou plus est nécessaire." >&2
    exit 1
  fi
}

model_name() {
  local model=""
  if [ -f "$ENGINE/voice-engine.env" ]; then
    model="$(grep -E '^ENGINE_STT_MODEL=' "$ENGINE/voice-engine.env" | tail -n 1 | cut -d= -f2- | tr -d '"'"'"' ')"
  fi
  echo "${model:-small}"
}

running() {
  pgrep -f "voice-engine.*src/engine.ts" >/dev/null 2>&1
}

case "${1:-}" in
  installer)
    need_node
    cd "$ENGINE"
    echo "→ Dépendances Node (npm ci, sans les outils de développement)"
    npm ci --omit=dev --no-audit --no-fund
    echo "→ Environnement Python de la transcription (processeur)"
    python3 -m venv stt/.venv
    stt/.venv/bin/pip install --quiet --disable-pip-version-check -r stt/requirements-cpu.txt
    echo "→ Modèle de transcription « $(model_name) » (téléchargé une fois depuis Hugging Face)"
    stt/.venv/bin/python stt/download_model.py "$(model_name)"
    if [ ! -f voice-engine.env ]; then
      echo "Pensez à créer voice-engine/voice-engine.env (copie de voice-engine.env.example)."
    fi
    echo "✅ Moteur vocal installé."
    ;;
  demarrer)
    need_node
    if running; then echo "Le moteur vocal tourne déjà."; exit 0; fi
    if [ ! -f "$ENGINE/voice-engine.env" ]; then
      echo "voice-engine/voice-engine.env manquant (copie de voice-engine.env.example)." >&2
      exit 1
    fi
    mkdir -p "$ROOT/logs"
    screen -dmS "$SESSION" bash -c "cd '$ENGINE' && exec npm start >> '$ROOT/logs/voice-engine.log' 2>&1"
    echo "✅ Moteur vocal lancé (screen « $SESSION », journal logs/voice-engine.log)."
    ;;
  arreter)
    if ! running; then echo "Le moteur vocal ne tourne pas."; exit 0; fi
    pkill -TERM -f "voice-engine.*src/engine.ts" || true
    for _ in $(seq 1 20); do running || break; sleep 0.5; done
    if running; then echo "Le moteur vocal ne s'est pas arrêté." >&2; exit 1; fi
    echo "✅ Moteur vocal arrêté."
    ;;
  etat)
    if running; then echo "Le moteur vocal tourne."; else echo "Le moteur vocal est arrêté."; fi
    tail -n 5 "$ROOT/logs/voice-engine.log" 2>/dev/null || true
    ;;
  *)
    echo "Usage : bash deploy/voice-engine.sh installer|demarrer|arreter|etat" >&2
    exit 2
    ;;
esac
