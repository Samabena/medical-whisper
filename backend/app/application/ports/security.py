"""Ports de sécurité — hachage (l'algorithme reste un détail d'infrastructure)."""

from __future__ import annotations

from typing import Protocol


class KeyHasher(Protocol):
    """Hache une clé API en clair pour la comparer au hash stocké."""

    def hash(self, raw: str) -> str: ...


class PasswordHasher(Protocol):
    """Hachage/vérification de mots de passe humains (argon2, anti-bruteforce)."""

    def hash(self, password: str) -> str: ...
    def verify(self, hashed: str, password: str) -> bool: ...


class SecretCipher(Protocol):
    """Chiffrement réversible d'un secret stocké (secret de webhook, EPIC 16).

    Contrairement aux clés d'API (hachées), un secret de signature doit être relu pour
    signer : il est chiffré avec une clé fournie par l'environnement.
    """

    # API-24.2 : avec `account_id`, clé propre au compte (un compte ne lit pas les secrets d'un autre).
    def encrypt(self, plain: str, account_id: int | None = None) -> str: ...
    def decrypt(self, token: str, account_id: int | None = None) -> str: ...
