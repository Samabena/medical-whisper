"""Sous-état « épellation » (LIVE-17.3) — décisions pures, l'orchestrateur applique.

Déclencheurs :
- champ INCERTAIN d'un type qui s'épelle (nom, prénom, médicament, diagnostic…) ;
- « je vais épeler » dit par le médecin ;
- mot hors lexique sans voisin phonétique (branché par la recherche phonétique, LEX-18.2).
Déroulé : consigne « lettres seulement » au STT, assemblage déterministe (`spelling.py`),
relecture lettre par lettre puis mot entier, confirmation. Deux essais, puis le champ reste
incertain. Nombre d'épellations plafonné par session.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

from app.application.lexicon.phonetic import similarity
from app.application.live.confirmation import detect_intent
from app.application.live.spelling import assemble_spelling, spell_out
from app.domain.entities import FormDefinition, FormField, FormState
from app.domain.value_objects import Confidence, FieldType, Language

MAX_ATTEMPTS = 2
SAME_WORD_MIN = 0.5  # ressemblance minimale pour dire quel mot du nom vient d'être épelé

_EPELABLE = re.compile(
    r"\b(nom|prenom|patronyme|name|medicament|traitement|molecule|dci|drug|medication|"
    r"diagnostic|diagnosis|pathologie|maladie|allergie|allergy|quartier|ville|commune)"
)
_NOMS_PROPRES = re.compile(r"\b(nom|prenom|patronyme|name|quartier|ville|commune)")
_DECLENCHEUR_FR = re.compile(
    r"\b(je (vais|vous) (l')?epel\w*|j'epelle|je l'epelle|laissez[- ]moi epeler|"
    r"je vais l'epeler|epelons|ca s'epelle)\b"
)
_DECLENCHEUR_EN = re.compile(r"\b(i'?ll spell|let me spell|i will spell|spelled|spelt)\b")


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFD", text.lower().replace("’", "'"))
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def is_spellable(f: FormField) -> bool:
    """Champ texte court dont la valeur s'épelle (nom propre, médicament, diagnostic)."""
    return f.type is FieldType.STRING and bool(_EPELABLE.search(_norm(f"{f.name} {f.label}")))


def wants_to_spell(text: str, language: Language) -> bool:
    regle = _DECLENCHEUR_EN if language is Language.EN else _DECLENCHEUR_FR
    return bool(regle.search(_norm(text)))


def strip_spell_trigger(text: str, language: Language) -> str:
    """« je vais épeler le nom : K O N E » → « K O N E » (lettres dites dans la même phrase)."""
    regle = _DECLENCHEUR_EN if language is Language.EN else _DECLENCHEUR_FR
    norm = _norm(text)
    m = regle.search(norm)
    if not m:
        return text
    # Retire « le nom », « le médicament »… annoncés juste après le déclencheur.
    reste = re.sub(r"^\W*(?:(?:(?:le|la|du|the)\b\s*|l')\w+)?\s*[:,]?", "", text[m.end():], count=1)
    return reste.strip(" :,.")


def target_field(
    form: FormDefinition, state: FormState, text: str, hint: str | None = None
) -> str | None:
    """Champ visé par « je vais épeler… » : cité dans la phrase, sinon `hint`, sinon le plus
    récemment rempli parmi les champs épelables, sinon le premier épelable non confiant."""
    epelables = [f for f in form.fields if is_spellable(f)]
    if not epelables:
        return None
    norm = _norm(text)
    for f in epelables:
        if _norm(f.label) in norm or _norm(f.name) in norm:
            return f.name
    if hint and any(f.name == hint for f in epelables):
        return hint
    remplis = [
        (fv.source_turn or 0, f.name) for f in epelables if (fv := state.values.get(f.name))
    ]
    if remplis:
        return max(remplis)[1]
    for f in epelables:
        fv = state.values.get(f.name)
        if fv is None or fv.confiance is not Confidence.CONFIANT:
            return f.name
    return epelables[0].name


def format_spelled(word: str, f: FormField | None) -> str:
    """Nom propre → « Konan-Bédié », « N'Guessan » ; médicament / diagnostic → minuscules."""
    if f is None or not _NOMS_PROPRES.search(_norm(f"{f.name} {f.label}")):
        return word
    return re.sub(r"(^|[\s\-'])(\w)", lambda m: m.group(1) + m.group(2).upper(), word)


