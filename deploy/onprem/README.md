# Djeli on-premise : installation chez la plateforme (OPS-25.2)

Toute la chaîne tourne sur un serveur de la plateforme : l'agent vocal (Qwen3-Omni sur son GPU),
la voix (Piper), l'API, la base et la console. **Aucune donnée de santé ne sort de son réseau.**
Seuls les webhooks partent, vers l'adresse que la plateforme configure elle-même.

## Les trois façons d'héberger Djeli

| Instance | Données | Réglage |
|---|---|---|
| Développement et démos (Novita, Californie) | **fictives uniquement** | `REAL_PATIENT_DATA=false` (défaut) |
| Production Djeli (GPU en Côte d'Ivoire ou dans la région) | réelles | `REAL_PATIENT_DATA=true`, `PROCESSING_REGION=CI` |
| On-premise (ce dossier) | réelles, chez la plateforme | `REAL_PATIENT_DATA=true`, `PROCESSING_REGION` = pays du serveur |

Le backend **refuse de démarrer** en données réelles si `PROCESSING_REGION` n'est pas dans
`REAL_DATA_REGIONS` (défaut : `["CI"]`), ou avec l'agent de démonstration (`SPEECH_AGENT=stub`).
Une instance en données fictives l'annonce partout : `GET /v1/hosting`, champ `donnees` de
chaque session, bandeau de la console, de la page mobile et du widget.

## Prérequis

- Linux x86-64, Docker Engine avec **Compose 2.24 ou plus récent**.
- Un GPU NVIDIA de **48 Go** de mémoire (référence : RTX 6000 Ada), pilote récent et
  [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/).
- 16 vCPU, 64 Go de RAM, 100 Go de disque (modèles : ~20 Go).
- Un nom de domaine interne et le port 443 ouvert vers les postes des médecins.

## Installation

1. **Modèles.** Dans `DJELI_MODELS_DIR` (défaut `/srv/djeli/models`), déposer
   `Qwen3-Omni-30B-A3B-Instruct-Q4_K_M.gguf` et `mmproj-Qwen3-Omni-30B-A3B-Instruct-Q8_0.gguf`
   (fichiers fournis par l'équipe Djeli, mêmes versions qu'en production).
2. **Voix.** Déposer les voix `.onnx` dans `voices/` (fournies par l'équipe Djeli).
3. **Configuration.** Depuis la racine du dépôt :
   ```bash
   cp deploy/onprem/.env.example .env
   ```
   Remplacer toutes les valeurs `change-me` (`openssl rand -hex 32`) et régler `DOMAIN`,
   `PROCESSING_REGION` et `WEBHOOK_ENC_KEY`.
4. **Démarrage.**
   ```bash
   docker compose -f docker-compose.yml -f deploy/onprem/docker-compose.onprem.yml \
     --profile prod --profile onprem up -d --build
   ```
   Le premier chargement du modèle sur le GPU prend quelques minutes.
5. **Vérification.**
   - `https://DOMAIN/health` → `{"status": "ok"}`.
   - Avec une clé API : `GET https://DOMAIN/v1/hosting` → `"donnees": "reelles"` et la bonne région.
   - Une session de test depuis la console `/demo`, puis `docker compose logs backend` : aucun
     appel vers une adresse extérieure.

## Ce qui reste fermé

- `llm` (llama-server), la base, Redis et Piper ne sont joignables que sur le réseau Docker
  interne ; le backend et la console aussi : seul le reverse-proxy (80/443) est publié.
- llama-server exige `LLM_API_KEY` même en interne.
- Pas d'audio ni de transcription en base ; le dossier final n'est gardé que
  `RESULT_RETENTION_SECONDS` (10 minutes par défaut), le temps que la plateforme le récupère.

## Mises à jour

L'équipe Djeli publie une version (code, modèles, voix, lexique). La plateforme met à jour le
dépôt, remplace les fichiers fournis puis relance la commande de démarrage : les migrations de
base s'appliquent automatiquement (service `migrate`).

## Partage des responsabilités

| Djeli | Plateforme |
|---|---|
| Logiciel, modèles, voix, lexique validé par le comité médical | Serveur, GPU, réseau, sauvegardes de la base |
| Correctifs de sécurité | Application des mises à jour, accès au serveur |
| Texte d'information du patient | Recueil du consentement, déclaration ARTCI de son traitement |
