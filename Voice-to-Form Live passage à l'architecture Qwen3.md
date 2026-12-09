# Voice-to-Form Live : passage à l'architecture Qwen3

Dec 8, 2026 · @Fanigue

## En bref

Voice-to-Form garde son backend, sa machine à états (collecte → récap → final) et sa voix Piper. On remplace WhisperLive et Ollama Cloud par **Qwen3-Omni**, le modèle de l'agent vocal Qwen3, hébergé sur notre propre GPU Novita.

Trois changements :

- **Plus de Whisper.** Qwen3-Omni écoute directement l'audio de la phrase du médecin, sans transcription intermédiaire.
- **Silero VAD dans le backend.** Il prend le relais de WhisperLive pour détecter la fin de parole et les coupures (barge-in).
- **Le LLM chez nous.** L'agent et l'extracteur appellent un `llama-server` sur une carte NVIDIA L40S louée, au lieu d'`ollama.com`.

Pourquoi :

- **Données de santé.** Le transcript ne transite plus par un service tiers : il reste sur des machines que nous contrôlons.
- **Un modèle de moins à faire tourner** : Omni fait à la fois le travail du STT et du LLM.
- **Un seul cerveau pour nos deux projets.** Même fichier, même moteur, mêmes réglages et mêmes méthodes de mesure que l'agent vocal Qwen3.

Les deux premiers changements (héberger le LLM, puis retirer Whisper) sont indépendants. On peut faire le premier seul, sans risque pour la qualité de reconnaissance, et ne faire le second qu'après mesure.

## Pipeline cible

Le sandwich STT → LLM → TTS devient VAD → Omni → TTS : Qwen3-Omni fait à la fois l'oreille et le cerveau, sur une machine à part.

&#91;embedded content: architecture cible · 2 machines\]

Pour chaque phrase terminée, le backend envoie l'audio à Omni et reçoit en retour le transcript, la réponse en flux et les champs extraits. Tout le reste ne quitte pas le serveur CPU.

## Les briques, avant et après

Seules les briques de reconnaissance et de LLM changent de modèle et de machine ; la voix, l'API et l'admin ne bougent pas.

| Brique | Aujourd'hui | Cible | Format et compression | Moteur | Machine |
| --- | --- | --- | --- | --- | --- |
| Détection de parole | Fournie par WhisperLive | Silero VAD | ONNX, 2,3 Mo | onnxruntime, dans le backend | Serveur CPU |
| Compréhension de la parole | WhisperLive (faster-whisper) | Qwen3-Omni-30B-A3B-Instruct, écoute l'audio | GGUF Q4\_K\_M (18,6 Go) + mmproj Q8\_0 (1,3 Go) | llama.cpp CUDA (`llama-server`) | GPU Novita L40S 48 Go |
| Agent (réponses) | LLM Ollama Cloud | Le même Qwen3-Omni | idem | idem | GPU Novita |
| Transcript affiché et extraction | Transcript WhisperLive + LLM Ollama Cloud | Transcription par Omni, puis extraction JSON par Omni | idem | idem | GPU Novita |
| Voix | Piper `fr_FR-siwis-medium` | Inchangée | ONNX | Piper HTTP | Serveur CPU |
| API, admin, base, cache | FastAPI, React, Postgres, Redis | Inchangés | – | – | Serveur CPU |

Un seul fichier de modèle sert donc trois usages (transcrire, répondre, extraire). C'est le même GGUF que sur le Mac de l'agent Qwen3 : seul le moteur est compilé pour CUDA au lieu de Metal.

## Répartition des serveurs

Le serveur CPU porte tout ce qui est léger ou applicatif ; la carte Novita ne porte que Qwen3-Omni.

|  | Serveur CPU (dev, puis prod) | GPU Novita L40S 48 Go |
| --- | --- | --- |
| Services | backend (avec Silero), frontend, Postgres, Redis, Piper, Caddy | `llama-server` CUDA avec Omni |
| Pourquoi là | Silero et Piper sont de petits modèles ONNX faits pour le processeur | Omni pèse 20 Go et serait beaucoup trop lent sur processeur |
| Mémoire | Pas de modèle lourd | Poids ≈ 20 Go + cache KV, sur 48 Go |
| Coût | Celui du serveur actuel | ≈ 0,55 $/h à la demande, soit ≈ 400 $/mois s'il tourne en continu |

