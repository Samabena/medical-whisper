# Planning de modification : passage à l'architecture Qwen3

Source : `Voice-to-Form Live passage à l'architecture Qwen3.md` (8 déc. 2026).
Format : EPICs 12 à 19, à la suite de `BACKLOG.md` (mêmes conventions, même DoD : tests verts, `test_dependency_rule.py` vert, bascule par `.env`).

## Principe d'ordonnancement

Le document contient deux chantiers de nature différente :

- **Le changement de moteur** (LLM hébergé, puis Omni à la place de Whisper). C'est risqué, et une mesure conditionne la seconde moitié.
- **Les fonctions produit** (correction finale, webhooks, épellation, vocabulaire, innovations). Elles marchent **avec Whisper comme avec Omni**. Elles n'ont donc pas à attendre le résultat du banc d'essai.

On mène deux pistes en parallèle. Un seul point de décision bloque : la bascule Whisper vers Omni (fin de l'EPIC 13).

```
Piste A (moteur)   : 12 LLM hébergé ──► 13 Banc d'essai ──► [GO/NO-GO] ──► 14 Omni + Silero ──► Bascule prod
Piste B (produit)  : 15 Correction finale ──► 16 Webhooks ──► 17 Questions & épellation ──► 18 Vocabulaire ──► 19 Innovations
```

## Lot 0 : préalables (avant tout ticket)

| # | Tâche | Pourquoi |
|---|-------|----------|
| 0.1 | Committer le travail en cours (récap vocal, `confirmation.py`, `recap.py`, lexique `stt/lexicon/`, page docs, éditeur de formulaires) | 40 fichiers modifiés ou non suivis sur `deploy/prod-piper-live` : on ne démarre pas une migration sur un arbre sale |
| 0.2 | Créer la branche `feat/qwen3-architecture` depuis `master` à jour | Isoler la migration |
| 0.3 | Lancer les décisions non techniques **dès maintenant** : région Novita, contrat d'hébergement, ARTCI / HDS | Délais externes ; elles bloquent la prod, pas le dev |
| 0.4 | Lancer la collecte du corpus (noms ivoiriens, LNME, AIRP, CIM-10, comptes rendus) auprès des partenaires | Délai long, nécessaire aux EPICs 13 et 18 |

---

# EPIC 12 : LLM hébergé sur GPU Novita (sortie d'Ollama Cloud, Whisper gardé)

**Objectif :** le transcript ne quitte plus nos machines. Pas de risque pour la reconnaissance, puisque WhisperLive reste le STT.
**Dépend de :** Lot 0.

### INF-12.1 : Instance GPU et `llama-server`
**Tâches :** L40S 48 Go en Europe ; image CUDA ; llama.cpp compilé en CUDA ; GGUF Qwen3-Omni-30B-A3B Q4_K_M et mmproj Q8_0 ; `llama-server --parallel 3 -c 36864 --host 127.0.0.1 --api-key …`. Script ou runbook dans `infra/gpu/` (provisionnement, démarrage, arrêt).
**Acceptation :** un `curl` local envoie un fichier WAV et reçoit une réponse texte ; un test d'extraction JSON avec `response_format` répond.
**Livrable :** `infra/gpu/README.md` et `infra/gpu/start-llama-server.sh`.

### INF-12.2 : Lien sécurisé serveur CPU ↔ GPU
**Tâches :** tunnel SSH (dev) ou WireGuard (prod) ; ajout de `LLM_URL` et `LLM_API_KEY` à `config.py` et `.env.example` ; aucun port public côté GPU.
**Acceptation :** le backend atteint `/v1/models` par le tunnel ; un scan externe ne voit pas le port.

### VOX-12.3 : Agent `OpenAICompatStreamingReply`
**Tâches :** `infrastructure/speech/reply.py` : nouvelle classe qui implémente `ReplyProvider` en streaming SSE (API OpenAI, `httpx`) ; `agent_backend: Literal["scripted","ollama","openai_compat"]` ; câblage dans `speech/factory.py`. `OllamaStreamingReply` reste en place.
**Acceptation :** dialogue sandwich complet avec `AGENT_BACKEND=openai_compat`.
**Test :** `test_reply_openai_compat.py` (flux SSE simulé, annulation au barge-in, erreur réseau).

### EXTR-12.4 : Extracteur `OpenAICompatFlatExtractor`
**Tâches :** `infrastructure/extraction/openai_flat_extractor.py` : même schéma plat que `OllamaFlatExtractor`, `response_format={"type":"json_schema",…}`, température 0 ; `extractor_backend` reçoit la valeur `openai_compat`.
**Acceptation :** `test_form_extractor` reste vert ; extraction réelle valide sur `consultation_v1`.
**Test :** `test_openai_flat_extractor.py` (JSON valide, JSON invalide ignoré sans crash, fusion préservée).

### LIVE-12.5 : Panne du GPU
**Tâches :** délai d'attente et détection d'erreur dans les adapters ; message de secours parlé ; session marquée `incomplet` ; métrique `llm_unavailable_total`.
**Acceptation :** GPU coupé en pleine session : l'agent prévient, la session se ferme proprement.
**Test :** fake LLM qui lève une exception dans `test_orchestrator`.

**Fin d'EPIC :** `.env` dev = `AGENT_BACKEND=openai_compat`, `EXTRACTOR_BACKEND=openai_compat`, `STT_BACKEND=whisperlive`.

---

# EPIC 13 : Banc d'essai et décision Whisper → Omni

**Objectif :** mesurer avant de remplacer. **Dépend de :** 12.1 (GPU), 0.4 (corpus).

### BENCH-13.1 : Jeu de test et outil de mesure
**Tâches :** 30 à 50 phrases enregistrées par de vraies voix (noms ivoiriens, médicaments, dates, chiffres, nouchi), avec transcription et champs attendus ; rangées à part (`tests/bench/data/`, **hors git** si voix réelles) ; script `scripts/bench/run_bench.py` : WER global, taux de noms et médicaments reconnus, champs corrects, validité JSON, latence du premier son ; 5 passages minimum, sortie CSV.
**Acceptation :** le script tourne de bout en bout sur l'architecture actuelle.

### BENCH-13.2 : Point de référence actuel
**Tâches :** mesurer WhisperLive avec hotwords et l'extracteur actuel. Résultats dans `docs/bench/baseline.md`.

### BENCH-13.3 : Omni comme oreille, hors produit
**Tâches :** même jeu de phrases envoyé à Omni avec la consigne de transcription et le lexique du formulaire ; comparaison ligne à ligne.
**Livrable :** `docs/bench/omni_vs_whisper.md`.

### DEC-13.4 : Go / No-Go
**Tâches :** fixer les seuils avec l'équipe (tableau « Mesures avant de basculer ») ; décider aussi des partiels (transcript phrase par phrase, ou WhisperLive gardé pour l'affichage).
**Si No-Go :** l'EPIC 14 est reporté, et la piste B continue sur Whisper.

