"""VOX-22.2 — Fin de tour sémantique.

Le VAD coupe sur un silence (~0,9 s). Un médecin qui cherche ses mots (« le patient a… euh… »)
fait souvent des pauses plus longues au milieu d'une phrase : l'agent répondait alors à une
demi-phrase. Ici, un final dont le texte est visiblement inachevé (mot-outil, hésitation,
virgule ou points de suspension en fin) est RETENU quelques instants. Si le médecin reprend,
les deux morceaux sont fusionnés en un seul tour ; sinon le final part tel quel à l'échéance.
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
from typing import AsyncIterator, Callable

from app.application.ports.stt import SttFinal
from app.domain.value_objects import Language

_HESITATIONS = {"euh", "heu", "hum", "hmm", "bah", "ben", "mmh", "uh", "um", "er", "erm"}

# Mots qui ne terminent pas une phrase : articles, prépositions, conjonctions, auxiliaires…
_MOTS_OUTILS = {
    Language.FR: {
        "le", "la", "les", "l", "un", "une", "des", "du", "de", "d", "au", "aux", "à",
        "et", "ou", "mais", "donc", "car", "ni", "que", "qu", "qui", "dont",
        "pour", "par", "avec", "sans", "sous", "sur", "dans", "en", "chez", "vers", "entre",
        "son", "sa", "ses", "mon", "ma", "mes", "leur", "leurs", "ce", "cet", "cette",
        "a", "est", "sont", "ont", "était", "avait", "il", "elle", "ils", "elles", "on", "je",
        "très", "plus", "moins", "assez", "trop", "depuis", "comme", "parce", "puis",
    },
    Language.EN: {
        "the", "a", "an", "of", "to", "in", "on", "at", "for", "with", "by", "from",
        "and", "or", "but", "so", "because", "that", "which", "who",
        "is", "are", "was", "were", "has", "have", "had", "his", "her", "their", "my",
        "very", "more", "since",
    },
}

_FIN_SUSPENDUE = re.compile(r"(\.\.\.|…|,|;|:|-)\s*$")
_HESITATION_FINALE = re.compile(
    r"[\s,;.…]*\b(?:" + "|".join(sorted(_HESITATIONS)) + r")\b[\s,;.…]*$", re.IGNORECASE
)
_MOT = re.compile(r"[\wÀ-ÿ]+", re.UNICODE)


def is_unfinished(text: str, language: Language = Language.FR) -> bool:
    """Vrai si la phrase semble coupée au milieu (le médecin n'a pas fini)."""
    t = text.strip()
    if not t:
        return False
    if _FIN_SUSPENDUE.search(t):
        return True
    if t[-1] in ".?!":
        # Ponctuation finale ajoutée par le STT : on regarde quand même le dernier mot,
        # « Le patient a. » reste une phrase coupée.
        t = t[:-1]
    mots = _MOT.findall(t.lower())
    if not mots:
        return False
    dernier = mots[-1]
    outils = _MOTS_OUTILS.get(language, _MOTS_OUTILS[Language.FR])
    return dernier in _HESITATIONS or dernier in outils


def merge_finals(premier: SttFinal, suite: SttFinal) -> SttFinal:
    """Fusionne deux morceaux d'une même phrase (texte, mots et audio s'il y en a)."""
    debut = premier.text
    while True:  # « Le patient a, euh… » → « Le patient a »
        coupe = _HESITATION_FINALE.sub("", debut)
        if coupe == debut:
            break
        debut = coupe
    texte = f"{debut.rstrip(' .…,;')} {suite.text.lstrip()}".strip()
    champs: dict = {"text": texte, "words": [*premier.words, *suite.words]}
    if hasattr(premier, "audio") and hasattr(suite, "audio"):
        champs["audio"] = premier.audio + suite.audio  # type: ignore[attr-defined]
    return dataclasses.replace(suite, **champs)


async def hold_unfinished(
    events: AsyncIterator,
    *,
    hold_s: float,
    language: Language = Language.FR,
    active: Callable[[], bool] = lambda: True,
) -> AsyncIterator:
    """Relaie les événements STT en retenant jusqu'à `hold_s` un final inachevé.

    Les autres événements (partiels, endpoints) passent sans délai ; chacun repousse
    l'échéance, car il annonce que le médecin parle encore. `active()` faux (épellation)
    désactive la retenue."""
    it = events.__aiter__()
    suivant: asyncio.Future | None = None
    retenu: SttFinal | None = None
    try:
        while True:
            if suivant is None:
                suivant = asyncio.ensure_future(it.__anext__())
            if retenu is not None:
                fini, _ = await asyncio.wait({suivant}, timeout=hold_s)
                if not fini:  # pas de suite : la phrase part telle quelle
                    yield retenu
                    retenu = None
                    continue
            try:
                ev = await suivant
            except StopAsyncIteration:
                if retenu is not None:
                    yield retenu
                return
            suivant = None
            if isinstance(ev, SttFinal) and ev.text.strip():
                if retenu is not None:
                    ev = merge_finals(retenu, ev)
                    retenu = None
                if hold_s > 0 and active() and is_unfinished(ev.text, language):
                    retenu = ev
                    continue
            yield ev
    finally:
        if suivant is not None and not suivant.done():
            suivant.cancel()
