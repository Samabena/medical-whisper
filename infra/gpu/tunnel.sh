#!/usr/bin/env bash
# Tunnel SSH serveur CPU → GPU Novita (INF-12.2, dev). Le port de llama-server n'est jamais
# public : on le fait venir en local par SSH.
#   GPU_HOST    user@ip-novita (OBLIGATOIRE)
#   LOCAL_PORT  port local       (défaut 8080)
#   REMOTE_PORT port llama-server (défaut 8080)
#   BIND        adresse locale   (défaut 127.0.0.1 ; 0.0.0.0 seulement pour Docker sur un hôte non exposé)
#   SSH_KEY     clé privée       (optionnel)
set -euo pipefail

: "${GPU_HOST:?GPU_HOST manquant (ex. root@1.2.3.4)}"
LOCAL_PORT="${LOCAL_PORT:-8080}"
REMOTE_PORT="${REMOTE_PORT:-8080}"
BIND="${BIND:-127.0.0.1}"
OPTS=(-N -o ServerAliveInterval=30 -o ServerAliveCountMax=3 -o ExitOnForwardFailure=yes)
[[ -n "${SSH_KEY:-}" ]] && OPTS+=(-i "$SSH_KEY")

echo "Tunnel $BIND:$LOCAL_PORT → $GPU_HOST:127.0.0.1:$REMOTE_PORT (Ctrl+C pour arrêter)"
# autossh relance le tunnel s'il tombe ; repli sur ssh simple.
if command -v autossh >/dev/null; then
  exec autossh -M 0 "${OPTS[@]}" -L "$BIND:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT" "$GPU_HOST"
fi
exec ssh "${OPTS[@]}" -L "$BIND:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT" "$GPU_HOST"
