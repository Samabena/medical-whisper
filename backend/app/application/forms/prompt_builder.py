"""Construction du prompt et du schéma plat d'extraction depuis un FormDefinition.

Source unique (DRY) : la même `FormDefinition` produit le schéma JSON exposé au LLM et
les instructions d'extraction. La persona vocale (EPIC 4.2) réutilisera ces descriptions.
"""

from __future__ import annotations

from app.domain.entities import FormDefinition, FormField
from app.domain.value_objects import FieldType, Language

# FieldType → type de base JSON (tous les champs sont nullable : le LLM met null si absent).
_TYPE_JSON: dict[FieldType, str] = {
    FieldType.STRING: "string",
    FieldType.TEXT: "string",
    FieldType.DATE: "string",
    FieldType.INT: "integer",
    FieldType.NUMBER: "number",
    FieldType.BOOL: "boolean",
    FieldType.ENUM: "string",
}


def _description(field: FormField, langue: Language) -> str:
    desc = field.description or field.label
    if field.type is FieldType.DATE:
        desc += " (format AAAA-MM-JJ)" if langue is Language.FR else " (format YYYY-MM-DD)"
    if field.type is FieldType.ENUM:
        valeurs = ", ".join(field.enum_values)
        desc += (
            f" — valeurs autorisées : {valeurs}"
            if langue is Language.FR
            else f" — allowed values: {valeurs}"
        )
    return desc


def _langue(form: FormDefinition) -> Language:
    return form.langue or Language.FR


def build_flat_schema(form: FormDefinition) -> dict:
    """Schéma JSON (structured output) : un champ nullable par champ du formulaire."""
    langue = _langue(form)
    proprietes = {
        f.name: {"type": [_TYPE_JSON[f.type], "null"], "description": _description(f, langue)}
        for f in form.fields
    }
    return {"type": "object", "properties": proprietes}


def build_extraction_prompt(form: FormDefinition) -> str:
    """Instructions système pour le LLM d'extraction, dans la langue du formulaire."""
    langue = _langue(form)
    lignes = [f"- {f.name} : {_description(f, langue)}" for f in form.fields]
    champs = "\n".join(lignes)
    if langue is Language.FR:
        return (
            "Tu es un outil de transcription documentaire médicale utilisé par un soignant "
            "autorisé. Recopie fidèlement dans chaque champ l'information énoncée dans le texte "
            "(y compris nom et prénom du patient, données administratives normales). Pour chaque "
            "champ, reporte la valeur exactement telle qu'énoncée ; si l'information n'est PAS "
            "mentionnée, laisse le champ à null (n'invente rien).\n\nChamps :\n" + champs
        )
    return (
        "You are a medical documentation transcription tool used by an authorized clinician. "
        "Faithfully copy each stated piece of information into its field (including the patient's "
        "first and last name, which are normal administrative data). For each field, report the "
        "value exactly as stated; if the information is NOT mentioned, leave the field null "
        "(do not invent anything).\n\nFields:\n" + champs
    )


def build_hotwords(form: FormDefinition) -> list[str]:
    """Liste de hotwords (jargon médical) dérivée de la MÊME FormDefinition (DRY, FORM-4.2).

    Transmise à WhisperLive (`open(language, hotwords)`) pour biaiser la reconnaissance vers
    le vocabulaire du formulaire (labels de champs + valeurs d'énumération). Modifier un champ
    met donc à jour à la fois l'agent, le schéma d'extraction ET les hotwords, sans double saisie.

    On retient les **labels** (termes en langue naturelle) et les **valeurs d'enum** ; pas les
    `name` (identifiants snake_case sans intérêt pour le STT). Déduplication insensible à la
    casse en préservant l'ordre et la casse d'origine.
    """
    vus: set[str] = set()
    hotwords: list[str] = []
    for field_ in form.fields:
        candidats = [field_.label]
        if field_.type is FieldType.ENUM:
            candidats.extend(field_.enum_values)
        for terme in candidats:
            terme = (terme or "").strip()
            cle = terme.casefold()
            if terme and cle not in vus:
                vus.add(cle)
                hotwords.append(terme)
    return hotwords


CORRECTION_TYPES = ("contradiction", "format", "lexique")


def build_correction_schema(form: FormDefinition) -> dict:
    """Schéma JSON de la correction finale : liste de corrections sur les champs du formulaire."""
    return {
        "type": "object",
        "properties": {
            "corrections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "champ": {"type": "string", "enum": [f.name for f in form.fields]},
                        "ancienne": {"type": ["string", "number", "boolean", "null"]},
                        "nouvelle": {"type": ["string", "number", "boolean"]},
                        "type": {"type": "string", "enum": list(CORRECTION_TYPES)},
                        "raison": {"type": "string"},
                    },
                    "required": ["champ", "ancienne", "nouvelle", "type", "raison"],
                    "additionalProperties": False,
                },
            }
        },
        "required": ["corrections"],
        "additionalProperties": False,
    }


