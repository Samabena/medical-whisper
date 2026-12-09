"""Jeu de test séparé (LEX-18.3) : les phrases d'évaluation ne servent jamais à régler les consignes.

Règle (documentée dans bench/README.md) :
- `bench/data/heldout/` : phrases d'ÉVALUATION (vraies voix, hors git). On les mesure, on ne
  les lit pas pour écrire une consigne, un exemple few-shot ou une entrée de lexique.
- `bench/data/tuning/`  : phrases de RÉGLAGE, construites séparément à partir du corpus ; ce
  sont les seules qu'on a le droit de regarder en itérant sur les consignes.

Contrôle automatique : `bench/heldout_fingerprints.txt` (versionné) contient les empreintes
SHA-256 tronquées de chaque suite de 6 mots des phrases d'évaluation — pas leur texte. Le test
`tests/test_heldout_guard.py` vérifie qu'aucune consigne produite par le code, ni aucun texte
source de `app/`, ne reprend une de ces suites.

    python -m bench.heldout register --data bench/data/heldout   # après tout ajout de phrases
    python -m bench.heldout check                                # même contrôle que le test
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import unicodedata
from pathlib import Path
from typing import Iterable

SHINGLE = 6
FINGERPRINTS = Path(__file__).resolve().parent / "heldout_fingerprints.txt"
_SEL = "vtf-heldout-v1"  # sel fixe : empreintes non comparables à d'autres corpus


def _mots(text: str) -> list[str]:
    t = unicodedata.normalize("NFD", text.casefold().replace("’", "'"))
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", t)


def shingles(text: str, n: int = SHINGLE) -> set[str]:
    mots = _mots(text)
    return {" ".join(mots[i:i + n]) for i in range(len(mots) - n + 1)}


def fingerprint(shingle: str) -> str:
    return hashlib.sha256(f"{_SEL}:{shingle}".encode()).hexdigest()[:20]


def fingerprints_of(texts: Iterable[str]) -> set[str]:
    return {fingerprint(s) for t in texts for s in shingles(t)}


def load_fingerprints(path: Path = FINGERPRINTS) -> set[str]:
    if not path.exists():
        return set()
    return {
        ligne.strip() for ligne in path.read_text(encoding="utf-8").splitlines()
        if ligne.strip() and not ligne.startswith("#")
    }


def leaks(texts: Iterable[str], registered: set[str] | None = None) -> list[str]:
    """Suites de 6 mots de `texts` qui figurent dans le jeu d'évaluation."""
    registre = load_fingerprints() if registered is None else registered
    if not registre:
        return []
    return sorted({s for t in texts for s in shingles(t) if fingerprint(s) in registre})


def register(directory: Path, path: Path = FINGERPRINTS) -> int:
    """(Ré)écrit le registre à partir de `manifest.jsonl` du jeu d'évaluation."""
    from bench.dataset import load_items

    phrases = [item.transcript for item in load_items(directory)]
    empreintes = sorted(fingerprints_of(phrases))
    path.write_text(
        "# Empreintes du jeu d'évaluation (LEX-18.3) — suites de 6 mots, SHA-256 tronqué.\n"
        "# Régénérer : python -m bench.heldout register --data bench/data/heldout\n"
        + "".join(f"{e}\n" for e in empreintes),
        encoding="utf-8",
    )
    return len(empreintes)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m bench.heldout")
    sous = p.add_subparsers(dest="cmd", required=True)
    r = sous.add_parser("register", help="enregistre les empreintes du jeu d'évaluation")
    r.add_argument("--data", type=Path, default=Path("bench/data/heldout"))
    sous.add_parser("check", help="vérifie qu'aucune consigne ne reprend le jeu d'évaluation")
    args = p.parse_args(argv)
    if args.cmd == "register":
        if "tuning" in args.data.resolve().parts:
            print("Refusé : le registre s'établit sur le jeu d'ÉVALUATION, pas sur tuning/.")
            return 2
        print(f"{register(args.data)} empreintes écrites dans {FINGERPRINTS}")
        return 0
    from tests.test_heldout_guard import guarded_texts  # même périmètre que le test

    fuites = leaks(guarded_texts())
    for f in fuites:
        print(f"FUITE : « {f} »")
    print("OK : aucune consigne ne reprend le jeu d'évaluation." if not fuites else "")
    return 1 if fuites else 0


if __name__ == "__main__":
    sys.exit(main())
