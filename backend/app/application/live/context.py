"""Contexte de dialogue injecté dans le LLM agent (fonction pure).

Construit, à chaque tour, un bloc texte décrivant l'état courant du formulaire pour que
l'agent conversationnel sache ce qui est déjà noté et ce qui manque — sans jamais le
réciter. Le texte est poussé aux sessions `ContextAwareSession` comme message système
GLISSANT (remplacé à chaque tour, jamais empilé).
"""

from __future__ import annotations

from app.domain.entities import FormDefinition, FormState
from app.domain.value_objects import Language


def build_dialogue_context(
    form: FormDefinition, state: FormState, language: Language
) -> str:
    lignes: list[str] = []
    manquants: list[str] = []
    for field_ in form.fields:
        fv = state.values.get(field_.name)
        rempli = fv is not None and fv.valeur is not None
        if language is Language.FR:
            etat = f"{fv.valeur}" if rempli else "manquant"
        else:
            etat = f"{fv.valeur}" if rempli else "missing"
        lignes.append(f"- {field_.label} : {etat}")
        if not rempli and field_.required:
            manquants.append(field_.label)

    etat_champs = "\n".join(lignes)
    if language is Language.FR:
        tete = (
            "État du formulaire (note interne, ne le récite jamais et n'y fais pas "
            "référence explicitement) :\n" + etat_champs
        )
        if manquants:
            return (
                tete
                + "\nIl manque encore : "
                + ", ".join(manquants)
                + ". Oriente naturellement la conversation vers ces informations, "
                "sans redemander ce qui est déjà noté."
            )
        return (
            tete
            + "\nToutes les informations requises sont notées. Le récapitulatif et la "
            "clôture sont gérés par le système : n'annonce pas la fin toi-même ; "
            "demande simplement s'il y a autre chose à préciser."
        )
    tete = (
        "Form state (internal note, never recite it or refer to it explicitly):\n"
        + etat_champs
    )
    if manquants:
        return (
            tete
            + "\nStill missing: "
            + ", ".join(manquants)
            + ". Naturally steer the conversation towards this information, "
            "without asking again for what is already noted."
        )
    return (
        tete
        + "\nAll required information is noted. The recap and closing are handled by "
        "the system: do not announce the end yourself; simply ask whether there is "
        "anything else to add."
    )
