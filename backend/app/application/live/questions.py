"""File des questions de l'agent (LIVE-17.1) — logique pure, sans E/S.

L'orchestrateur ne coupe jamais la dictée : une question (champ incertain, épellation,
proposition phonétique…) est mise en file et posée à la pause suivante, une à la fois.
« Plus tard » la reporte en fin de dictée, avant la correction finale ; une question
reportée n'est reposée qu'une fois. Le nombre de questions posées par session est plafonné.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.domain.entities import FormDefinition, FormState
from app.domain.value_objects import Confidence, Language


@dataclass(frozen=True)
class PendingQuestion:
    key: str               # identifiant de dédoublonnage (ex. « incertain:nom »)
    text: str              # texte prononcé
    field: str | None = None  # champ concerné : la question tombe si le champ devient confiant
    kind: str = "clarification"  # clarification | epellation | proposition | confirmation
    value: str | None = None  # terme proposé (« Vous voulez dire amoxicilline ? ») ou relu


class QuestionQueue:
    def __init__(self, limit: int) -> None:
        self.limit = max(0, limit)
        self.asked = 0
        self._ready: list[PendingQuestion] = []
        self._deferred: list[PendingQuestion] = []
        self._seen: set[str] = set()  # clés déjà mises en file (une question n'est créée qu'une fois)

    @property
    def enabled(self) -> bool:
        return self.limit > 0

    @property
    def exhausted(self) -> bool:
        return self.asked >= self.limit

    def add(self, q: PendingQuestion) -> bool:
        if not self.enabled or q.key in self._seen:
            return False
        self._seen.add(q.key)
        self._ready.append(q)
        return True

    def discard_field(self, field: str) -> None:
        """Le champ est devenu confiant : ses questions (prêtes ou reportées) sont inutiles."""
        self._ready = [q for q in self._ready if q.field != field]
        self._deferred = [q for q in self._deferred if q.field != field]

    def has_ready(self) -> bool:
        return bool(self._ready) and not self.exhausted

    def has_deferred(self) -> bool:
        return bool(self._deferred) and not self.exhausted

    def deferred_fields(self) -> set[str]:
        return {q.field for q in self._deferred if q.field}

    def pop_ready(self) -> PendingQuestion | None:
        if not self.has_ready():
            return None
        self.asked += 1
        return self._ready.pop(0)

    def pop_deferred(self) -> PendingQuestion | None:
        if not self.has_deferred():
            return None
        self.asked += 1
        return self._deferred.pop(0)

    def defer(self, q: PendingQuestion, *, final: bool = False) -> None:
        """« Plus tard » : reportée en fin de dictée ; une question déjà reposée est abandonnée."""
        if not final:
            self._deferred.append(q)


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFD", text.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z' ]+", " ", t)


_LATER_FR = re.compile(
    r"\b(plus tard|tout a l'heure|apres|on verra|on y reviendra|je reviendrai|pas maintenant|"
    r"reviens y|on revient)\b"
)
_LATER_EN = re.compile(r"\b(later|not now|come back to (it|that)|after|we'll see)\b")


def is_later(text: str, language: Language) -> bool:
    """Vrai si la réponse reporte la question (« plus tard », « après », « pas maintenant »)."""
    t = _norm(text)
    if len(t.split()) > 8:  # une vraie réponse longue n'est pas un report
        return False
    return bool((_LATER_EN if language is Language.EN else _LATER_FR).search(t))


def build_uncertain_question(label: str, language: Language) -> str:
    if language is Language.EN:
        return f"I didn't quite catch the {label.lower()}. Could you repeat it?"
    return f"Je n'ai pas bien saisi : {label.lower()}. Pouvez-vous le répéter ?"


def uncertain_question(form: FormDefinition, field: str, language: Language) -> PendingQuestion:
    label = next((f.label for f in form.fields if f.name == field), field)
    return PendingQuestion(
        key=f"incertain:{field}", text=build_uncertain_question(label, language), field=field
    )


def missing_required(form: FormDefinition, state: FormState) -> set[str]:
    """Champs obligatoires pas encore confiants."""
    return {
        nom for nom in form.required_fields
        if (fv := state.values.get(nom)) is None or fv.confiance is not Confidence.CONFIANT
    }


def dictation_over(form: FormDefinition, state: FormState, queue: QuestionQueue) -> bool:
    """Fin de dictée : plus de question prête et seuls des champs reportés manquent encore."""
    if queue.has_ready():
        return False
    return missing_required(form, state) <= queue.deferred_fields()
