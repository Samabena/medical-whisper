"""Configuration 12-factor (CORE-0.2).

Tous les réglages proviennent de l'environnement (`.env` en dev, secrets en prod).
Les secrets (`jwt_secret`, `admin_password`) sont **obligatoires** : leur absence
provoque une erreur explicite au démarrage plutôt qu'un défaut non sûr.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

JWT_SECRET_MIN_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Persistance -------------------------------------------------------
    database_url: str = "postgresql+asyncpg://vtf:vtf@db:5432/voicetoform"
    redis_url: str = "redis://redis:6379/0"

    # --- Agent vocal ------------------------------------------------------
    # Architecture cible v3 = « sandwich » (STT → agent + extracteur → TTS).
    # sandwich    : v3, compose STT (stt_backend) + agent LLM + TTS (tts_backend).
    # stub        : agent vocal scripté, AUCUN GPU requis (dev).
    # llm         : agent conversationnel texte seul (Ollama), dev sans STT/TTS.
    # omni        : EPIC 14, Silero VAD → Qwen3-Omni (transcription + réponse, llama-server)
    #               → TTS. Plus de STT streaming ; LLM_URL obligatoire.
    speech_agent: Literal["stub", "llm", "sandwich", "omni"] = "stub"
    # omni : joindre l'audio de la phrase à la requête de réponse (VOX-14.4).
    omni_attach_audio: bool = True

    # --- STT : reconnaissance vocale streaming (v3) -----------------------
    # stub        : transcripts scriptés déterministes (dev sans GPU/réseau).
    # whisperlive : client WebSocket vers le serveur WhisperLive en ligne de l'équipe
    #               (handshake JSON + audio float32).
    stt_backend: Literal["stub", "whisperlive"] = "stub"
    whisperlive_url: str = "ws://srv-team-ia:9300"  # serveur STT en ligne de l'équipe
    whisper_model: str = "small"  # transmis dans le handshake (small dev CPU ; large-v3 GPU)
    stt_language: Literal["en", "fr", ""] = ""  # vide ⇒ langue du compte/formulaire
    # Taux d'échantillonnage de l'audio entrant (micro). La console et le SDK navigateur
    # rééchantillonnent eux-mêmes vers 16 kHz ; un autre client peut envoyer un autre taux,
    # converti alors vers les 16 kHz attendus par WhisperLive.
    audio_input_rate: int = 16000
    # --- Lexique STT global (hotwords : noms africains/ivoiriens + médical) ------
    # Fusionné aux hotwords dérivés du formulaire (qui restent prioritaires), borné
    # (fenêtre de prompt Whisper ~224 tokens ⇒ ~100 mots). Fichiers dans
    # app/infrastructure/stt/lexicon/ (surchargables par STT_LEXICON_DIR).
    stt_lexicon_enabled: bool = True
    stt_lexicon_dir: str = ""  # vide ⇒ dossier du package lexicon/
    stt_hotwords_max_words: int = 100
    # Prompt de domaine transmis au STT (initial_prompt faster-whisper) — optionnel,
    # ignoré par un serveur WhisperLive qui ne le supporte pas.
    stt_initial_prompt: str = ""
    # Filtre confiance d'un final : DÉSACTIVÉ par défaut (0.0). La confiance mesure la certitude
    # de TRANSCRIPTION, pas « silence vs parole » — ce serveur renvoie des probas basses même
    # sur de la vraie parole (medical, accents), donc filtrer là-dessus supprime de vrais tours.
    # L'anti-hallucination repose sur `no_speech_prob` + liste d'artefacts + VAD client.
    # >0 uniquement si on veut re-rejeter les transcriptions très incertaines (rare).
    stt_final_min_confidence: float = 0.0

    # --- VAD : détection de parole du backend (Silero, EPIC 14) -------------
    # Utilisé par SPEECH_AGENT=omni (plus de STT streaming : le VAD découpe les phrases).
    vad_model_path: str = ""  # vide ⇒ silero_vad.onnx embarqué
    vad_threshold: float = 0.5
    vad_silence_ms: int = 900  # silence de fin de phrase (à régler par mesure)
    vad_min_speech_ms: int = 380  # en dessous : toux, « hmm » → ignoré
    vad_short_silence_ms: int = 250  # pause courte → déclenchement spéculatif
    vad_spelling_silence_ms: int = 1500  # pendant une épellation (pauses entre lettres)

    # --- TTS : synthèse vocale (v3) ---------------------------------------
    # stub       : WAV de silence valide (dev/test, déterministe).
    # piper      : binaire Piper local (bare-metal), voix FR (synthèse par phrase).
    # piper_http : serveur Piper distant dans un conteneur dédié (Docker, recommandé).
    tts_backend: Literal["stub", "piper", "piper_http"] = "stub"
    tts_voice_path: str = ""  # chemin du modèle de voix Piper (.onnx) — voix par défaut
    # Autres serveurs TTS au contrat de piper-server (piper_http) : préfixe de voix → URL.
    # Ex. TTS_ENGINES='{"chatterbox": "http://127.0.0.1:5100"}' et, au catalogue,
    # "tts": "chatterbox:femme40" (chatterbox-server/, voix clonée sur GPU).
    tts_engines: dict[str, str] = {}
    # API-24.1 — Catalogue des voix publiques : identifiant stable → voix du moteur (`tts`,
    # vide = voix par défaut). Surcharge : VOICES='{"awa": {...}}'.
    voices: dict[str, dict] = {
        "awa": {
            "label": "Awa",
            "langue": "fr",
            "genre": "f",
            "description": "Voix féminine, posée et chaleureuse. Accent ivoirien en préparation : "
            "voix de synthèse française standard en attendant.",
            "statut": "provisoire",
            "tts": "",
        },
    }
    default_voice: str = "awa"
    # API-24.2 : au-delà, une session ouverte non close (plantage) ne compte plus dans le
    # quota de sessions simultanées.
    session_active_window_seconds: int = 4 * 3600
    # API-24.3 : plafond journalier des sessions ouvertes avec une clé de test (sbx_).
    sandbox_sessions_per_day: int = 50
    # OPS-25.1 : consentement du patient exigé en mode ambiant (désactivable en démo interne).
    ambient_consent_required: bool = True
    # OPS-25.2 : classe de données de l'instance et région où l'audio et les modèles tournent.
    # Défaut sûr : données FICTIVES (dev, démo, instance Novita en Californie). Une instance
    # en données réelles refuse de démarrer hors des régions autorisées (Côte d'Ivoire, ou
    # serveur de la plateforme en on-premise déclaré dans sa région).
    real_patient_data: bool = False
    # Diagnostic de DÉVELOPPEMENT (données fictives) : écrit dans les journaux ce que le STT
    # a entendu et ce que l'agent dit, tour par tour. Refusé avec REAL_PATIENT_DATA=true.
    log_transcripts: bool = False
    processing_region: str = "dev"  # ex. US-CA (Novita), CI (Abidjan)
    real_data_regions: list[str] = ["CI"]
    piper_binary: str = "piper"  # exécutable Piper (PATH ou chemin absolu) — backend `piper`
    piper_url: str = "http://piper:5000"  # serveur Piper HTTP — backend `piper_http`

    # --- Extraction LLM (texte) -------------------------------------------
    # null    : aucune extraction (plomberie pure).
    # keyword : extraction déterministe « champ: valeur » (dev/test, sans LLM).
    # ollama  : extraction NL réelle via Ollama (auto-hébergeable, données de santé).
    # openai_compat : extraction via llama-server (Qwen3-Omni, JSON imposé), EPIC 12.
    extractor_backend: Literal["null", "keyword", "ollama", "openai_compat"] = "null"
    # Correction finale avant le récap (EPIC 15) : none (récap direct) ou openai_compat.
    corrector_backend: Literal["none", "openai_compat"] = "none"
    ollama_host: str = "https://ollama.com"  # Ollama Cloud (clé API requise)
    ollama_model: str = "gpt-oss:120b-cloud"
    ollama_api_key: str = ""
    # Modèles distincts agent (rapide) / extracteur (précis) — vide ⇒ `ollama_model`.
    llm_agent_model: str = ""
    llm_extractor_model: str = ""
    # Agent conversationnel du sandwich : scripted (dev, sans LLM), ollama (streaming) ou
    # openai_compat (llama-server Qwen3-Omni sur notre GPU, EPIC 12).
    agent_backend: Literal["scripted", "ollama", "openai_compat"] = "scripted"

    # --- LLM auto-hébergé, API compatible OpenAI (EPIC 12) ----------------
    # llama-server (llama.cpp CUDA) sur le GPU Novita, atteint par tunnel SSH / WireGuard :
    # JAMAIS exposé sur Internet. Utilisé par agent_backend / extractor_backend = openai_compat.
    llm_url: str = "http://127.0.0.1:8080/v1"
    llm_api_key: str = ""
    llm_model: str = "qwen3-omni"  # alias --alias de llama-server ; agent/extracteur surchargeables
    llm_timeout_seconds: float = 30.0  # délai max d'une réponse (au-delà : LLM indisponible)
    llm_connect_timeout_seconds: float = 5.0

    # --- Sécurité (OBLIGATOIRES, pas de défaut) ---------------------------
    jwt_secret: str
    admin_email: str = "admin@local"
    admin_password: str = ""  # mot de passe admin en clair (dev)
    admin_password_hash: str = ""  # OU hash argon2 (prod) — prioritaire s'il est fourni
    admin_access_ttl_minutes: int = 30
    admin_refresh_ttl_days: int = 7
    # OPS-25.4 : approbations du comité médical pour valider une version d'un référentiel.
    committee_required_approvals: int = 3
    admin_login_attempts_per_15_minutes: int = 10  # SEC-25.3 : force brute sur l'Admin
    rate_limit_per_minute: int = 120
    # Clé Fernet de chiffrement des secrets de webhook (EPIC 16), obligatoire pour les activer.
    # Générer : python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    webhook_enc_key: str = ""
    # File des livraisons : memory (dev, perdue au redémarrage) ou redis (prod, REDIS_URL).
    webhook_queue_backend: Literal["memory", "redis"] = "memory"
    # Webhooks vers des adresses non publiques (10/8, 192.168/16, Tailscale…) : on-premise
    # seulement. En SaaS, ils exposeraient le réseau interne (Redis, Postgres) aux clients.
    webhook_allow_private_networks: bool = False
    webhook_worker_interval_seconds: float = 5.0

    # --- Latence du pipeline live (LIVE-7.4) ------------------------------
    # Leviers de réduction de latence, tous désactivables (défauts sûrs). Cf.
    # ARCHITECTURE.md §5 « Stratégies de réduction de latence ».
    # Déclenchement spéculatif : l'agent démarre sur la fin de parole détectée
    # (VAD) + le meilleur partiel stable, sans attendre le final validé (~2–3 s).
    speculative_trigger: bool = False
    # Barge-in : la reprise de parole annule l'agent + la file TTS en cours.
    barge_in: bool = True
    # VAD serveur du barge-in : une trame micro est « voisée » si son énergie (RMS PCM16)
    # dépasse ce seuil ; il faut cette DURÉE de voix continue pour confirmer une vraie
    # reprise de parole. Le micro streame en continu (silence compris) : sans ce filtre, la
    # moindre trame couperait l'agent dès son premier mot. En durée et non en trames : la
    # console envoie ~85 ms par trame, un intégrateur peut en envoyer 20. Toux mesurée : 260 ms,
    # « non » : 320 ms.
    barge_in_rms_threshold: float = 900.0
    barge_in_min_voiced_ms: int = 280
    # Backchannel : court accusé joué immédiatement pour masquer la latence.
    backchannel: bool = False
    backchannel_text: str = "D'accord…"
    # VOX-22.3 — Amorces : si la réponse n'a pas de son après N ms, l'agent dit une courte
    # amorce pré-synthétisée (en rotation) au lieu d'un blanc. 0 = désactivé.
    filler_delay_ms: int = 0
    # VOX-22.2 — Fin de tour sémantique : un final inachevé (« le patient a… euh ») attend
    # jusqu'à N ms la suite de la phrase avant que l'agent réponde. 0 = désactivé.
    turn_hold_ms: int = 1500
    # Garde anti-écho : phrase finale faite des mots de l'agent, captée pendant qu'il parle (ou dans ce délai, en s) → ignorée. 0 = désactivé.
    echo_guard_tail_s: float = 1.5
    fillers: list[str] = ["Je note.", "Très bien.", "D'accord, je vois.", "Hum, oui."]
    # Borne de tokens de génération de l'agent. ⚠️ Les modèles à RAISONNEMENT (gpt-oss…)
    # consomment ce budget en raisonnement caché AVANT d'émettre la réponse parlée : trop bas
    # (ex. 120) → tout part dans le raisonnement → `content` vide → agent muet/garbled. On
    # prévoit donc large ; le modèle s'arrête de lui-même après sa phrase (pas de surcoût de
    # latence). La concision est obtenue par le prompt système (1–2 phrases), pas par ce plafond.
    agent_max_tokens: int = 1024

    # --- Divers ------------------------------------------------------------
    default_language: Literal["en", "fr"] = "fr"
    cors_origins: list[str] = []
    session_token_ttl_seconds: int = 60
    # Rétention courte du formulaire final (donnée de santé) avant purge.
    result_retention_seconds: int = 600
    # Garde-fou anti-boucle de la collecte : nombre max de tours de parole avant une
    # clôture « incomplet », annoncée à voix haute.
    max_user_turns: int = 20
    # Plafond relevé pour les longs formulaires : au moins N tours par champ (0 = fixe).
    turns_per_field: int = 3
    # Récapitulatif : le plafond ci-dessus ne s'y applique pas (le médecin doit toujours
    # pouvoir valider). Seuls N tours CONSÉCUTIFS sans correction ni validation closent
    # la session (« non_valide »), toujours annoncé à voix haute.
    max_recap_turns: int = 6
    # Questions de l'agent posées aux pauses (champ incertain, épellation…), une à la fois,
    # « plus tard » = reportée en fin de dictée (LIVE-17.1). 0 = désactivé.
    agent_max_questions: int = 3
    # Épellations par session (nom, médicament, diagnostic incertain ; « je vais épeler »),
    # deux essais chacune puis champ laissé incertain (LIVE-17.3). 0 = désactivé.
    agent_max_spellings: int = 2
    # Recherche phonétique (LEX-18.2) : score minimal pour proposer « Vous voulez dire… ? »
    # (sinon épellation). 0 = désactivée.
    phonetic_threshold: float = 0.78
    # Réécoute du passage douteux (INNO-19.1) : audio des tours gardé EN MÉMOIRE seulement,
    # purgé au final. Plafonds en secondes d'audio du micro. 0 = désactivée.
    replay_buffer_seconds: int = 120
    replay_turn_seconds: int = 30
    # Taux du PCM16 mono envoyé par le navigateur (la console rééchantillonne en 16 kHz pour le STT).
    client_audio_sample_rate: int = 16_000
    # Garde-fous du flux audio (audit 2026-12-18) : trame max, débit max en multiple du temps
    # réel, durée max d'une session. 0 = désactivé. Au-delà, la session est fermée.
    ws_max_frame_bytes: int = 256_000
    ws_audio_rate_factor: float = 2.0
    live_session_max_seconds: int = 3600
    # Alertes de cohérence au récapitulatif (INNO-19.3) : constantes / dates impossibles,
    # allergie ↔ classe prescrite, doublon. LLM réservé au texte libre (optionnel).
    coherence_alerts: bool = True
    coherence_llm_backend: Literal["none", "openai_compat"] = "none"

    @model_validator(mode="after")
    def _donnees_reelles_en_region_autorisee(self) -> "Settings":
        """OPS-25.2 : jamais de vraies données de santé hors des régions autorisées."""
        if self.real_patient_data:
            region = self.processing_region.strip().upper()
            autorisees = {r.strip().upper() for r in self.real_data_regions}
            if region not in autorisees:
                raise ValueError(
                    f"REAL_PATIENT_DATA=true interdit en région {self.processing_region!r} "
                    f"(autorisées : {', '.join(sorted(autorisees))}). Les instances hors région "
                    "(Novita, Californie) servent au développement et aux démos en données fictives."
                )
            if self.speech_agent == "stub":
                raise ValueError("REAL_PATIENT_DATA=true avec SPEECH_AGENT=stub : configuration de démo.")
            if self.log_transcripts:
                raise ValueError(
                    "LOG_TRANSCRIPTS=true interdit avec REAL_PATIENT_DATA=true : la parole du "
                    "médecin n'est jamais écrite dans les journaux."
                )
        return self

    @field_validator("jwt_secret")
    @classmethod
    def _jwt_secret_assez_long(cls, v: str) -> str:
        if len(v) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(f"JWT_SECRET doit faire au moins {JWT_SECRET_MIN_LENGTH} caractères.")
        return v


@lru_cache
def get_settings() -> Settings:
    """Singleton caché des réglages (instancié une seule fois)."""
    return Settings()
