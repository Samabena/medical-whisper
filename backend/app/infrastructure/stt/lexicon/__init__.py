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

from app.domain.value_objects import LexiconEntry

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


# Fichiers du lexique structuré (LEX-18.1) : tous portent `# @domaine`, `# @type`, `# @source`.
_FICHIERS: tuple[str, ...] = (
    "prenoms", "noms_famille", "medicaments", "pathologies", "cim10", "actes", "abreviations",
)


@dataclass(frozen=True)
class Lexicon:
    """Lexique chargé.

    - catégories (tuples de termes, ordre = priorité) : hotwords Whisper (`merge_hotwords`) ;
    - `entries` : toutes les entrées structurées (domaine, type, source, code, sens), pour la
      consigne Omni bornée en tokens et la recherche phonétique (EPIC 18).
    """

    prenoms: tuple[str, ...] = ()
    noms_famille: tuple[str, ...] = ()
    pathologies: tuple[str, ...] = ()
    medicaments: tuple[str, ...] = ()
    entries: tuple[LexiconEntry, ...] = ()

    def by_domain(self, domain: str) -> tuple[LexiconEntry, ...]:
        return tuple(e for e in self.entries if e.domain == domain)


_ATTRIBUTS = {"type": "type", "code": "code", "sens": "expansion", "dci": "expansion"}


def parse_lexicon_file(text: str, fallback_domain: str = "") -> list[LexiconEntry]:
    """Une ligne = `terme [| attribut=valeur]…` ; directives `# @domaine|@type|@source: …`.

    Médicaments : un terme à majuscule initiale sans type explicite est un nom commercial.
    """
    meta = {"domaine": fallback_domain, "type": "", "source": ""}
    entrees: list[LexiconEntry] = []
    for ligne in text.splitlines():
        brut = ligne.strip()
        if not brut:
            continue
        if brut.startswith("#"):
            directive = brut.lstrip("# ").split(":", 1)
            if len(directive) == 2 and directive[0].startswith("@"):
                cle = directive[0][1:].strip().lower()
                if cle in meta:
                    meta[cle] = directive[1].strip()
            continue
        morceaux = [m.strip() for m in brut.split("|")]
        champs = {"type": meta["type"], "code": "", "expansion": ""}
        explicite = False
        for attr in morceaux[1:]:
            nom, _, valeur = attr.partition("=")
            cle = _ATTRIBUTS.get(nom.strip().lower())
            if cle:
                champs[cle] = valeur.strip()
                explicite = explicite or cle == "type"
        terme = morceaux[0]
        if meta["domaine"] == "medicaments" and not explicite and terme[:1].isupper():
            champs["type"] = "commercial"
        entrees.append(LexiconEntry(
            term=terme, domain=meta["domaine"], source=meta["source"], **champs
        ))
    return entrees


def _lire(path: Path, fallback_domain: str = "") -> list[LexiconEntry]:
    """Lit un fichier lexique ; absent ⇒ liste vide (warning, jamais bloquant)."""
    if not path.exists():
        logger.warning("Lexique STT absent : %s (catégorie ignorée)", path)
        return []
    return parse_lexicon_file(path.read_text(encoding="utf-8"), fallback_domain)


@lru_cache
def load_lexicon(directory: str = "") -> Lexicon:
    """Charge le lexique (caché). `directory` vide ⇒ dossier du package.

    Un fichier manquant donne une catégorie vide (warning) — jamais bloquant.
    """
    base = Path(directory) if directory else _ICI
    par_fichier = {nom: _lire(base / f"{nom}.txt", nom) for nom in _FICHIERS}
    return Lexicon(
        **{nom: tuple(e.term for e in par_fichier[nom]) for nom, _ in _CATEGORIES},
        entries=tuple(e for nom in _FICHIERS for e in par_fichier[nom]),
    )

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