**Réglages du moteur.** Par tour de parole, le backend fait jusqu'à trois appels à Omni : transcrire, répondre, extraire. Il faut donc plusieurs conversations en parallèle (`--parallel 3`). Attention : dans llama.cpp, le contexte `-c` est partagé entre ces emplacements. Pour garder 12 288 tokens chacun, il faut `-c 36864`. La L40S a la place pour ce cache KV.

**Réseau.** Choisir une région Novita proche des utilisateurs (Europe), pas la Californie du premier test : l'aller-retour se répète à chaque tour. L'audio d'une phrase reste léger : en 16 kHz mono 16 bits, 6 s font ≈ 190 Ko.

**Sécurité du lien.** `llama-server` ne doit jamais être ouvert sur Internet. Il écoute sur `127.0.0.1` et le backend l'atteint par un tunnel SSH ou un réseau privé (WireGuard), avec en plus une clé (`--api-key`).

**En développement**, on allume l'instance pour les sessions de test et on l'arrête ensuite. Une instance arrêtée peut encore facturer son disque.

## Changements dans le code

La clean architecture fait le gros du travail : on ajoute des adapters derrière les ports existants, sans toucher au domaine ni à l'orchestrateur, et la bascule se fait par `.env`.

**Nouveaux adapters** (noms proposés) :

| Fichier | Port | Rôle |
| --- | --- | --- |
| `infrastructure/vad/silero.py` | nouveau port `vad` | Trames PCM → début de parole, fin de parole, coupure |
| `infrastructure/speech/omni.py` | `speech_agent` | Enchaîne Silero → Omni → Piper, à côté de `sandwich.py` qui reste intact |
| `infrastructure/speech/reply.py` (`OpenAICompatStreamingReply`) | `llm` | Réponse en flux depuis `llama-server` (API OpenAI), audio de la phrase joint |
| `infrastructure/stt/omni_transcriber.py` | `stt` | Transcription de la phrase par Omni, pour le message `transcript` et l'extracteur |
| `infrastructure/extraction/openai_flat_extractor.py` | `extractor` | Même schéma plat qu'aujourd'hui, sortie JSON imposée par `response_format` |

**Variables `.env`** (proposées) : `SPEECH_AGENT=omni`, `LLM_URL`, `LLM_API_KEY`, `AGENT_BACKEND=openai_compat`, `EXTRACTOR_BACKEND=openai_compat`, `VAD_SILENCE_MS=900`. Remettre `SPEECH_AGENT=sandwich` ramène l'architecture actuelle.

**À réutiliser :**

- le rééchantillonnage PCM 24 kHz → 16 kHz de `whisperlive.py`, dont Silero et Omni ont besoin ;
- le lexique de hotwords (`stt/lexicon/`) : il n'existe pas d'équivalent dans Omni, il devient une ligne de la consigne de transcription (noms ivoiriens, médicaments du formulaire) ;
- `prompt_builder.py`, qui fabrique déjà ce lexique à partir du `FormDefinition`.

**Inchangé :** `domain/`, `RunLiveDialogue` et sa machine à états, `recap.py`, `confirmation.py`, `segmenter.py`, `FormExtractor` (fusion sans écraser un champ confiant), l'API, la sécurité, la base, l'admin et le SDK.

**Tests :** les fakes existants couvrent l'orchestrateur ; on ajoute des tests pour chaque nouvel adapter, et `test_dependency_rule.py` doit toujours passer.

## Intégration par webhook

Voice-to-Form reste un service indépendant : la plateforme médicale des médecins l'appelle par API, et nous lui envoyons par webhook signé le formulaire au fil de la dictée, puis sa version corrigée et validée.

**Les deux sens de la connexion**

| Sens | Comment | Authentification |
| --- | --- | --- |
| Plateforme → Voice-to-Form | API d'intégration existante : créer une session, lister les formulaires, récupérer le résultat | Clé `X-API-Key` créée dans l'admin (déjà en place) |
| Voice-to-Form → plateforme | Webhook : un `POST` HTTPS vers l'URL déclarée par la plateforme, à chaque événement | Signature HMAC-SHA256 avec un secret propre au compte |

