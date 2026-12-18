"""Construction du prompt et du schéma plat d'extraction depuis un FormDefinition.

Source unique (DRY) : la même `FormDefinition` produit le schéma JSON exposé au LLM et
les instructions d'extraction. La persona vocale (EPIC 4.2) réutilisera ces descriptions.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Sequence

from app.domain.entities import FormDefinition, FormField
from app.domain.value_objects import FieldType, Language, LexiconEntry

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


# --- Lexique dans la consigne (LEX-18.1) ------------------------------------------------
DEFAULT_TERMS_BUDGET_TOKENS = 600

# Domaines du lexique utiles à un champ, d'après son nom, son label et sa description.
_DOMAINES_PAR_MOT: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\b(nom|prenom|patronyme|name)", ("noms",)),
    (r"\b(medicament|traitement|molecule|prescription|ordonnance|posologie|drug|medication)",
     ("medicaments", "abreviations")),
    (r"\b(diagnostic|pathologie|maladie|antecedent|affection|diagnosis|motif)",
     ("cim10", "pathologies", "abreviations")),
    (r"\b(examen|acte|bilan|analyse|imagerie|biologie|exam|test)", ("actes", "abreviations")),
    (r"\b(constante|tension|observation|note|clinique|synthese|compte)", ("abreviations",)),
)


def estimate_tokens(text: str) -> int:
    """Estimation prudente du nombre de tokens (≈ 3 caractères par token en français)."""
    return -(-len(text) // 3)


def relevant_domains(form: FormDefinition) -> list[str]:
    """Domaines du lexique concernés par les champs du formulaire, par ordre d'apparition."""
    domaines: list[str] = []
    for f in form.fields:
        domaines.extend(d for d in field_domains(f) if d not in domaines)
    return domaines


def field_domains(f: FormField) -> list[str]:
    """Domaines du lexique d'un champ (« Traitement » → médicaments, abréviations)."""
    texte = unicodedata.normalize("NFD", f"{f.name} {f.label} {f.description}".lower())
    texte = "".join(c for c in texte if unicodedata.category(c) != "Mn").replace("_", " ")
    domaines: list[str] = []
    for motif, doms in _DOMAINES_PAR_MOT:
        if re.search(motif, texte):
            domaines.extend(d for d in doms if d not in domaines)
    return domaines


def select_lexicon_terms(
    form: FormDefinition,
    entries: Sequence[LexiconEntry],
    budget_tokens: int = DEFAULT_TERMS_BUDGET_TOKENS,
) -> list[str]:
    """Termes à injecter dans la consigne, bornés à `budget_tokens`.

    Vocabulaire du formulaire d'abord, puis seulement les domaines du lexique que ses champs
    concernent, à tour de rôle (tête de fichier = plus fréquent). Le reste du lexique, quelle
    que soit sa taille, n'entre jamais dans la consigne.
    """
    choisis: list[str] = []
    vus: set[str] = set()
    cout = 0

    def ajouter(terme: str) -> bool:
        nonlocal cout
        cle = terme.strip().casefold()
        if not cle or cle in vus:
            return True
        prix = estimate_tokens(terme + ", ")
        if cout + prix > budget_tokens:
            return False
        vus.add(cle)
        choisis.append(terme.strip())
        cout += prix
        return True

    for terme in build_hotwords(form):
        if not ajouter(terme):
            return choisis
    files = [[e.term for e in entries if e.domain == d] for d in relevant_domains(form)]
    rang = 0
    while any(rang < len(f) for f in files):
        for f in files:
            if rang < len(f) and not ajouter(f[rang]):
                return choisis
        rang += 1
    return choisis


def build_transcription_prompt(
    form: FormDefinition,
    terms: list[str] | None = None,
    *,
    entries: Sequence[LexiconEntry] | None = None,
    budget_tokens: int | None = None,
) -> str:
    """Consigne de transcription pour un modèle qui ÉCOUTE l'audio (Qwen3-Omni, EPIC 13/14).

    Omni n'a pas de mécanisme de hotwords comme Whisper : le lexique devient une ligne de la
    consigne. Avec `entries` (lexique structuré), seuls les termes du formulaire en cours et
    des domaines qu'il concerne sont retenus, et la consigne entière tient dans
    `budget_tokens` (LEX-18.1). Le modèle doit rendre UNIQUEMENT le texte entendu.
    """
    langue = _langue(form)
    if entries is not None:
        budget = budget_tokens or (DEFAULT_TERMS_BUDGET_TOKENS + 150)
        socle = estimate_tokens(build_transcription_prompt(form, []) + " … : .")
        termes = select_lexicon_terms(form, entries, max(0, budget - socle - 30))
    else:
        termes = terms if terms is not None else build_hotwords(form)
    return build_transcription_instruction(langue, termes)


