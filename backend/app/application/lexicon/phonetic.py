"""Recherche phonétique dans le lexique (LEX-18.2) — déterministe, sans LLM.

Le STT écrit ce qu'il entend : « Kwasi » pour Kouassi, « amoxyciline » pour amoxicilline,
« Wattara » pour Ouattara. On compare donc des CLÉS PHONÉTIQUES françaises (règles dans
l'esprit de Phonex / Soundex FR : graphies d'un même son ramenées à un symbole, lettres
muettes retirées) avec une distance d'édition, complétée par une similarité orthographique.

- score ≥ `threshold` : proposition « Vous voulez dire amoxicilline ? » ;
- aucun terme assez proche : l'appelant se replie sur l'épellation (LIVE-17.3).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Sequence

from app.domain.value_objects import Language, LexiconEntry

DEFAULT_THRESHOLD = 0.78

# Règles appliquées dans l'ordre sur un mot minuscule sans accents (sauf repères posés avant).
# Symboles : A = an/en, O = on, I = in/ain/un, U = ou/w, S = ch, E = é/è/ai/ei.
_REGLES: tuple[tuple[str, str], ...] = (
    (r"ph", "f"), (r"th", "t"), (r"rh", "r"), (r"sch|sh|ch", "S"),
    (r"gn", "ny"), (r"qu|q|ck|k", "k"),
    (r"c(?=[eiyEé])", "s"), (r"c", "k"),
    (r"gu(?=[eiy])", "g"), (r"g(?=[eiy])", "j"),
    (r"x", "ks"), (r"ç", "s"),
    (r"eau|au", "o"),
    (r"ou|w|oo", "U"),
    (r"(ai|ei|é|è|ê|et$|er$|ez$)", "E"),
    (r"(ain|ein|in|im|yn|ym|un|um)(?![aeiouyUE])", "I"),
    (r"(an|am|en|em)(?![aeiouyUE])", "A"),
    (r"(on|om)(?![aeiouyUE])", "O"),
    (r"y", "i"),
    (r"z", "s"),  # s / z : même famille (« métronidasol », « Kwasi »)
    (r"h", ""),
)
_MUETTES_FINALES = re.compile(r"(?<=.)(e|es|s|t|ts|d|ds|x|p)$")


def _sans_accents_sauf_e(mot: str) -> str:
    """Retire les accents mais garde « é/è/ê » (le son E) ; ï, ë, ü, â… → lettre simple."""
    garde = {"é", "è", "ê"}
    out = []
    for c in mot:
        if c in garde:
            out.append(c)
            continue
        base = "".join(x for x in unicodedata.normalize("NFD", c) if unicodedata.category(x) != "Mn")
        out.append(base)
    return "".join(out)


def normalize(text: str) -> str:
    """Forme de comparaison exacte : minuscules, sans accents ni ponctuation ni espaces."""
    t = unicodedata.normalize("NFD", text.casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]", "", t)


def phonetic_key(text: str) -> str:
    """Clé phonétique française d'un mot ou d'une expression (« Kouassi » → « kUazi »)."""
    morceaux = []
    for mot in re.split(r"[\s\-'’]+", text.casefold()):
        mot = re.sub(r"[^a-zàâäéèêëîïôöùûüç]", "", _sans_accents_sauf_e(mot))
        if not mot:
            continue
        mot = _MUETTES_FINALES.sub("", mot) if len(mot) > 3 else mot
        for motif, rempl in _REGLES:
            mot = re.sub(motif, rempl, mot)
        mot = re.sub(r"(.)\1+", r"\1", mot)  # lettres doublées : un seul son
        morceaux.append(mot)
    return "".join(morceaux)  # « amoxi siline » et « amoxicilline » se rejoignent


def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        a, b = b, a
    precedente = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        courante = [i]
        for j, cb in enumerate(b, 1):
            courante.append(min(precedente[j] + 1, courante[j - 1] + 1, precedente[j - 1] + (ca != cb)))
        precedente = courante
    return precedente[-1]


def similarity(a: str, b: str) -> float:
    """0..1 : 60 % proximité des clés phonétiques, 40 % proximité orthographique."""
    ka, kb = phonetic_key(a), phonetic_key(b)
    if not ka or not kb:
        return 0.0
    phon = 1 - _levenshtein(ka, kb) / max(len(ka), len(kb))
    ortho = SequenceMatcher(None, normalize(a), normalize(b)).ratio()
    return round(0.6 * phon + 0.4 * ortho, 4)


@dataclass(frozen=True)
class PhoneticMatch:
    entry: LexiconEntry
    score: float
    exact: bool = False

    @property
    def term(self) -> str:
        return self.entry.term


class PhoneticIndex:
    """Index du lexique : clés précalculées, recherche restreinte aux domaines d'un champ."""

    def __init__(self, entries: Iterable[LexiconEntry], threshold: float = DEFAULT_THRESHOLD) -> None:
        self.threshold = threshold
        self._entries: list[tuple[LexiconEntry, str, str]] = []
        vus: set[tuple[str, str]] = set()
        for e in entries:
            cle = (e.domain, normalize(e.term))
            if cle[1] and cle not in vus:  # un terme présent dans deux fichiers d'un domaine
                vus.add(cle)
                self._entries.append((e, cle[1], phonetic_key(e.term)))

    def with_extra(self, entries: Iterable[LexiconEntry]) -> "PhoneticIndex":
        """Copie enrichie (lexique propre au médecin) ; l'index partagé n'est pas modifié."""
        copie = PhoneticIndex([], self.threshold)
        copie._entries = list(self._entries)
        deja = {(e.domain, norm) for e, norm, _ in copie._entries}
        for e in entries:
            cle = (e.domain, normalize(e.term))
            if cle[1] and cle not in deja:
                deja.add(cle)
                copie._entries.append((e, cle[1], phonetic_key(e.term)))
        return copie

    def __len__(self) -> int:
        return len(self._entries)

    def search(
        self, word: str, domains: Sequence[str] | None = None, limit: int = 3
    ) -> list[PhoneticMatch]:
        """Meilleurs termes pour `word` (exact d'abord), dans `domains` si donné."""
        cible = normalize(word)
        if not cible:
            return []
        resultats: list[PhoneticMatch] = []
        deja: set[str] = set()  # même terme dans deux domaines (cim10 et pathologies)
        for e, norm, _ in self._entries:
            if domains is not None and e.domain not in domains:
                continue
            if norm == cible:
                return [PhoneticMatch(e, 1.0, exact=True)]
            if norm in deja:
                continue
            deja.add(norm)
            resultats.append(PhoneticMatch(e, similarity(word, e.term)))
        resultats.sort(key=lambda m: (-m.score, len(m.term)))
        return resultats[:limit]

    def knows_all_words(self, text: str, domains: Sequence[str] | None = None) -> bool:
        """Vrai si chaque mot est un terme du lexique (« Kouassi Yao » : deux noms connus)."""
        connus = {n for e, n, _ in self._entries if domains is None or e.domain in domains}
        mots = text.split()
        return bool(mots) and all(normalize(m) in connus for m in mots)

    def suggest(self, word: str, domains: Sequence[str] | None = None) -> PhoneticMatch | None:
        """Le terme à proposer, ou None si rien n'est assez proche (→ épellation)."""
        meilleurs = self.search(word, domains, limit=2)
        if not meilleurs:
            return None
        top = meilleurs[0]
        if top.exact:
            return top
        if top.score < self.threshold:
            return None
        if len(meilleurs) > 1 and meilleurs[1].score >= top.score - 0.01 and (
            normalize(meilleurs[1].term) != normalize(top.term)
        ):
            return None  # deux candidats ex æquo : on ne devine pas, on fait épeler
        return top


def build_proposal(term: str, language: Language) -> str:
    if language is Language.EN:
        return f"Did you mean {term}?"
    return f"Vous voulez dire « {term} » ?"
