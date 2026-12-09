"""Assemblage déterministe d'un mot épelé (LIVE-17.2) — aucun appel LLM.

Comprend ce qu'un médecin dit en épelant, tel que le STT le transcrit :
- noms des lettres (« ka », « elle », « esse », « i grec », « double vé », « zède ») ;
- multiplicateurs (« deux L », « double S », « deux fois T », « 2 N ») ;
- accents (« e accent aigu », « accent grave », « circonflexe », « tréma », « c cédille ») ;
- ponctuation (« tiret » / « trait d'union », « apostrophe », « espace ») ;
- alphabet de référence (« comme Anatole » → A ; « K comme Kilo » → K, le mot confirme).
Les mots de liaison (« ça s'écrit », « puis », « lettre ») sont ignorés ; le reste est signalé
dans `unknown` pour que l'appelant redemande plutôt que d'inventer.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from app.domain.value_objects import Language


@dataclass(frozen=True)
class SpellingResult:
    word: str
    letters: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.word) and not self.unknown


def _sans_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn"
    )


_NOMS_FR: dict[str, str] = {}
for _lettre, _noms in {
    "a": "a ah ha", "b": "b be bé", "c": "c ce cé ces ses", "d": "d de dé des",
    "e": "e eu euh", "é": "é et", "f": "f ef effe èf", "g": "g ge gé", "h": "h ache hache ach",
    "i": "i hi", "j": "j ji gi jie", "k": "k ka", "l": "l el elle èle aile ell",
    "m": "m em emme aime", "n": "n en enne ène haine", "o": "o oh eau au", "p": "p pe pé",
    "q": "q qu ku cu", "r": "r er erre ère air aire", "s": "s es esse", "t": "t te té thé",
    "u": "u hu", "v": "v ve vé", "w": "w", "x": "x ixe iks ix", "y": "y igrec",
    "z": "z zed zède zede",
}.items():
    for _nom in _noms.split():
        _NOMS_FR.setdefault(_nom, _lettre)

_NOMS_EN: dict[str, str] = {c: c for c in "abcdefghijklmnopqrstuvwxyz"} | {
    "bee": "b", "see": "c", "dee": "d", "ef": "f", "gee": "g", "aitch": "h", "jay": "j",
    "kay": "k", "el": "l", "em": "m", "en": "n", "pee": "p", "cue": "q", "ar": "r",
    "es": "s", "tee": "t", "you": "u", "vee": "v", "ex": "x", "why": "y", "zed": "z", "zee": "z",
}

_MULT = {"deux": 2, "double": 2, "2": 2, "trois": 3, "triple": 3, "3": 3, "two": 2, "three": 3}
_LIAISON_FR = {
    "ca", "s'ecrit", "secrit", "c'est", "cest", "puis", "ensuite", "lettre", "la", "le",
    "alors", "donc", "voila", "fois", "majuscule", "minuscule", "avec", "un", "une", "suivi",
    "de", "par", "s'il", "vous", "plait", "je", "epelle", "vais", "epeler",
}
_LIAISON_EN = {"then", "letter", "capital", "is", "it's", "spelled", "and", "times", "a", "an"}

# Accents : base → lettre accentuée.
_ACCENTS = {
    "<aigu>": {"e": "é"},
    "<grave>": {"e": "è", "a": "à", "u": "ù"},
    "<circ>": {"a": "â", "e": "ê", "i": "î", "o": "ô", "u": "û"},
    "<trema>": {"e": "ë", "i": "ï", "u": "ü"},
    "<cedille>": {"c": "ç"},
}
_SYMBOLES = {"<tiret>": "-", "tiret": "-", "apostrophe": "'", "espace": " ",
             "dash": "-", "hyphen": "-", "space": " "}

# Expressions de plusieurs mots, remplacées avant le découpage (ordre : plus longues d'abord).
_PHRASES = [
    (r"trait d'?union", " <tiret> "), (r"accent aigu|aigu", " <aigu> "),
    (r"accent grave|grave", " <grave> "), (r"accent circonflexe|circonflexe", " <circ> "),
    (r"trema|tréma", " <trema> "), (r"cedille|cédille", " <cedille> "),
    (r"i grec", " y "), (r"double (?:ve|vé|v|u|you)\b", " w "), (r"deux fois", " deux "),
    (r"as in", " comme "), (r"for", " comme "),
]


def assemble_spelling(text: str, language: Language = Language.FR) -> SpellingResult:
    """« K, O, U, A, deux S, I » → « kouassi » ; « e accent aigu » → « é »."""
    noms = _NOMS_EN if language is Language.EN else _NOMS_FR
    liaison = _LIAISON_EN if language is Language.EN else _LIAISON_FR
    t = " " + text.lower().replace("’", "'") + " "
    for motif, rempl in _PHRASES:
        t = re.sub(rf"(?<![\w']){motif}(?![\w'])", rempl, t)
    jetons = [j for j in re.split(r"[\s,;.:!?/()\"«»]+|(?<=\w)-(?=\w)", t) if j]

    lettres: list[str] = []
    inconnus: list[str] = []
    mult = 1
    derniere_etait_lettre = False
    i = 0
    while i < len(jetons):
        jeton = jetons[i]
        cle = jeton if (jeton in noms or len(jeton) == 1) else _sans_accents(jeton)
        if jeton == "comme":
            mot = jetons[i + 1] if i + 1 < len(jetons) else ""
            i += 2
            if not derniere_etait_lettre and mot:  # « comme Anatole » seul → A
                lettres.extend([_sans_accents(mot[0]).lower()] * mult)
                mult = 1
            derniere_etait_lettre = False  # « K comme Kilo » : le mot ne fait que confirmer
            continue
        if jeton in _MULT:
            mult = _MULT[jeton]
        elif jeton in _ACCENTS:
            if lettres:
                base = _sans_accents(lettres[-1])
                lettres[-1] = _ACCENTS[jeton].get(base, lettres[-1])
        elif jeton in _SYMBOLES:
            lettres.append(_SYMBOLES[jeton])
            derniere_etait_lettre = False
            i += 1
            continue
        elif jeton in noms or cle in noms:
            lettres.extend([noms.get(jeton) or noms[cle]] * mult)
            mult = 1
            derniere_etait_lettre = True
            i += 1
            continue
        elif len(jeton) == 1 and jeton.isalpha():  # lettre accentuée dite telle quelle (« è »)
            lettres.extend([jeton] * mult)
            mult = 1
            derniere_etait_lettre = True
            i += 1
            continue
        elif cle in liaison or jeton in liaison:
            pass
        else:
            inconnus.append(jeton)
        derniere_etait_lettre = derniere_etait_lettre and jeton in _ACCENTS
        i += 1
    return SpellingResult("".join(lettres).strip(), lettres, inconnus)


_NOM_LETTRE_LECTURE_FR = {
    "é": "E accent aigu", "è": "E accent grave", "ê": "E accent circonflexe",
    "ë": "E tréma", "à": "A accent grave", "â": "A accent circonflexe", "î": "I circonflexe",
    "ï": "I tréma", "ô": "O circonflexe", "ù": "U accent grave", "û": "U circonflexe",
    "ü": "U tréma", "ç": "C cédille", "-": "tiret", "'": "apostrophe", " ": "espace",
}


def spell_out(word: str, language: Language = Language.FR) -> str:
    """Relecture lettre par lettre : « Kouassi » → « K, O, U, A, deux S, I »."""
    groupes: list[tuple[str, int]] = []
    for c in word.lower():
        if groupes and groupes[-1][0] == c and c.isalpha():
            groupes[-1] = (c, groupes[-1][1] + 1)
        else:
            groupes.append((c, 1))
    deux, trois = ("double", "triple") if language is Language.EN else ("deux", "trois")
    lecture = {"-": "dash", "'": "apostrophe", " ": "space"} if language is Language.EN else (
        _NOM_LETTRE_LECTURE_FR
    )
    morceaux = []
    for c, n in groupes:
        nom = lecture.get(c, c.upper())
        morceaux.append(nom if n == 1 else f"{deux if n == 2 else trois} {nom}")
    return ", ".join(morceaux)
