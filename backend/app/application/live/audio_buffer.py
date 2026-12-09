"""Tampon audio de la session pour la réécoute d'un passage douteux (INNO-19.1).

L'audio micro de chaque tour de parole est gardé EN MÉMOIRE, rattaché au numéro de tour
(`FieldValue.source_turn`), pour que le médecin puisse réécouter ce qu'il a dit avant de
valider un champ incertain. Donnée de santé :
- jamais écrit en base, dans un fichier, un log ou un webhook ;
- plafonné (par tour et au total) : les tours les plus anciens sont évincés d'abord ;
- purgé au `final` et à la fermeture de la session.
"""

from __future__ import annotations

from collections import OrderedDict


class AudioBuffer:
    def __init__(self, max_total_bytes: int, max_turn_bytes: int) -> None:
        self.max_total_bytes = max(0, max_total_bytes)
        self.max_turn_bytes = max(0, min(max_turn_bytes, self.max_total_bytes))
        self._courant = bytearray()  # audio depuis la dernière fin de tour
        self._tours: OrderedDict[int, bytes] = OrderedDict()

    @property
    def enabled(self) -> bool:
        return self.max_turn_bytes > 0

    @property
    def size(self) -> int:
        return len(self._courant) + sum(len(a) for a in self._tours.values())

    def append(self, frame: bytes) -> None:
        if not self.enabled:
            return
        self._courant += frame
        excedent = len(self._courant) - self.max_turn_bytes
        if excedent > 0:  # tour trop long : on garde la FIN (le passage le plus récent)
            del self._courant[:excedent + (excedent % 2)]  # reste aligné sur un échantillon
        self._evincer()

    def seal(self, turn: int) -> None:
        """Fin du tour `turn` : l'audio accumulé lui est rattaché."""
        if not self.enabled or not self._courant:
            return
        self._tours[turn] = bytes(self._courant)
        self._tours.move_to_end(turn)
        self._courant.clear()
        self._evincer()

    def get(self, turn: int | None) -> bytes | None:
        if turn is None:
            return None
        return self._tours.get(turn)

    def turns(self) -> list[int]:
        return list(self._tours)

    def clear(self) -> None:
        self._courant.clear()
        self._tours.clear()

    def _evincer(self) -> None:
        while self._tours and self.size > self.max_total_bytes:
            self._tours.popitem(last=False)
