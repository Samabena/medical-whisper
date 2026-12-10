# Banc d'essai Whisper vs Omni (EPIC 13)

Omni ne remplace WhisperLive que s'il fait **au moins aussi bien sur nos cas réels**. On mesure
d'abord l'architecture actuelle (BENCH-13.2), puis Omni, avec le même jeu et la même méthode (BENCH-13.3).

## Jeu de test (hors git)

`bench/data/` est ignoré par git : il contient de **vraies voix**. Aucune donnée de patient réel
ne doit y figurer : les noms sont construits à partir des listes du corpus et ne désignent personne.

```
bench/data/heldout/      ← jeu d'ÉVALUATION (on mesure, on ne règle pas)
  form.json        {"form_id", "titre", "langue": "fr", "fields": [{name, label, type, required?, enum_values?, description?}]}
  manifest.jsonl   {"id": "p01", "audio": "p01.wav", "transcript": "...", "champs": {...}, "termes": ["Kouassi", "amoxicilline"]}
  p01.wav …        16 kHz mono 16 bits : ffmpeg -i in.m4a -ar 16000 -ac 1 -sample_fmt s16 p01.wav
```

Contenu attendu : 30 à 50 phrases de consultation dites par de vraies voix (pas de synthèse),
avec des noms ivoiriens, des médicaments, des dates, des chiffres et quelques phrases en nouchi.
Ce jeu ne sert **jamais** à régler les consignes.

## Jeu de test séparé (LEX-18.3)

| Dossier | Rôle | Qui le lit |
|---------|------|------------|
| `bench/data/heldout/` | évaluation (BENCH-13.2/13.3, comparaisons) | `bench.run` uniquement |
| `bench/data/tuning/` | réglage des consignes, exemples, lexique | les personnes qui itèrent sur les consignes |

Règles :
- les phrases de `tuning/` sont construites **séparément** à partir du corpus (autres noms,
  autres tournures) ; on ne copie jamais une phrase de `heldout/` vers `tuning/` ;
- on n'ouvre pas `heldout/manifest.jsonl` pour écrire une consigne, un exemple few-shot ou une
  entrée de lexique ; on n'y regarde que les **scores** sortis par `bench.run` ;
- après tout ajout de phrases d'évaluation : `python -m bench.heldout register --data bench/data/heldout`.
  Le registre `bench/heldout_fingerprints.txt` (versionné) ne contient que des empreintes
  SHA-256 des suites de 6 mots, jamais le texte ;
- `tests/test_heldout_guard.py` (et `python -m bench.heldout check`) échoue si une consigne
  générée ou un texte source de `app/` reprend une de ces suites. Les termes isolés du lexique
  (« Kouassi », « amoxicilline ») restent permis : seules les phrases sont protégées.

## Lancer

Depuis `backend/`, avec un `.env` qui renseigne `WHISPERLIVE_URL`, `LLM_URL` et `LLM_API_KEY`
(GPU allumé, tunnel ouvert), et éventuellement `TTS_BACKEND=piper_http` pour mesurer le premier son :

```bash
python -m bench.run --data bench/data/heldout --stt whisperlive --passes 5 --out bench/out/whisper.csv
python -m bench.run --data bench/data/heldout --stt omni        --passes 5 --out bench/out/omni.csv
```

- `--realtime` : envoie l'audio à WhisperLive au rythme réel (latence plus représentative).
- `--no-agent` : ne mesure que la transcription et l'extraction.

## Ce qui est mesuré (une ligne par phrase et par passage)

| Colonne | Critère de bascule |
|---------|--------------------|
| `wer` | indicatif |
| `terms_found / terms_total` | Omni ≥ WhisperLive avec hotwords |
| `fields_ok / fields_total` | ≥ résultat actuel |
| `json_valid` | toujours vrai |
| `first_sound_ms` = `stt_ms` + `llm_ttft_ms` + `tts_first_ms` | médiane ≤ valeur actuelle |

Le résumé (`*.summary.json`) donne les moyennes et les médianes. Les seuils sont fixés par l'équipe
(DEC-13.4). Les résultats vont dans `docs/bench/baseline.md` et `docs/bench/omni_vs_whisper.md`.

Les hotwords et la consigne de transcription sont **ceux du produit** : formulaire + lexique global
pour WhisperLive, `build_transcription_prompt` pour Omni (adapter `OmniTranscriber`).

## Scénarios live de bout en bout (LIVE-14.7)

`python -m bench.scenarios` rejoue des scénarios complets (collecte, récap, correction, épellation,-in, toux, déconnexion, panne du GPU) contre un vrai backend en mode Omni, par l'API'intégration et le WebSocket. Modèle : `bench/scenarios.example.json` ; procédure et essais sur les vrais postes : `docs/live/LIVE-14.7.md`.
