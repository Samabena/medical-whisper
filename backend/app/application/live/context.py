"""Contexte de dialogue injecté dans le LLM agent (fonction pure).

Construit, à chaque tour, un bloc texte décrivant l'état courant du formulaire pour que
l'agent conversationnel sache ce qui est déjà noté et ce qui manque — sans jamais le
réciter. Le texte est poussé aux sessions `ContextAwareSession` comme message système
GLISSANT (remplacé à chaque tour, jamais empilé).
"""

from __future__ import annotations

import re
import unicodedata

from app.domain.entities import FormDefinition, FormState
from app.domain.value_objects import Language

_PAS_LE_PATIENT = {"medecin", "doctor", "praticien", "prescripteur", "contact", "urgence"}


def _cle(texte: str) -> str:
    t = unicodedata.normalize("NFKD", texte.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def patient_address(form: FormDefinition, state: FormState, language: Language) -> str | None:
    """VOX-22.5 — Comment appeler le patient (« M. Kouassi », « Awa Koné »), d'après les champs
    déjà notés : nom, prénom et sexe repérés par leur nom ou leur libellé. None si inconnu."""
    nom = prenom = sexe = None
    for f in form.fields:
        fv = state.values.get(f.name)
        if fv is None or fv.valeur in (None, ""):
            continue
        mots = set(re.findall(r"[a-z]+", _cle(f"{f.name} {f.label}")))
        if mots & _PAS_LE_PATIENT:
            continue
        valeur = str(fv.valeur).strip()
        if mots & {"prenom", "prenoms", "first", "firstname", "given"}:
            prenom = prenom or valeur
        elif mots & {"nom", "name", "lastname", "surname"}:
            nom = nom or valeur
        elif mots & {"sexe", "sex", "genre", "gender"}:
            sexe = _cle(valeur)[:1]
    if not nom and not prenom:
        return None
    if nom and sexe in ("m", "h"):
        return f"M. {nom}" if language is Language.FR else f"Mr {nom}"
    if nom and sexe in ("f",):
        return f"Mme {nom}" if language is Language.FR else f"Ms {nom}"
    return " ".join(p for p in (prenom, nom) if p)


def build_dialogue_context(
    form: FormDefinition, state: FormState, language: Language
) -> str:
    texte = _etat_formulaire(form, state, language)
    appel = patient_address(form, state, language)
    if appel:
        if language is Language.FR:
            texte += (
                f"\nLe patient : {appel}. Parle de lui par son nom de temps en temps, "
                "comme un collègue qui suit le dossier, sans le répéter à chaque phrase."
            )
        else:
            texte += (
                f"\nThe patient: {appel}. Refer to them by name now and then, like a "
                "colleague following the case, without repeating it in every sentence."
            )
    return texte


def _etat_formulaire(form: FormDefinition, state: FormState, language: Language) -> str:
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
