#!/usr/bin/env bash
# Démarre llama-server (CUDA) avec Qwen3-Omni pour Voice-to-Form (INF-12.1).
#
# Variables (toutes surchargeables) :
#   MODEL_PATH   GGUF Qwen3-Omni Q4_K_M  (défaut /models/Qwen3-Omni-30B-A3B-Instruct-Q4_K_M.gguf)
#   MMPROJ_PATH  encodeur audio mmproj   (défaut /models/mmproj-Qwen3-Omni-30B-A3B-Instruct-Q8_0.gguf)
#   HOST         adresse d'écoute        (défaut 127.0.0.1 ; adresse WireGuard en prod, JAMAIS 0.0.0.0)
#   PORT         port                    (défaut 8080)
#   PARALLEL     emplacements parallèles (défaut 3 : transcrire, répondre, extraire)
#   CTX_PER_SLOT tokens par emplacement  (défaut 12288 ; -c = PARALLEL × CTX_PER_SLOT)
#   LLM_API_KEY  clé exigée par le serveur (OBLIGATOIRE)
set -euo pipefail

MODEL_PATH="${MODEL_PATH:-/models/Qwen3-Omni-30B-A3B-Instruct-Q4_K_M.gguf}"
MMPROJ_PATH="${MMPROJ_PATH:-/models/mmproj-Qwen3-Omni-30B-A3B-Instruct-Q8_0.gguf}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8080}"
PARALLEL="${PARALLEL:-3}"
CTX_PER_SLOT="${CTX_PER_SLOT:-12288}"

if [[ -z "${LLM_API_KEY:-}" ]]; then
  echo "LLM_API_KEY manquante : générer avec 'openssl rand -hex 32'." >&2
  exit 1
fi
if [[ "$HOST" == "0.0.0.0" ]]; then
  echo "Refus : llama-server ne doit pas écouter sur toutes les interfaces." >&2
  exit 1
fi
for f in "$MODEL_PATH" "$MMPROJ_PATH"; do
  [[ -f "$f" ]] || { echo "Fichier introuvable : $f" >&2; exit 1; }
done

CTX=$(( PARALLEL * CTX_PER_SLOT ))
echo "llama-server : $HOST:$PORT, $PARALLEL emplacements × $CTX_PER_SLOT tokens (-c $CTX)"

exec llama-server \
  --model "$MODEL_PATH" \
  --mmproj "$MMPROJ_PATH" \
  --host "$HOST" --port "$PORT" \
  --api-key "$LLM_API_KEY" \
  --parallel "$PARALLEL" -c "$CTX" \
  --n-gpu-layers 999 \
  --flash-attn on \
  --jinja \
  --alias qwen3-omni \
  --no-webui