def build_correction_prompt(form: FormDefinition) -> str:
    """Consigne de la relecture finale (EPIC 15) : cohérence, formats, lexique — sans inventer."""
    langue = _langue(form)
    champs = "\n".join(f"- {f.name} : {_description(f, langue)}" for f in form.fields)
    if langue is Language.FR:
        return (
            "Tu relis la dictée complète d'un médecin et le formulaire rempli au fil de l'eau. "
            "Propose UNIQUEMENT les corrections nécessaires :\n"
            "- contradiction : la dictée donne plus loin une autre valeur (« pardon, 500 mg ») ; "
            "la nouvelle valeur doit être celle réellement énoncée ;\n"
            "- format : normaliser sans changer l'information (date en AAAA-MM-JJ, dose avec "
            "son unité, nombres en chiffres) ;\n"
            "- lexique : corriger l'orthographe d'un médicament, d'un diagnostic ou d'un terme "
            "médical connu.\n"
            "Ne modifie jamais une valeur que la dictée ne contredit pas. N'invente aucune "
            "valeur absente de la dictée. Pour chaque correction, donne le champ, l'ancienne "
            "valeur, la nouvelle, le type et une raison courte. Liste vide si tout est "
            "cohérent.\n\nChamps :\n" + champs
        )
    return (
        "You review a clinician's complete dictation and the form filled turn by turn. "
        "Propose ONLY the necessary corrections:\n"
        "- contradiction: the dictation later states another value; use the value actually "
        "stated;\n"
        "- format: normalize without changing the information (date as YYYY-MM-DD, dose with "
        "unit, numbers as digits);\n"
        "- lexique: fix the spelling of a known drug, diagnosis or medical term.\n"
        "Never change a value the dictation does not contradict. Never invent a value absent "
        "from the dictation. For each correction give the field, old value, new value, type "
        "and a short reason. Empty list if everything is consistent.\n\nFields:\n" + champs
    )


def build_transcription_prompt(form: FormDefinition, terms: list[str] | None = None) -> str:
    """Consigne de transcription pour un modèle qui ÉCOUTE l'audio (Qwen3-Omni, EPIC 13/14).

    Omni n'a pas de mécanisme de hotwords comme Whisper : le lexique (termes du formulaire
    puis lexique global, déjà fusionnés et bornés par l'appelant) devient une ligne de la
    consigne. Le modèle doit rendre UNIQUEMENT le texte entendu, sans commentaire.
    """
    langue = _langue(form)
    termes = terms if terms is not None else build_hotwords(form)
    liste = ", ".join(t for t in termes if t.strip())
    if langue is Language.FR:
        consigne = (
            "Transcris mot pour mot ce que dit la personne dans l'audio, en français. Rends "
            "uniquement le texte entendu, sans commentaire, sans traduction et sans corriger "
            "le locuteur. Écris les nombres en chiffres."
        )
        if liste:
            consigne += f" Orthographe à privilégier pour ces termes s'ils sont prononcés : {liste}."
        return consigne
    consigne = (
        "Transcribe verbatim what the person says in the audio. Return only the spoken text, "
        "with no comment, no translation and no correction. Write numbers as digits."
    )
    if liste:
        consigne += f" Preferred spelling for these terms if spoken: {liste}."
    return consigne


def build_spelling_transcription_prompt(language: Language) -> str:
    """Consigne « lettres seulement » pendant une épellation (LIVE-17.3).

    Le texte rendu est ensuite assemblé par `application/live/spelling.py` (déterministe) :
    le modèle ne doit surtout pas deviner le mot.
    """
    if language is Language.FR:
        return (
            "La personne épelle un mot lettre par lettre. Transcris uniquement ce qui est dit, "
            "lettre par lettre, séparé par des virgules, avec les indications telles quelles "
            "(« deux L », « accent aigu », « tiret », « apostrophe », « comme Anatole »). "
            "Ne reconstitue jamais le mot et n'ajoute rien."
        )
    return (
        "The person is spelling a word letter by letter. Transcribe only what is said, letter by "
        "letter, separated by commas, keeping cues as spoken (\"double L\", \"dash\", "
        "\"apostrophe\", \"as in\"). Never reconstruct the word and add nothing."
    )


def build_persona(form: FormDefinition) -> str:
    """Instructions de persona vocale (FORM-4.2), dérivées de la MÊME FormDefinition (DRY).

    Utilisée par l'agent live quand le compte n'a pas de persona propre : modifier un
    champ du formulaire change à la fois le schéma d'extraction ET la persona.
    """
    langue = _langue(form)
    requis = [f.label for f in form.fields if f.required]
    if langue is Language.FR:
        liste = ", ".join(requis) if requis else "(aucun champ obligatoire)"
        return (
            f"Tu es un assistant vocal médical qui aide un soignant à remplir le formulaire "
            f"« {form.titre} ». Parle français et conduis un échange naturel et bienveillant "
            f"pour recueillir les informations manquantes. Champs obligatoires : {liste}."
        )
    liste = ", ".join(requis) if requis else "(no required fields)"
    return (
        f"You are a medical voice assistant helping a clinician fill in the form "
        f"« {form.titre} ». Speak English and lead a natural, caring exchange to collect the "
        f"missing information. Required fields: {liste}."
    )