**Événements** : `form.updated` (des champs viennent d'être remplis ou modifiés, pendant la dictée), `session.completed` (formulaire corrigé puis validé vocalement), `session.incomplete` (limite de tours, arrêt ou déconnexion), `webhook.test` (bouton de test de l'admin).

**Remplissage en direct**

Le formulaire se remplit pendant que le médecin parle, par deux canaux selon qui doit le voir :

| Qui voit le formulaire | Canal | Délai |
| --- | --- | --- |
| L'écran du médecin, dans la plateforme | Message `form_state` du WebSocket live, via le SDK (existe déjà) | Immédiat, sans détour par le serveur de la plateforme |
| Le serveur de la plateforme (brouillon dans le dossier patient) | Webhook `form.updated` après chaque tour | Un appel HTTPS de plus par tour |

Recommandation : l'affichage en direct passe par le WebSocket. Le webhook `form.updated` sert quand le serveur de la plateforme doit enregistrer le brouillon au fil de l'eau.

Règles de `form.updated` :

- envoyé après l'extraction de chaque tour, seulement si un champ a changé ;
- contient les champs modifiés (`{champ: {valeur, confiance}}`) et un numéro `seq` croissant par session : la plateforme ignore un message plus ancien que le dernier reçu ;
- en cas d'échec de livraison, on ne rejoue pas chaque état intermédiaire : seul le dernier état de la session est renvoyé ;
- les valeurs restent des brouillons tant que `session.completed` n'est pas arrivé.

**Correction finale**

Avant le récap vocal, une dernière passe relit toute la dictée d'un coup pour corriger ce que l'extraction tour par tour a pu manquer. La machine à états gagne un état : collecte → **correction** → récap → final.

1. Omni reçoit le transcript complet de la session (gardé en mémoire, jamais stocké) et l'état du formulaire.
2. Il vérifie la cohérence (une date contredite plus loin, un traitement changé en cours de dictée), normalise les formats (dates, doses, unités) et aligne médicaments et diagnostics sur le lexique.
3. Chaque correction est notée : champ, ancienne valeur, nouvelle valeur, raison. Un champ confiant n'est modifié que si la dictée le contredit explicitement.
4. La plateforme reçoit les valeurs corrigées par `form.updated`, et le récap vocal signale chaque correction (« J'ai corrigé la dose : 500 mg au lieu de 50 mg, c'est bien ça ? »).
5. Après la validation vocale, `session.completed` envoie le formulaire final et la liste des corrections.

La correction a toujours lieu avant la validation : le médecin valide la version finale, jamais une version modifiée après coup. Elle ajoute un appel à Omni avant le récap, dont la durée est à mesurer ; l'agent dit une phrase d'attente pendant ce temps.

**Signature** (même principe que Stripe ou GitHub) :

- en-têtes `X-VTF-Timestamp` et `X-VTF-Signature: v1=<HMAC-SHA256(secret, timestamp + "." + corps brut)>` ;
- la plateforme recalcule la signature, la compare en temps constant et refuse tout message de plus de 5 minutes (contre le rejeu) ;
- chaque événement porte un `event_id` unique : la plateforme ignore un doublon ;
- rotation du secret : deux secrets valides pendant la transition, puis l'ancien est retiré.

Le secret ne peut pas être haché comme les clés d'API, puisqu'il sert à signer : il est **chiffré** en base, avec une clé de chiffrement fournie par l'environnement.

**Livraison** : une réponse `2xx` vaut accusé de réception. Sinon, nouvelles tentatives espacées (1 min, 5 min, 30 min, 2 h, 12 h), puis abandon signalé dans l'admin. La file d'attente vit dans Redis.

**Données de santé dans le webhook** : deux modes au choix du compte.

- **Léger (par défaut)** : le webhook ne contient que `event_id`, `session_id`, `form_id` et le statut. La plateforme récupère ensuite le formulaire avec `GET /v1/integration/sessions/{id}/result` et sa clé d'API. Aucune donnée clinique ne passe dans la file de réessais.
- **Complet** : les valeurs du formulaire sont dans le webhook. C'est plus simple pour la plateforme, mais les données de santé restent dans Redis tant que la livraison n'a pas réussi.

