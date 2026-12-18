"""Mémoire de la dictée pendant UNE session (LIVE-15.1) — jamais persistée.

`SessionTranscript` garde les répliques (médecin et agent) numérotées par tour : la correction
finale relit ainsi toute la dictée d'un coup (EPIC 15). Elle vit en mémoire le temps de la
session et est vidée à la clôture (OBS-10.1 : aucun transcript clinique stocké).

`tag_source_turn` rattache chaque valeur nouvellement extraite au tour qui l'a produite.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from app.domain.entities import FieldValue, FormState


@dataclass(frozen=True)
class TranscriptLine:
    turn: int
    speaker: str  # « user » ou « agent »
    text: str


@dataclass
class SessionTranscript:
    lines: list[TranscriptLine] = field(default_factory=list)

    def add(self, turn: int, speaker: str, text: str) -> None:
        texte = " ".join(text.split())
        if texte:
            self.lines.append(TranscriptLine(turn, speaker, texte))

    def as_text(self, *, user_label: str = "Médecin", agent_label: str = "Agent") -> str:
        """Dictée complète, une ligne par réplique : « [tour 3] Médecin : … »."""
        return "\n".join(
            f"[tour {ln.turn}] {user_label if ln.speaker == 'user' else agent_label} : {ln.text}"
            for ln in self.lines
        )

    def user_text_of_turn(self, turn: int) -> str:
        return " ".join(ln.text for ln in self.lines if ln.turn == turn and ln.speaker == "user")

    def clear(self) -> None:
        self.lines.clear()

    def __len__(self) -> int:
        return len(self.lines)


def tag_source_turn(before: dict[str, FieldValue], state: FormState, turn: int) -> None:
    """Marque `source_turn` sur les champs ajoutés ou modifiés depuis `before` (en place).

    Un champ inchangé garde son tour d'origine, même si l'extracteur l'a recréé sans."""
    for nom, fv in list(state.values.items()):
        ancien = before.get(nom)
        if ancien is None or (ancien.valeur, ancien.confiance) != (fv.valeur, fv.confiance):
            state.values[nom] = replace(fv, source_turn=turn)
        elif fv.source_turn is None and ancien.source_turn is not None:
            state.values[nom] = replace(fv, source_turn=ancien.source_turn)
