#!/usr/bin/env bash
# Vérification manuelle de llama-server (critère d'acceptation INF-12.1).
# Usage : LLM_URL=http://127.0.0.1:8080/v1 LLM_API_KEY=... ./smoke_test.sh echantillon.wav
# Le WAV doit être en 16 kHz mono 16 bits (ffmpeg -i in.m4a -ar 16000 -ac 1 echantillon.wav).
set -euo pipefail

LLM_URL="${LLM_URL:-http://127.0.0.1:8080/v1}"
: "${LLM_API_KEY:?LLM_API_KEY manquante}"
WAV="${1:?usage: $0 fichier.wav}"
AUTH=(-H "Authorization: Bearer $LLM_API_KEY" -H "Content-Type: application/json")

echo "== 1. /v1/models"
curl -fsS "${AUTH[@]}" "$LLM_URL/models"; echo

echo "== 2. Texte"
curl -fsS "${AUTH[@]}" "$LLM_URL/chat/completions" -d '{
  "model": "qwen3-omni",
  "messages": [{"role": "user", "content": "Réponds en une phrase : quelle est la capitale de la Côte d'\''Ivoire ?"}],
  "max_tokens": 64
}'; echo

echo "== 3. Audio → texte"
B64=$(base64 -w0 "$WAV")
curl -fsS "${AUTH[@]}" "$LLM_URL/chat/completions" -d @- <<JSON; echo
{
  "model": "qwen3-omni",
  "messages": [{"role": "user", "content": [
    {"type": "text", "text": "Transcris exactement ce que dit la personne, en français."},
    {"type": "input_audio", "input_audio": {"data": "$B64", "format": "wav"}}
  ]}],
  "max_tokens": 256, "temperature": 0
}
JSON

echo "== 4. JSON imposé (response_format)"
curl -fsS "${AUTH[@]}" "$LLM_URL/chat/completions" -d '{
  "model": "qwen3-omni",
  "messages": [{"role": "user", "content": "Patient Kouassi Yao, 45 ans."}],
  "response_format": {"type": "json_schema", "json_schema": {"name": "t", "schema": {
    "type": "object",
    "properties": {"nom": {"type": ["string", "null"]}, "age": {"type": ["integer", "null"]}},
    "required": ["nom", "age"]}}},
  "temperature": 0
}'; echo
