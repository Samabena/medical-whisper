# GPU Novita : `llama-server` avec Qwen3-Omni (INF-12.1 / INF-12.2)

Machine dédiée au LLM. Elle ne porte **que** `llama-server` (llama.cpp compilé pour CUDA) avec
Qwen3-Omni-30B-A3B-Instruct. Tout le reste (backend, Piper, Postgres, Redis, Caddy) reste sur le
serveur CPU.

| Élément | Valeur |
|---------|--------|
| Carte | NVIDIA L40S 48 Go, région **Europe** (l'aller-retour se répète à chaque tour) |
| Modèle | GGUF Q4_K_M (≈ 18,6 Go), **les mêmes fichiers que l'agent Qwen3 sur Mac** |
| Encodeur audio | mmproj Q8_0 (≈ 1,3 Go) |
| Moteur | `llama-server` CUDA, API OpenAI (`/v1/chat/completions`, `/v1/models`) |
| Parallélisme | `--parallel 3` (transcrire, répondre et extraire dans le même tour) |
| Contexte | `-c 36864` = 3 emplacements × 12 288 tokens (le contexte est **partagé** entre les emplacements) |
| Écoute | `127.0.0.1` seulement, plus une clé `--api-key` |

## 1. Provisionnement (une fois)

```bash
# Image CUDA 12.x (Ubuntu 22.04). Dépendances de build :
sudo apt-get update && sudo apt-get install -y build-essential cmake git curl
git clone https://github.com/ggml-org/llama.cpp && cd llama.cpp
cmake -B build -DGGML_CUDA=ON -DLLAMA_CURL=ON
cmake --build build --config Release -j"$(nproc)" --target llama-server
sudo install build/bin/llama-server /usr/local/bin/

# Modèles : copier les MÊMES fichiers que l'agent Qwen3 (GGUF + mmproj) dans /models.
sudo mkdir -p /models && sudo chown "$USER" /models
# scp mac:~/models/Qwen3-Omni-30B-A3B-Instruct-Q4_K_M.gguf /models/
# scp mac:~/models/mmproj-Qwen3-Omni-30B-A3B-Instruct-Q8_0.gguf /models/
```

## 2. Démarrage

```bash
export LLM_API_KEY="$(openssl rand -hex 32)"   # à reporter dans le .env du backend
./start-llama-server.sh                         # variables : voir l'en-tête du script
```

## 3. Vérification manuelle (critère d'acceptation de INF-12.1)

```bash
./smoke_test.sh ./echantillon.wav   # texte, audio → texte, JSON imposé
```

Les trois appels doivent répondre. Le deuxième doit transcrire ou commenter le fichier audio.

## 4. Lien avec le serveur CPU (INF-12.2)

`llama-server` n'est **jamais** ouvert sur Internet : pas de port public dans le pare-feu Novita.

- **Dev : tunnel SSH**, lancé sur le serveur CPU (ou le poste de dev) :
  ```bash
  GPU_HOST=user@ip-novita ./tunnel.sh       # expose le GPU sur 127.0.0.1:8080 en local
  ```
  Dans le `.env` du backend : `LLM_URL=http://127.0.0.1:8080/v1`.
  Si le backend tourne dans Docker : `LLM_URL=http://host.docker.internal:8080/v1`, et lancer le
  tunnel avec `BIND=0.0.0.0` sur un hôte non exposé.
- **Prod : WireGuard** entre le serveur CPU et le GPU. `llama-server` écoute alors sur l'adresse
  WireGuard (`HOST=10.8.0.2`), jamais sur l'interface publique.

Vérifier depuis le backend :

```bash
cd backend && python -m app.infrastructure.llm.check     # liste /v1/models via LLM_URL
```

Un scan externe (`nmap -p 8080 ip-publique`) doit montrer le port **fermé ou filtré**.

## 5. Coûts et arrêt

≈ 0,55 $/h à la demande, soit ≈ 400 $/mois en continu. En dev, **arrêter l'instance après chaque
session de test**. Attention : une instance arrêtée peut encore facturer son disque.

## 6. Panne

Si le GPU ne répond pas, le backend prévient le médecin par un message parlé (Piper, sur le CPU),
marque la session `incomplet` et incrémente la métrique `llm_unavailable_total` (LIVE-12.5).
