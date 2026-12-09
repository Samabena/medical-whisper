"""Lexique global de hotwords STT — noms africains/ivoiriens + vocabulaire médical.

Whisper reconnaît mal les noms de personnes ouest-africains (Kouassi, N'Guessan…) et
certains termes médicaux : ce lexique, fusionné aux hotwords dérivés du formulaire,
biaise la reconnaissance du serveur WhisperLive (champ `hotwords` du handshake).

CONTRAINTE faster-whisper : les hotwords sont injectés dans la fenêtre de prompt du
modèle (~224 tokens, tronquée en GARDANT LA TÊTE) → l'ordre = priorité décroissante et
un cap est indispensable. Chaque fichier `.txt` (un terme par ligne, `#` = commentaire)
est donc TRIÉ par utilité décroissante, et `merge_hotwords` sélectionne un sous-ensemble
borné : formulaire d'abord (vocabulaire du cas d'usage), puis prénoms, noms de famille,
pathologies, médicaments (quotas). Déterministe : mêmes entrées → même sélection.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

_ICI = Path(__file__).resolve().parent

# (fichier, part du budget restant) — priorité décroissante. Les noms de personnes sont
# le vrai manque de Whisper ; le vocabulaire médical du formulaire arrive déjà en tête
# via les hotwords du formulaire.
_CATEGORIES: tuple[tuple[str, float], ...] = (
    ("prenoms", 0.35),
    ("noms_famille", 0.25),
    ("pathologies", 0.20),
    ("medicaments", 0.20),
)


@dataclass(frozen=True)
class Lexicon:
    """Lexique chargé, par catégorie (tuples immuables, ordre = priorité)."""

    prenoms: tuple[str, ...] = ()
    noms_famille: tuple[str, ...] = ()
    pathologies: tuple[str, ...] = ()
    medicaments: tuple[str, ...] = ()


def _lire(path: Path) -> tuple[str, ...]:
    """Lit un fichier lexique : un terme par ligne, `#` = commentaire, ordre préservé."""
    if not path.exists():
        logger.warning("Lexique STT absent : %s (catégorie ignorée)", path)
        return ()
    termes: list[str] = []
    for ligne in path.read_text(encoding="utf-8").splitlines():
        terme = ligne.strip()
        if terme and not terme.startswith("#"):
            termes.append(terme)
    return tuple(termes)


@lru_cache
def load_lexicon(directory: str = "") -> Lexicon:
    """Charge le lexique (caché). `directory` vide ⇒ dossier du package.

    Un fichier manquant donne une catégorie vide (warning) — jamais bloquant.
    """
    base = Path(directory) if directory else _ICI
    return Lexicon(**{nom: _lire(base / f"{nom}.txt") for nom, _ in _CATEGORIES})


def merge_hotwords(
    form_hotwords: list[str], lexicon: Lexicon, max_words: int
) -> list[str]:
    """Fusionne hotwords du formulaire (prioritaires) + lexique global, borné à `max_words`.

    Le budget restant après les mots du formulaire est réparti par quotas entre les
    catégories (tête de fichier d'abord), avec déduplication insensible à la casse.
    Si une catégorie n'épuise pas son quota, le reliquat profite aux suivantes.
    """
    vus: set[str] = set()
    resultat: list[str] = []

    def ajouter(termes, limite: int) -> None:
        for terme in termes:
            if len(resultat) >= max_words or limite <= 0:
                return
            cle = terme.casefold()
            if cle in vus:
                continue
            vus.add(cle)
            resultat.append(terme)
            limite -= 1

    # 1) Le vocabulaire du formulaire (labels + enums) prime toujours.
    ajouter(form_hotwords, max_words)
    # 2) Lexique global : quotas sur le budget restant, reliquat reporté.
    budget = max_words - len(resultat)
    if budget <= 0:
        return resultat
    report = 0
    for nom, part in _CATEGORIES:
        quota = int(budget * part) + report
        avant = len(resultat)
        ajouter(getattr(lexicon, nom), quota)
        report = quota - (len(resultat) - avant)
    # 3) Complément : si des catégories courtes ont laissé du budget, on le redistribue
    #    aux autres (ordre de priorité) plutôt que d'envoyer moins de mots que permis.
    for nom, _ in _CATEGORIES:
        if len(resultat) >= max_words:
            break
        ajouter(getattr(lexicon, nom), max_words - len(resultat))
    return resultat
