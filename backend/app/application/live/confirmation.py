"""Détection de l'intention de validation vocale en phase récapitulatif (fonction pure).

Après le récapitulatif, l'agent demande « Est-ce que tout est correct ? » : les réponses
sont courtes et stéréotypées, un détecteur par mots-clés fr/en suffit — zéro latence,
fonctionne en dev sans LLM, entièrement testable. L'orchestrateur ne l'appelle QU'EN
phase récap, et seulement si l'extraction n'a produit aucun changement (une correction
« oui, mais le nom c'est Dupont » est traitée comme correction, jamais comme validation).

Règle : l'infirmation PRIME sur la confirmation en cas de co-occurrence
(« oui mais il y a une erreur » → infirme).
"""

from __future__ import annotations

import re
from typing import Literal

from app.domain.value_objects import Language

Intent = Literal["confirme", "infirme", "autre"]

# Mots isolés (comparés token par token, insensibles à la casse).
_FR_INFIRME = {
    "non", "pas", "corrige", "corriger", "corrigez", "change", "changer", "changez",
    "modifie", "modifier", "modifiez", "rectifie", "rectifier", "rectifiez",
    "erreur", "erreurs", "faux", "fausse", "incorrect", "incorrecte",
    "attends", "attendez", "plutôt", "trompé", "trompe", "trompée", "reprends", "reprenez",
}
_FR_CONFIRME = {
    "oui", "ouais", "parfait", "parfaite", "valide", "valider", "validez", "validé",
    "exact", "exacte", "confirme", "confirmé", "termine", "terminer", "terminez", "terminé",
    "nickel", "impeccable", "ok", "d'accord",
}
# Expressions multi-mots (cherchées dans le texte normalisé).
_FR_CONFIRME_PHRASES = (
    "c'est bon", "c'est correct", "c'est exact", "c'est ça", "c'est ca", "c'est juste",
    "tout est bon", "tout est correct", "très bien", "je confirme", "on valide",
    "tu peux valider", "vous pouvez valider", "c'est tout bon",
)

_EN_INFIRME = {
    "no", "not", "wrong", "incorrect", "change", "fix", "mistake", "error",
    "wait", "actually", "correct-that", "redo",
}
_EN_CONFIRME = {
    "yes", "yeah", "yep", "correct", "confirm", "confirmed", "done", "perfect",
    "ok", "okay", "exactly", "right", "good", "fine", "validate",
}
_EN_CONFIRME_PHRASES = (
    "that's right", "that's correct", "that's it", "all good", "looks good",
    "sounds good", "it's correct", "we're done", "you can validate", "go ahead",
)


def _normaliser(text: str) -> str:
    t = text.casefold().replace("’", "'")  # apostrophe typographique → droite
    return re.sub(r"\s+", " ", t).strip()


_OUI = re.compile(r"^\W*(oui|ouais|yes|yeah|yep|exact|exactement|c'est (ça|ca|bon|correct|exact|juste)|that's (right|correct))\b")
_NON = re.compile(r"^\W*(non|no|nope)\b")
_RESERVE = re.compile(r"\b(mais|sauf|but|except)\b")


def detect_value_answer(text: str, language: Language) -> Intent:
    """Réponse à « J'ai noté …, c'est bien ça ? » posée PENDANT la dictée.

    Le médecin peut enchaîner : « oui, et ce n'est pas urgent » confirme malgré le « pas »,
    et « il vient pour une toux, ce n'est pas urgent » ne répond pas à la question. Le début
    de la phrase prime donc ; les mots-clés ne servent que pour une réponse courte."""
    t = _normaliser(text)
    if _NON.search(t):
        return "infirme"
    if _OUI.search(t):  # « oui, mais avec un G » : le nom est à corriger
        return "infirme" if _RESERVE.search(t) else "confirme"
    return detect_intent(text, language) if len(t.split()) <= 5 else "autre"


def detect_intent(text: str, language: Language) -> Intent:
    """Classe une réplique utilisateur en phase récap : confirme / infirme / autre."""
    t = _normaliser(text)
    if not t:
        return "autre"
    if language is Language.FR:
        infirme, confirme, phrases = _FR_INFIRME, _FR_CONFIRME, _FR_CONFIRME_PHRASES
    else:
        infirme, confirme, phrases = _EN_INFIRME, _EN_CONFIRME, _EN_CONFIRME_PHRASES
    tokens = re.findall(r"[a-zà-ÿ']+", t)
    if any(tok in infirme for tok in tokens):
        return "infirme"
    if any(tok in confirme for tok in tokens):
        return "confirme"
    if any(p in t for p in phrases):
        return "confirme"
    return "autre"