---

# EPIC 14 : Silero VAD et adapter `omni` (sans Whisper)

**Dépend de :** Go de l'EPIC 13. Tout est placé derrière `SPEECH_AGENT=omni` ; `sandwich` reste la valeur par défaut.

### VOX-14.1 : Utilitaire audio commun
**Tâches :** extraire le rééchantillonnage 24 kHz → 16 kHz de `stt/whisperlive.py` vers `infrastructure/audio/resample.py` ; `whisperlive.py` l'importe.
**Test :** les tests WhisperLive actuels restent verts ; nouveau test du rééchantillonnage.

### VOX-14.2 : Port `vad` et adapter Silero
**Tâches :** `application/ports/vad.py` (événements `speech_start`, `speech_end`, `short_silence`) ; `infrastructure/vad/silero.py` (onnxruntime, ONNX 2,3 Mo) ; réglages `VAD_SILENCE_MS=900`, `VAD_MIN_SPEECH_MS=380` ; seuil modifiable à chaud (pour l'épellation à 1,5 s).
**Test :** `test_silero_vad.py` sur des fixtures PCM (silence, toux courte, phrase).

### VOX-14.3 : `OmniTranscriber`
**Tâches :** `infrastructure/stt/omni_transcriber.py` : audio de la phrase en WAV base64 vers `llama-server` ; la consigne de transcription inclut le lexique issu de `prompt_builder.py` (le lexique remplace les hotwords).
**Test :** fake HTTP ; vérifier que le lexique du formulaire est bien dans la consigne.

### VOX-14.4 : Réponse avec audio joint
**Tâches :** option de `OpenAICompatStreamingReply` qui joint l'audio de la phrase au message utilisateur.
**Test :** forme de la requête.

### VOX-14.5 : `OmniSpeechAgent`
**Tâches :** `infrastructure/speech/omni.py` : Silero → (transcription + réponse) → Piper. Il émet les mêmes événements que `sandwich.py` (`Transcript`, `SpeechEndpoint`, `Backchannel`, `AgentTurnEnd`). Barge-in : Silero écoute pendant que l'agent parle. Déclenchement spéculatif sur `short_silence`, annulé si la parole reprend. `speech_agent: Literal[…,"omni"]` dans `config.py` et la factory.
**Acceptation :** l'orchestrateur et le domaine restent **inchangés**.
**Test :** `test_omni_agent.py` (fakes VAD, LLM et TTS) ; `test_dependency_rule.py` vert.

### UI-14.6 : Console et SDK sans partiels
**Tâches :** `liveClient.ts` et la console tolèrent l'absence de transcript partiel ; `echoCancellation: true` sur `getUserMedia` ; note de compatibilité dans la doc SDK.

### LIVE-14.7 : Rejouer les scénarios complets
**Tâches :** collecte, récap, correction, validation vocale, barge-in, écho, toux, déconnexion, panne du GPU ; en dev, sur les vrais postes.
**Acceptation :** tous les critères de DEC-13.4 sont atteints.

### DEP-14.8 : Bascule de la prod
**Tâches :** `SPEECH_AGENT=omni` en prod ; WhisperLive reste déployable quelques semaines ; mise à jour du runbook et de `DOCUMENTATION_TECHNIQUE.md`.
**Bloqué par :** le contrat d'hébergement validé (Lot 0.3).

---

# EPIC 15 : Correction finale (collecte → correction → récap → final)

**Dépend de :** Lot 0 seulement (marche avec Whisper). **Premier EPIC de la piste B.**

### LIVE-15.1 : Transcript de session en mémoire
**Tâches :** accumulation du transcript complet dans le contexte de session (`application/live/context.py`), effacé à la fin et jamais persisté ; numéro de tour `source_turn` ajouté à `FieldValue` (`domain/value_objects.py`). Ce numéro sert aussi à la réécoute (EPIC 19).
**Test :** le transcript est purgé en fin de session (OBS-10.1).

### LIVE-15.2 : Phase `correction` dans la machine à états
**Tâches :** `orchestrator.py` : nouvel état entre collecte et récap ; l'agent dit une phrase d'attente ; appel au port `FormCorrectorPort` (nouveau, `application/ports/corrector.py`).
**Test :** transitions dans `test_orchestrator` (fake corrector).

### EXTR-15.3 : Adapter de correction
**Tâches :** `infrastructure/extraction/openai_corrector.py` : transcript complet et état du formulaire en entrée, sortie JSON `corrections[] {champ, ancienne, nouvelle, raison}` ; normalisation des dates, doses et unités ; règle : un champ confiant n'est modifié que sur contradiction explicite, appliquée **dans le code**, pas seulement dans la consigne.
**Test :** un champ confiant non contredit n'est jamais modifié.

### LIVE-15.4 : Récap annoté
**Tâches :** `recap.py` annonce chaque correction (« J'ai corrigé la dose… »). Le résultat final porte `corrections[]`.
**Test :** `test_recap` étendu.

---

# EPIC 16 : Intégration par webhook signé

**Dépend de :** 15 (pour `corrections[]` dans `session.completed`). Le reste peut démarrer en parallèle.

### DATA-16.1 : Domaine et migration
**Tâches :** entités `WebhookEndpoint` (url HTTPS, événements, mode léger ou complet, secret chiffré, secret précédent pendant la rotation) et `WebhookDelivery` (event_id, statut, tentatives, sans donnée clinique) ; repositories ; migration Alembic ; clé de chiffrement `WEBHOOK_ENC_KEY` (Fernet) dans l'environnement.
**Test :** le secret est chiffré en base, puis déchiffré correctement.

### INT-16.2 : Signature et envoi
**Tâches :** port `webhook_sender` ; `infrastructure/webhooks/sender.py` (httpx ; en-têtes `X-VTF-Timestamp` et `X-VTF-Signature: v1=HMAC-SHA256(secret, ts + "." + corps brut)`).
**Test :** vecteurs de signature connus ; deux signatures pendant la rotation.

### INT-16.3 : File et réessais dans Redis
**Tâches :** worker `infrastructure/webhooks/worker.py` ; délais 1 min, 5 min, 30 min, 2 h, 12 h, puis abandon ; pour `form.updated`, **seul le dernier état** de la session est gardé (écrasement par clé de session).
**Test :** suite de réessais avec horloge simulée ; regroupement de `form.updated`.

### INT-16.4 : Événements
**Tâches :** `form.updated` (après extraction, seulement si un champ change, `seq` croissant, mode complet seulement), `session.completed`, `session.incomplete`, `webhook.test`. Émission depuis l'orchestrateur par le port.
**Test :** en mode léger, aucune valeur clinique dans le corps envoyé.

### UI-16.5 : Écran d'admin
**Tâches :** URL, événements, mode, secret affiché une seule fois et régénérable, bouton de test, journal des livraisons.

### SDK-16.6 : `verify_signature()`
**Tâches :** SDK Python et TypeScript (temps constant, fenêtre de 5 min) ; exemple de récepteur ; doc ; vérifier `RESULT_RETENTION_SECONDS` par rapport aux réessais.

---

# EPIC 17 : Questions de l'agent et épellation

**Dépend de :** 15. Le seuil VAD de l'épellation (1,5 s) n'est disponible qu'avec l'EPIC 14 ; sur Whisper, on règle le seuil de fin de parole équivalent.

### LIVE-17.1 : File de questions aux pauses
**Tâches :** file dans l'orchestrateur, vidée à la pause suivante ; une question à la fois ; « plus tard » remet la question en fin de dictée, avant la correction ; limite par session (réglage).
**Test :** aucune question n'est posée pendant que l'utilisateur parle ; report par « plus tard ».

### LIVE-17.2 : Assemblage déterministe des lettres
**Tâches :** `application/live/spelling.py` : « deux L », « e accent aigu », « tiret », « comme Anatole » → lettres. Aucun appel LLM.
**Test :** `test_spelling.py`, table de cas exhaustive.

### LIVE-17.3 : Sous-état `epellation`
**Tâches :** déclencheurs (champ `INCERTAIN` de type nom, médicament ou diagnostic ; mot hors lexique sans voisin phonétique ; « je vais épeler ») ; consigne de transcription « lettres seulement » ; relecture lettre par lettre puis mot entier ; 2 essais, puis champ laissé incertain ; limite par session.
**Test :** scénario confirmé, scénario refusé deux fois.

---

# EPIC 18 : Vocabulaire médical et noms ivoiriens

**Dépend de :** 0.4 (corpus). 18.2 nourrit 17.3.

### LEX-18.1 : Lexique structuré par domaine
**Tâches :** étendre `stt/lexicon/` (noms, médicaments DCI et commerciaux, CIM-10, actes, abréviations) avec la source et le type de chaque terme ; `prompt_builder.py` n'injecte que les termes du formulaire en cours (budget de tokens).
**Test :** la consigne reste sous le budget, quelle que soit la taille du lexique.

### LEX-18.2 : Recherche phonétique
**Tâches :** `application/lexicon/phonetic.py` (phonétique française, de type Soundex FR ou Phonex, plus une distance) ; proposition « Vous voulez dire amoxicilline ? » ; repli sur l'épellation si aucun terme n'est assez proche.
**Test :** des paires de mots mal transcrits retrouvent le bon terme.

### LEX-18.3 : Jeu de test séparé
**Tâches :** les phrases de test construites à partir du corpus ne servent jamais à régler la consigne (dossier et règle documentés).

---

# EPIC 19 : Innovations

### INNO-19.1 : Réécouter le passage douteux
**Dépend de :** 15.1 (`source_turn`).
**Tâches :** `application/live/audio_buffer.py` (phrases en mémoire, plafond de taille, purge au `final`) ; messages WS `replay_request {champ}` et `replay_audio` ; bouton dans la console et le SDK.
**Test :** tampon purgé ; plafond respecté ; aucun audio en base ni dans un webhook.

### INNO-19.2 : Lexique propre à chaque médecin
**Dépend de :** 17, 18.
**Tâches :** `practitioner_id` pseudonyme à la création de session ; entité `PractitionerLexicon` et migration ; sources (épellation, corrections, admin) ; validation obligatoire ; **filtre interdisant les champs d'identité du patient** ; page admin ; métrique corrections et épellations par session et par médecin.
**Test :** un nom de patient est refusé à l'entrée dans le lexique.

### INNO-19.3 : Alertes de cohérence (étapes 1 et 2)
**Dépend de :** 15.
**Tâches :** table de référence validée par un médecin (constantes, dates impossibles) ; contradictions internes (allergie et classe thérapeutique, doublon) ; LLM réservé au texte libre ; `alerts[]` dans le résultat, chaque alerte marquée confirmée ou corrigée ; annonce pendant le récap.
**Hors périmètre :** l'étape 3 (doses) attend un avis réglementaire.

---

## Calendrier indicatif (1 développeur, en semaines)

| Semaine | Piste A (moteur) | Piste B (produit) |
|---------|------------------|-------------------|
| S1 | Lot 0, INF-12.1, INF-12.2 | |
| S2 | VOX-12.3, EXTR-12.4, LIVE-12.5 | |
| S3 | BENCH-13.1, 13.2 (dépend des enregistrements) | EPIC 15 |
| S4 | BENCH-13.3, DEC-13.4 | EPIC 15 (fin) |
| S5–S6 | EPIC 14 (si Go) | EPIC 16 |
| S7 | LIVE-14.7 | EPIC 17 |
| S8 | DEP-14.8 (si contrat validé) | EPIC 18 |
| S9–S10 | | EPIC 19 |

Ce sont des estimations à affiner. Les vrais goulots sont externes : les enregistrements de vraies voix (EPIC 13), le corpus (EPIC 18), la validation juridique (prod), et une table clinique validée par un médecin (19.3).

## Décisions à trancher, et quand

| Décision | Doit être prise avant |
|----------|-----------------------|
| Région Novita | INF-12.1 |
| Contrat d'hébergement, ARTCI / HDS | DEP-14.8 et toute donnée réelle sur le GPU |
| Seuils de bascule | DEC-13.4 |
| Partiels (phrase par phrase, ou WhisperLive pour l'affichage) | VOX-14.5 et UI-14.6 |
| Voix Piper ou Qwen3-TTS | Hors chemin critique (Piper par défaut) |
| Limites par session (questions, épellations) | LIVE-17.1 et 17.3 |