def is_respelling(text: str) -> bool:
    """Vrai si la phrase n'est qu'une suite de lettres, sans « oui » ni « non » devant.

    « Il y a » ne compte pas : « a » et « y » sont aussi des mots."""
    mots = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)*", text.lower())
    if not mots or mots[0] in {"oui", "non", "ouais", "yes", "no"}:
        return False
    return sum(len(m) == 1 and m not in "aày" for m in mots) >= 2


def merge_spelled(ancien: object, epele: str, f: FormField | None) -> str:
    """Remplace seulement le mot épelé : « Nyamien Akissi » + « Gnamien » → « Gnamien Akissi ».

    Le nom entier est remplacé s'il a été épelé en entier (plusieurs mots, ou tout attaché), ou
    si aucun mot ne ressemble à ce qui vient d'être épelé : on ne devine pas lequel garder."""
    if f is None or not _NOMS_PROPRES.search(_norm(f"{f.name} {f.label}")):
        return epele
    mots = ancien.split() if isinstance(ancien, str) else []
    if len(mots) < 2 or len(epele.split()) != 1:
        return epele
    scores = [similarity(m, epele) for m in mots]
    meilleur = max(scores)
    if meilleur < SAME_WORD_MIN or similarity("".join(mots), epele) >= meilleur:
        return epele
    mots[scores.index(meilleur)] = epele
    return " ".join(mots)


# --- Textes prononcés ----------------------------------------------------------------
def build_spell_request(label: str, language: Language) -> str:
    if language is Language.EN:
        return f"Could you spell the {label.lower()}, letter by letter?"
    return f"Pouvez-vous m'épeler : {label.lower()}, lettre par lettre ?"


def build_spell_listen(language: Language) -> str:
    return "Go ahead, letter by letter." if language is Language.EN else (
        "Je vous écoute, lettre par lettre."
    )


def build_spell_readback(word: str, language: Language) -> str:
    lettres = spell_out(word, language)
    if language is Language.EN:
        return f"I have {lettres}: {word}. Is that right?"
    return f"J'ai noté {lettres} : {word}. C'est bien ça ?"


def build_spell_retry(language: Language) -> str:
    return "Let's try again: please spell it letter by letter." if language is Language.EN else (
        "Reprenons : pouvez-vous épeler à nouveau, lettre par lettre ?"
    )


def build_spell_giveup(label: str, language: Language) -> str:
    if language is Language.EN:
        return f"I'll leave the {label.lower()} as uncertain; you can check it at the end."
    return f"Je laisse {label.lower()} en incertain, vous pourrez le vérifier à la fin."


# --- Machine à états ------------------------------------------------------------------
@dataclass
class SpellingState:
    field: str
    attempts: int = 0
    candidate: str | None = None


Action = Literal["readback", "accept", "retry", "giveup"]


@dataclass(frozen=True)
class SpellingStep:
    action: Action
    word: str | None = None


def spelling_step(
    st: SpellingState, text: str, language: Language, max_attempts: int = MAX_ATTEMPTS
) -> SpellingStep:
    """Fait avancer l'épellation d'un tour utilisateur (modifie `st`)."""
    lettres = assemble_spelling(strip_spell_trigger(text, language), language)
    if st.candidate is not None:  # on attendait la confirmation de la relecture
        # « non : K, O, N, A, T, E » / « non c'est plutôt… » : la réponse précède les lettres.
        sans_reponse = re.sub(
            r"^\W*(?:non|no|nope)\b\W*(?:(?:c'est|it's)\s+)?(?:plut[oô]t|rather)?\W*", "",
            text, flags=re.IGNORECASE,
        )
        if sans_reponse != text:
            lettres = assemble_spelling(sans_reponse, language)
        intent = detect_intent(text, language)
        if intent == "confirme" and not (lettres.ok and len(lettres.letters) > 2):
            return SpellingStep("accept", st.candidate)
        st.attempts += 1  # relecture refusée (ou ré-épelée directement)
        st.candidate = None
        if st.attempts >= max_attempts:
            return SpellingStep("giveup")
        if lettres.ok and len(lettres.letters) > 1:  # « non : K, O, N, E »
            st.candidate = lettres.word
            return SpellingStep("readback", lettres.word)
        return SpellingStep("retry")
    if lettres.ok:
        st.candidate = lettres.word
        return SpellingStep("readback", lettres.word)
    st.attempts += 1
    if st.attempts >= max_attempts:
        return SpellingStep("giveup")
    return SpellingStep("retry")