Le webhook `form.updated` contient forcément des valeurs du formulaire : il n'existe qu'en mode complet. Un compte en mode léger suit le remplissage en direct par le WebSocket seulement, et reçoit `session.completed` sans données cliniques.

Avec le mode léger, la durée de conservation du résultat (`RESULT_RETENTION_SECONDS`) doit laisser le temps à la plateforme de venir le chercher, réessais compris.

**Écran d'admin** (page du compte) : créer et révoquer les clés d'API (existant), déclarer l'URL du webhook (HTTPS obligatoire), choisir les événements et le mode, afficher le secret une seule fois et le régénérer, envoyer un test, consulter le journal des livraisons (statut, tentatives, sans donnée clinique).

**Code** : entités `WebhookEndpoint` et `WebhookDelivery` dans `domain/`, un port `webhook_sender`, un expéditeur `httpx` et un worker de réessais dans `infrastructure/webhooks/`, une migration Alembic. Le SDK Python et TypeScript fournit une fonction `verify_signature()` pour la plateforme.

## Épellation des mots mal compris

Quand l'agent doute d'un nom ou d'un terme médical, il demande au médecin de l'épeler, relit le mot, et après deux échecs laisse le champ incertain plutôt que de deviner.

**Déclencheurs**

- l'extracteur rend un champ `INCERTAIN` de type nom, prénom, médicament ou diagnostic ;
- le mot transcrit n'est pas dans le lexique, et la recherche phonétique ne trouve aucun terme proche (section suivante) ;
- le médecin annonce lui-même « je vais épeler ».

&#91;embedded content: épellation · 2 essais au plus\]

Le mot n'est écrit dans le formulaire qu'après la relecture confirmée par le médecin.

**Détails**

- **Fin de parole** : le médecin marque une pause entre les lettres. En mode épellation, le seuil de silence de Silero passe de 0,9 s à environ 1,5 s, valeur à régler par mesure.
- **Transcription** : une consigne dédiée demande à Omni de ne rendre que des lettres, en comprenant « deux L », « e accent aigu », « tiret » ou « comme Anatole ».
- **Assemblage** : fait par du code déterministe (`application/live/spelling.py`), pas par le LLM, pour qu'aucune lettre ne soit inventée.
- **Relecture** : l'agent relit lettre par lettre, puis le mot entier. Un « non » relance une seule fois.
- **Machine à états** : un sous-état `epellation`, possible en collecte et pendant la correction du récap.
- **Limite par session** : un nombre maximum de demandes d'épellation, à fixer, pour ne pas lasser le médecin.
- **Option** : proposer à l'admin d'ajouter au lexique du compte un mot validé par épellation. Jamais automatiquement, pour ne pas polluer le lexique.

## Interruptions dans les deux sens

Le médecin peut couper l'agent à tout moment ; l'agent, lui, ne parle jamais par-dessus le médecin et pose ses questions à la pause suivante.

| Sens | Comportement | Comment |
| --- | --- | --- |
| Le médecin coupe l'agent | La voix s'arrête, la génération en cours est annulée, la nouvelle phrase du médecin est traitée | Silero continue d'écouter pendant que l'agent parle (barge-in, déjà prévu) |
| L'agent a une question pendant la dictée | Il attend la pause suivante, puis pose une question courte | File de questions dans l'orchestrateur, vidée aux pauses |

**Pourquoi l'agent ne coupe pas le médecin en pleine phrase**

- Omni ne reçoit l'audio qu'une fois la phrase terminée : il ne sait pas ce que dit le médecin pendant qu'il parle. Le faire demanderait une transcription partielle en continu, celle que l'on retire avec WhisperLive.
- Parler par-dessus quelqu'un, c'est le full-duplex : les modèles qui le font nativement (Moshi, PersonaPlex) sont en anglais seulement.
- En dictée médicale, être coupé au milieu d'une phrase gêne plus qu'il n'aide. La pause naturelle entre deux phrases arrive en général en quelques secondes.

**Règles des questions de l'agent**

- Seulement pour ce qui bloque : mot incompris (épellation), contradiction, champ obligatoire manquant.
- Une question à la fois, courte, puis l'agent rend la parole.
- Le médecin peut dire « plus tard » : la question est gardée et reposée à la fin de la dictée, avant la correction finale.
- Une limite de questions par session, à fixer, pour ne pas hacher la dictée.
- Pendant que le médecin dicte sans pause, l'agent peut placer un court acquiescement (« d'accord »), déjà prévu comme backchannel, sans prendre la parole.

