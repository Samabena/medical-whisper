"""Récapitulatif vocal déterministe du formulaire (fonctions pures).

Le récapitulatif n'est PAS généré par le LLM : dans un contexte médical, les valeurs
lues doivent être exactement celles extraites (aucune paraphrase, omission ni
hallucination), avec une latence nulle et un rendu testable. Le naturel vient de
variantes d'amorce, choisies par un index fourni par l'orchestrateur (déterministe).
Les textes sont destinés au TTS : ponctuation simple, pas de symboles.
"""

from __future__ import annotations

from typing import Sequence

from app.domain.entities import FieldCorrection, FieldValue, FormDefinition, FormState
from app.domain.value_objects import Language

_AMORCES_FR = (
    "Parfait, je pense avoir tout noté. Je récapitule : {items}. "
    "Est-ce que tout est correct, ou faut-il corriger quelque chose ?",
    "Très bien, on a fait le tour. Voici ce que j'ai noté : {items}. "
    "Tout est bon pour vous, ou vous voulez modifier quelque chose ?",
    "D'accord, je relis ce que j'ai retenu : {items}. "
    "Je peux valider, ou il y a une correction à faire ?",
)
_AMORCES_EN = (
    "Great, I think I have everything. Let me recap: {items}. "
    "Is everything correct, or should I change something?",
    "Alright, we've covered it all. Here is what I noted: {items}. "
    "Does that all sound right, or would you like to change something?",
    "Okay, let me read back what I have: {items}. "
    "Shall I validate, or is there a correction to make?",
)


def _formater_valeur(valeur: object, language: Language) -> str:
    if isinstance(valeur, bool):
        if language is Language.FR:
            return "oui" if valeur else "non"
        return "yes" if valeur else "no"
    if isinstance(valeur, (list, tuple)):
        return ", ".join(str(v) for v in valeur)
    return str(valeur)


def _items(form: FormDefinition, values: dict[str, FieldValue], language: Language) -> str:
    """« label, valeur » des champs remplis, dans l'ordre du formulaire (lecture TTS)."""
    parts: list[str] = []
    for field_ in form.fields:
        fv = values.get(field_.name)
        if fv is None or fv.valeur is None:
            continue
        parts.append(f"{field_.label}, {_formater_valeur(fv.valeur, language)}")
    return " ; ".join(parts)


def build_corrections_notice(
    corrections: Sequence[FieldCorrection], form: FormDefinition, language: Language
) -> str:
    """Annonce des corrections de la relecture finale (LIVE-15.4), avant le récapitulatif.

    « J'ai corrigé la dose : 500 mg au lieu de 50 mg. » — une phrase par correction.
    """
    labels = {f.name: f.label for f in form.fields}
    phrases: list[str] = []
    for c in corrections:
        label = labels.get(c.champ, c.champ)
        nouvelle = _formater_valeur(c.nouvelle, language)
        if c.ancienne is None:
            phrases.append(
                f"J'ai complété {label} : {nouvelle}."
                if language is Language.FR
                else f"I filled in {label}: {nouvelle}."
            )
            continue
        ancienne = _formater_valeur(c.ancienne, language)
        phrases.append(
            f"J'ai corrigé {label} : {nouvelle} au lieu de {ancienne}."
            if language is Language.FR
            else f"I corrected {label}: {nouvelle} instead of {ancienne}."
        )
    return " ".join(phrases)


def build_recap(
    form: FormDefinition,
    state: FormState,
    language: Language,
    *,
    variant: int = 0,
    corrections: Sequence[FieldCorrection] = (),
    alerts_notice: str = "",
) -> str:
    """Récapitulatif complet + demande de confirmation, prêt à être prononcé.

    Les corrections de la relecture finale sont annoncées en tête : le médecin valide
    la version corrigée en connaissance de cause.
    """
    amorces = _AMORCES_FR if language is Language.FR else _AMORCES_EN
    recap = amorces[variant % len(amorces)].format(items=_items(form, state.values, language))
    notice = build_corrections_notice(corrections, form, language)
    texte = f"{notice} {recap}" if notice else recap
    if not alerts_notice:
        return texte
    # Alertes de cohérence (INNO-19.3) : juste avant la demande de confirmation.
    items, sep, question = texte.rpartition(". ")
    return f"{items}. {alerts_notice} {question}" if sep else f"{texte} {alerts_notice}"


