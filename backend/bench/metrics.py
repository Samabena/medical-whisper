"""Métriques du banc d'essai (BENCH-13.1) : fonctions pures, sans réseau.

- `wer` : taux d'erreur de mots (distance d'édition sur les mots normalisés) ;
- `term_hits` : termes attendus (noms, médicaments) retrouvés dans la transcription ;
- `field_matches` : champs du formulaire correctement extraits ;
- `summarize` : agrégats par configuration (moyennes, médianes de latence).
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from typing import Iterable

_PONCT = re.compile(r"[^\w\s]", re.UNICODE)  # apostrophes et tirets = séparateurs


def normalize(text: str, *, accents: bool = True) -> str:
    """Minuscules, ponctuation retirée (« l'amoxicilline » → « l amoxicilline »), espaces
    normalisés. `accents=False` retire aussi les accents."""
    t = unicodedata.normalize("NFC", str(text)).casefold()
    t = t.replace("’", "'")
    if not accents:
        t = "".join(
            c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn"
        )
    t = _PONCT.sub(" ", t)
    return re.sub(r"\s+", " ", t).strip()


def _edit_distance(ref: list[str], hyp: list[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


_UNITES = ("zéro", "un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf",
            "dix", "onze", "douze", "treize", "quatorze", "quinze", "seize")
_DIZAINES = {2: "vingt", 3: "trente", 4: "quarante", 5: "cinquante", 6: "soixante"}


def _moins_de_cent(n: int) -> str:
    if n <= 16:
        return _UNITES[n]
    if n < 20:
        return f"dix {_UNITES[n - 10]}"
    d, u = divmod(n, 10)
    if d in (7, 9):  # soixante-dix…, quatre-vingt-dix…
        base, reste = ("soixante", n - 60) if d == 7 else ("quatre vingt", n - 80)
        liaison = " et " if reste == 11 and d == 7 else " "
        return f"{base}{liaison}{_moins_de_cent(reste)}"
    base = "quatre vingt" if d == 8 else _DIZAINES[d]
    if u == 0:
        return base
    return f"{base} et un" if u == 1 and d != 8 else f"{base} {_UNITES[u]}"


def nombre_en_lettres(n: int) -> str:
    """Entier → lettres françaises, tirets et pluriels de vingt/cent effacés (forme du WER).

    Au-delà de 999 999, renvoie les chiffres tels quels (cas absent d'une dictée médicale)."""
    if n < 100:
        return _moins_de_cent(n)
    if n < 1000:
        c, r = divmod(n, 100)
        tete = "cent" if c == 1 else f"{_UNITES[c]} cent"
        return tete if r == 0 else f"{tete} {_moins_de_cent(r)}"
    if n < 1_000_000:
        m, r = divmod(n, 1000)
        tete = "mille" if m == 1 else f"{nombre_en_lettres(m)} mille"
        return tete if r == 0 else f"{tete} {nombre_en_lettres(r)}"
    return str(n)


def _forme_wer(text: str) -> list[str]:
    """Mots comparés par le WER : chiffres écrits en lettres (« 63 » ≡ « soixante-trois »),
    « vingts »/« cents » ramenés au singulier, pour ne pas compter la graphie comme une erreur."""
    mots: list[str] = []
    for mot in normalize(text).split():
        if mot.isdigit():
            mots.extend(nombre_en_lettres(int(mot)).split())
        elif mot in ("vingts", "cents"):
            mots.append(mot[:-1])
        else:
            mots.append(mot)
    return mots


def wer(reference: str, hypothesis: str) -> float:
    """Word Error Rate : (substitutions + suppressions + insertions) / mots de référence.

    Les nombres sont comparés en lettres des deux côtés (Whisper écrit « 63 ans », la
    référence « soixante-trois ans ») : seule une vraie erreur de nombre est comptée."""
    ref = _forme_wer(reference)
    hyp = _forme_wer(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edit_distance(ref, hyp) / len(ref)


def term_hits(terms: Iterable[str], hypothesis: str) -> tuple[int, int]:
    """(termes retrouvés, termes attendus). Comparaison sans accents ni casse, mot entier."""
    hyp = f" {normalize(hypothesis, accents=False)} "
    attendus = [t for t in terms if str(t).strip()]
    trouves = sum(1 for t in attendus if f" {normalize(t, accents=False)} " in hyp)
    return trouves, len(attendus)


def _valeur_norm(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (list, tuple)):
        return ",".join(sorted(_valeur_norm(x) for x in v))
    return normalize(str(v), accents=False)


def field_matches(expected: dict[str, object], got: dict[str, object]) -> tuple[int, int]:
    """(champs justes, champs attendus). Un champ attendu `None` doit rester absent."""
    justes = 0
    for nom, attendu in expected.items():
        obtenu = got.get(nom)
        if attendu is None:
            justes += obtenu is None
        elif obtenu is not None and _valeur_norm(attendu) == _valeur_norm(obtenu):
            justes += 1
    return justes, len(expected)


def summarize(rows: list[dict]) -> dict[str, float]:
    """Agrège les lignes d'une configuration (une ligne = une phrase × un passage)."""

    def ratio(num: str, den: str) -> float:
        d = sum(r[den] for r in rows)
        return sum(r[num] for r in rows) / d if d else 0.0

    def mediane(cle: str) -> float:
        vals = [r[cle] for r in rows if r.get(cle) is not None]
        return statistics.median(vals) if vals else float("nan")

    json_rows = [r for r in rows if r.get("json_valid") is not None]
    return {
        "phrases": len(rows),
        "wer_moyen": statistics.fmean(r["wer"] for r in rows) if rows else float("nan"),
        "termes_reconnus": ratio("terms_found", "terms_total"),
        "champs_justes": ratio("fields_ok", "fields_total"),
        "json_valide": (
            sum(1 for r in json_rows if r["json_valid"]) / len(json_rows) if json_rows else float("nan")
        ),
        "stt_ms_median": mediane("stt_ms"),
        "llm_ttft_ms_median": mediane("llm_ttft_ms"),
        "premier_son_ms_median": mediane("first_sound_ms"),
    }