def build_transcription_instruction(langue: Language, termes: Sequence[str]) -> str:
    """Consigne de transcription à partir de la langue et d'une liste de termes déjà choisie.

    Utilisée telle quelle par l'agent Omni (VOX-14.5), qui reçoit les termes du formulaire
    (hotwords) sans le formulaire lui-même."""
    liste = ", ".join(t for t in termes if t.strip())
    if langue is Language.FR:
        consigne = (
            "Transcris mot pour mot ce que dit la personne dans l'audio, en français. Rends "
            "uniquement le texte entendu, sans commentaire, sans traduction et sans corriger "
            "le locuteur. Écris les nombres en chiffres. Si l'audio ne contient aucune parole "
            "intelligible (silence, bruit, souffle, voix lointaine), rends un texte vide : "
            "n'invente jamais."
        )
        if liste:
            consigne += f" Orthographe à privilégier pour ces termes s'ils sont prononcés : {liste}."
        return consigne
    consigne = (
        "Transcribe verbatim what the person says in the audio. Return only the spoken text, "
        "with no comment, no translation and no correction. Write numbers as digits. If the "
        "audio holds no intelligible speech (silence, noise, breath, distant voice), return "
        "empty text: never invent."
    )
    if liste:
        consigne += f" Preferred spelling for these terms if spoken: {liste}."
    return consigne


RECITATION_MIN_TERMS = 3


def _mots_plats(s: str) -> str:
    """Sans accents, casse ni ponctuation : « Niveau d'urgence : » → « niveau d urgence »."""
    plat = unicodedata.normalize("NFD", s.casefold())
    plat = "".join(c for c in plat if unicodedata.category(c) != "Mn")
    return " ".join(re.findall(r"[a-z0-9]+", plat))


def is_only_form_term(texte: str, termes_formulaire: Sequence[str]) -> bool:
    """Vrai si `texte` n'est rien d'autre qu'un terme du formulaire.

    Sur un mot très court, Qwen3-Omni récite le premier terme de la liste : « Non » devient
    « Nom du patient » (constaté en LIVE-20.3). Limité aux termes du formulaire : un nom du
    lexique dit seul (« Kouassi ») est une vraie réponse, que la liste aide à bien écrire."""
    dit = _mots_plats(texte)
    return bool(dit) and any(dit == _mots_plats(t) for t in termes_formulaire)


def mostly_terms(texte: str, termes: Sequence[str], minimum: int = 3, part: float = 0.75) -> bool:
    """Vrai si `texte` n'est fait presque que de termes de la liste, dans n'importe quel ordre.

    Sur du silence, Omni a rendu « Kouassi, 25, paludisme, 2024-07-15, élevé, Daouda » :
    les termes de la consigne, mélangés, et des nombres inventés (test micro du
    2026-12-18). Les nombres ne comptent pas ; il faut au moins `minimum` mots."""
    vocab = {m for t in termes for m in _mots_plats(t).split()}
    mots = [m for m in _mots_plats(texte).split() if not m.isdigit()]
    if len(mots) < minimum or not vocab:
        return False
    return sum(1 for m in mots if m in vocab) / len(mots) >= part


def recites_terms(texte: str, termes: Sequence[str], minimum: int = RECITATION_MIN_TERMS) -> bool:
    """Vrai si `texte` recopie la liste de la consigne : `minimum` termes d'affilée, dans l'ordre.

    Qwen3-Omni récite parfois le lexique au lieu de transcrire (constaté en LIVE-20.3 : des
    noms et un diagnostic jamais prononcés entraient dans le dossier). Une vraie phrase peut
    aussi citer trois termes voisins (« fièvre, toux, rhume ») : l'appelant ne doit donc pas
    jeter le texte, mais retranscrire avec une consigne sans liste, que rien ne peut réciter."""

    liste = [m for m in (_mots_plats(t) for t in termes) if m]
    dit = f" {_mots_plats(texte)} "
    return any(
        f" {' '.join(liste[i:i + minimum])} " in dit for i in range(len(liste) - minimum + 1)
    )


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