def build_correction_ack(
    changed: dict[str, FieldValue],
    form: FormDefinition,
    language: Language,
    before: dict[str, FieldValue] | None = None,
) -> str:
    """Accusé de correction : relit uniquement les champs modifiés puis re-demande.

    Avec `before`, l'ancienne valeur est rappelée (PROD-23.4) : « Température, 39 au lieu
    de 38 ». Le médecin entend ce qui a changé, sans relire tout le récapitulatif."""
    items = _items(form, changed, language)
    if before:
        parts: list[str] = []
        lien = "au lieu de" if language is Language.FR else "instead of"
        for field_ in form.fields:
            fv = changed.get(field_.name)
            if fv is None or fv.valeur is None:
                continue
            texte = f"{field_.label}, {_formater_valeur(fv.valeur, language)}"
            ancien = before.get(field_.name)
            if ancien is not None and ancien.valeur is not None and ancien.valeur != fv.valeur:
                texte += f" {lien} {_formater_valeur(ancien.valeur, language)}"
            parts.append(texte)
        items = " ; ".join(parts)
    if language is Language.FR:
        return f"C'est corrigé : {items}. Est-ce que tout est bon maintenant ?"
    return f"Got it, I updated: {items}. Is everything good now?"


def build_clarification_request(language: Language) -> str:
    """Réponse quand l'utilisateur infirme sans donner la nouvelle valeur."""
    if language is Language.FR:
        return "D'accord, dites-moi ce qu'il faut corriger."
    return "Alright, tell me what needs to be corrected."


def build_correction_wait(language: Language) -> str:
    """Phrase d'attente pendant la relecture finale de la dictée (LIVE-15.2)."""
    if language is Language.FR:
        return "Je relis l'ensemble de la dictée, un instant."
    return "Let me read through the whole dictation, one moment."


def build_service_unavailable(language: Language) -> str:
    """Message de secours parlé quand le LLM (GPU) ne répond plus (LIVE-12.5)."""
    if language is Language.FR:
        return (
            "Désolé, le service est momentanément indisponible. Je dois interrompre la "
            "session ; les informations déjà notées sont conservées."
        )
    return (
        "Sorry, the service is temporarily unavailable. I have to stop the session; "
        "the information already noted has been kept."
    )


def build_turn_limit_notice(language: Language, *, complete: bool) -> str:
    """Annonce parlée d'une clôture automatique sur plafond de tours (jamais muette).

    `complete` : formulaire rempli mais récapitulatif jamais validé (« non_valide ») ;
    sinon la collecte n'a pas abouti (« incomplet »).
    """
    if language is Language.FR:
        if complete:
            return (
                "Je n'arrive pas à obtenir votre validation, j'arrête la session. "
                "Le formulaire est enregistré, mais non validé : vérifiez-le à l'écran."
            )
        return (
            "Nous avons atteint la limite d'échanges pour cette session, j'arrête ici. "
            "Les informations déjà notées sont conservées."
        )
    if complete:
        return (
            "I can't get your validation, so I'm stopping the session. "
            "The form is saved but not validated: please check it on screen."
        )
    return (
        "We have reached the exchange limit for this session, so I'm stopping here. "
        "The information already noted has been kept."
    )


def build_confirmation_reprompt(language: Language) -> str:
    """Relance douce quand la réplique n'est ni une validation, ni une correction."""
    if language is Language.FR:
        return (
            "Est-ce que le formulaire est bon pour vous ? "
            "Dites oui pour valider, ou indiquez ce qu'il faut corriger."
        )
    return "Is the form good for you? Say yes to validate, or tell me what to correct."