**Pièges à tester**

- **Écho** : la voix de l'agent captée par le micro ne doit pas déclencher une fausse coupure. Il faut activer l'annulation d'écho du navigateur (`echoCancellation`) et la tester sur les vrais postes des médecins.
- **Bruits courts** : un « hmm » ou une toux ne doit pas couper l'agent. Il faut une durée minimale de parole avant de déclarer une coupure (380 ms dans l'agent Qwen3).
- **Seuil de fin de phrase** : un médecin qui réfléchit marque des pauses. Un seuil trop court fait parler l'agent au mauvais moment. Partir de 0,9 s et régler par mesure.

## Vocabulaire médical et noms ivoiriens

Le système ne sert qu'à des médecins : on réunit dès le développement le vocabulaire qu'ils emploient et les noms de leurs patients, pour réduire les erreurs avant même l'épellation.

**Corpus à réunir**

| Domaine | Contenu | Sources possibles | Usage |
| --- | --- | --- | --- |
| Noms et prénoms ivoiriens | Noms baoulé, bété, dioula, sénoufo, agni, gouro et des autres groupes, avec leurs graphies courantes | Listes à constituer avec des partenaires, sans lien avec des patients réels | Lexique, recherche phonétique, jeu de test |
| Médicaments | DCI et noms commerciaux disponibles en Côte d'Ivoire | Liste nationale des médicaments essentiels ([LNME, arrêté du ministre de la Santé](https://extranet.who.int/uhcpartnershiplivemonitoring/node/131226)), produits enregistrés auprès de l'[AIRP](https://fr.allafrica.com/stories/202609170316.html) | Lexique des champs médicament |
| Diagnostics | Libellés et codes | CIM-10 de l'OMS en français | Lexique des champs diagnostic |
| Comptes rendus de chirurgie | Actes, gestes, matériel, abréviations | Modèles de comptes rendus fournis par les médecins partenaires | Lexique et formulaires de type compte rendu |
| Abréviations médicales | HTA, AVC, NFS… et leur forme développée | Médecins partenaires | Transcription et extraction |

**Comment l'agent s'en sert**, du plus léger au plus lourd, comme pour tout ajustement d'un modèle :

1. **Consigne** : `prompt_builder.py` met dans la consigne de transcription les termes du formulaire en cours, champ par champ. Le lexique complet ne tient pas dans un contexte de 12 288 tokens : seul ce qui sert au formulaire y entre.
2. **Recherche phonétique** : le mot transcrit est comparé au lexique complet par similarité phonétique. Un terme proche est proposé au médecin (« Vous voulez dire amoxicilline ? »). C'est l'équivalent d'un RAG appliqué aux mots.
3. **Épellation** : en dernier recours, quand rien de proche n'est trouvé (section précédente).
4. **Fine-tuning**, plus tard, seulement si les mesures montrent des erreurs qui persistent. Il faudrait alors des heures d'enregistrements transcrits de vrais médecins, avec leur consentement.

**Jeu de test** : des phrases dictées par des médecins, construites à partir de ces corpus, gardées à part et jamais utilisées pour régler la consigne. C'est ce jeu qui sert aux mesures avant bascule.

**Données** : aucun corpus ne contient de données de patients réels. Les listes de noms ne sont reliées à aucune personne.

## Pistes d'innovation

Trois fonctions sont retenues : réécouter le passage douteux, un lexique propre à chaque médecin, et des alertes de cohérence clinique. Elles s'appuient sur ce que le système sait déjà faire.

### 1. Réécouter le passage douteux

Sur un champ incertain, le médecin appuie sur un bouton et réentend la phrase où il a dicté la valeur. Il vérifie en quelques secondes au lieu de tout relire.

- **Ce qu'on réécoute** : la phrase entière, telle que Silero l'a découpée (souvent 3 à 10 s). Omni ne donne pas l'instant précis de chaque mot, donc on ne peut pas isoler la seule valeur.
- **Rattachement** : chaque valeur extraite garde le numéro du tour d'où elle vient (`source_turn` dans `FieldValue`).
- **Stockage** : l'audio des phrases reste en mémoire pendant la session seulement, puis il est effacé à la fin, comme le transcript. Il n'entre jamais dans la base ni dans un webhook. En 16 kHz mono 16 bits, 10 minutes de dictée font environ 19 Mo par session, avec un plafond à fixer.
- **Fenêtre** : possible jusqu'à la validation vocale du récap. Après le message `final`, l'audio n'existe plus.
- **Code** : un tampon de phrases (`application/live/audio_buffer.py`), un message entrant `replay_request {champ}` et un message sortant `replay_audio` sur le WebSocket, un bouton écouter dans la console et dans le SDK.

### 2. Un lexique propre à chaque médecin

Le système apprend les abréviations, les médicaments et les formulations de chaque médecin, et se trompe moins à chaque consultation, sans fine-tuning.

- **Identification** : la plateforme transmet un identifiant pseudonyme du médecin (`practitioner_id`) à la création de la session.
- **Sources des mots** : mots validés par épellation, corrections de la correction finale, ajouts de l'admin.
- **Validation** : un mot n'entre dans le lexique qu'après accord. Par exemple, l'agent demande à la fin du récap « Je retiens ce terme pour la prochaine fois ? », ou l'admin valide depuis son écran.
- **Usage** : `prompt_builder.py` ajoute à la consigne les termes du médecin les plus utilisés, dans la limite du contexte, et la recherche phonétique couvre tout son lexique.
- **Interdit** : aucun nom de patient. Seuls les termes médicaux et les abréviations entrent dans le lexique, jamais les champs d'identité du patient.
- **Code** : entité `PractitionerLexicon` (terme, type, source, statut proposé ou validé, nombre d'usages), une migration, une page dans l'admin.
- **Mesure** : suivre, médecin par médecin, le nombre de corrections et d'épellations par session. Il doit baisser avec le temps.

### 3. Des alertes de cohérence clinique

Pendant le récap, l'agent signale ce qui semble incohérent ; le médecin confirme ou corrige. L'alerte informe, elle ne décide jamais.

- **Règles déterministes d'abord** : les seuils et les listes viennent d'une table de référence validée par un médecin ou un pharmacien partenaire, jamais de la mémoire du modèle.
- **Le modèle seulement pour le texte libre** : repérer une contradiction dans un champ rédigé (« pas d'allergie » puis « allergique à la pénicilline »).
- **Restitution** : l'agent le dit pendant le récap (« La tension notée est de 30 sur 8, c'est bien ça ? »). Le résultat final porte une liste `alerts[]`, chacune marquée confirmée ou corrigée par le médecin.

**Ordre de déploiement**, du moins risqué au plus sensible :

| Étape | Contrôles | Source de référence |
| --- | --- | --- |
| 1 | Constantes hors des valeurs plausibles (tension, température, pouls), dates impossibles (intervention dans le futur, âge négatif) | Table interne validée par un médecin |
| 2 | Contradictions internes : allergie notée et médicament de la même classe prescrit, même médicament deux fois | Classes thérapeutiques du lexique médicaments |
| 3 | Doses hors des fourchettes habituelles | Référentiel pharmaceutique à choisir et à tenir à jour |

**Cadre réglementaire** : un logiciel qui aide à la décision clinique peut être classé dispositif médical. Les étapes 1 et 2 restent des contrôles de saisie ; l'étape 3 demande un avis réglementaire avant d'être lancée, en Côte d'Ivoire comme dans chaque pays client.

## Plan de migration

On sort d'abord de l'Ollama Cloud en gardant Whisper, puis on remplace Whisper seulement si les mesures le justifient ; chaque étape se défait par `.env`.

1. **Monter le GPU.** Instance L40S en Europe, image CUDA, llama.cpp compilé pour CUDA, le GGUF Q4\_K\_M et le mmproj de l'agent Qwen3. Vérifier à la main qu'un fichier audio envoyé à `llama-server` donne bien une réponse en texte.
2. **Brancher le lien.** Tunnel ou réseau privé entre le serveur CPU et le GPU, clé d'API, `LLM_URL` dans le `.env` de dev.
3. **Sortir d'Ollama Cloud, Whisper gardé.** Agent et extracteur passent sur `llama-server` (adapters `openai_compat`), WhisperLive reste le STT. Le transcript ne quitte plus nos machines dès cette étape.
4. **Mesurer Omni comme oreille, hors produit.** Sur le même jeu de phrases enregistrées, comparer la transcription de WhisperLive et celle d'Omni (section suivante).
5. **Ajouter Silero et l'adapter `omni`** derrière `SPEECH_AGENT=omni`, en dev uniquement. `sandwich` reste la valeur par défaut.
6. **Rejouer les scénarios complets** : collecte, récap, correction, validation vocale, coupure de parole, déconnexion.
7. **Basculer la prod** quand les critères sont atteints, en gardant WhisperLive déployable quelques semaines pour revenir en arrière.

## Mesures avant de basculer

Omni ne remplace Whisper que s'il fait au moins aussi bien sur nos cas réels ; on mesure d'abord l'architecture actuelle pour avoir un point de comparaison.

**Le banc d'essai** (même méthode que pour l'agent Qwen3) :

- 30 à 50 phrases de consultation enregistrées par de vraies voix, avec des noms ivoiriens, des médicaments, des dates, des chiffres et quelques phrases en nouchi ;
- pour chaque phrase, la transcription attendue et les champs du formulaire attendus ;
- au moins 5 passages : un seul passage ne prouve rien ;
- pas de voix de synthèse pour juger la reconnaissance.

**Critères à fixer avec l'équipe** (les seuils restent à décider) :

| Ce qu'on mesure | Critère de bascule |
| --- | --- |
| Noms et médicaments du lexique bien reconnus | Omni ≥ WhisperLive avec hotwords |
| Champs du formulaire bien remplis par l'extracteur | ≥ résultat actuel |
| JSON d'extraction valide | Toujours, sur tous les passages |
| Premier son après la fin de la phrase (médiane) | ≤ valeur actuelle |
| Coupure de parole et validation vocale du récap | Fonctionnent dans tous les scénarios rejoués |

La valeur actuelle de chaque ligne n'est pas encore connue : la mesurer est la première tâche du banc.

## Risques et décisions à trancher

Le plus gros risque est la reconnaissance des noms propres et des médicaments sans hotwords ; le reste se règle par des choix explicites.

**Risques**

| Risque | Pourquoi | Parade |
| --- | --- | --- |
| Noms ivoiriens et médicaments mal compris | Omni n'a pas de mécanisme de hotwords comme Whisper | Lexique par formulaire, recherche phonétique, puis épellation ; mesuré avant bascule, WhisperLive gardé en secours |
| Plus de transcription partielle pendant que le médecin parle | Omni reçoit la phrase entière après la fin de parole | Le transcript s'affiche après chaque phrase ; prévenir les clients du SDK |
| Déclenchement spéculatif à revoir | Il s'appuie aujourd'hui sur les partiels du STT | Le déclencher sur un silence court de Silero, annulé si la parole reprend |
| Raisonnement limité sur les demandes complexes | MoE avec 3 milliards de paramètres actifs par token | Garder la machine à états et les récaps déterministes ; mesurer l'extraction |
| Un seul GPU, point de panne unique | Si l'instance tombe, plus d'agent ni d'extraction | Message de secours parlé et session marquée `incomplet` |
| Montée en charge limitée | `llama-server` sert peu de conversations à la fois | Au-delà de quelques médecins simultanés : vLLM avec Omni en AWQ, sur la même carte |

**Décisions à prendre**

- [ ] **Voix** : garder Piper (CPU, déjà en prod, voix neutre) ou passer à Qwen3-TTS sur le GPU (plus naturelle, en PyTorch CUDA car la version MLX ne tourne que sur Mac) ? Recommandation : Piper d'abord, Qwen3-TTS à tester ensuite.
- [ ] **Partiels** : accepter un transcript affiché phrase par phrase, ou garder WhisperLive uniquement pour l'affichage en direct ?
- [ ] **Données de santé** : Novita reste un hébergeur tiers, même si nous contrôlons la machine. Faire valider le contrat d'hébergement et le cadre légal (en Côte d'Ivoire, la protection des données personnelles relève de l'ARTCI ; pour des clients en France, la certification HDS).
- [ ] **Région Novita** : choisir la plus proche des utilisateurs parmi celles disponibles.
- [ ] **Seuils de bascule** du banc d'essai.
