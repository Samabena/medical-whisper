"""Chiffrement des secrets stockés (EPIC 16) : Fernet (AES-128-CBC + HMAC-SHA256).

La clé maîtresse vient de l'environnement (`WEBHOOK_ENC_KEY`, 32 octets en base64 urlsafe) :
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Une base volée sans la clé ne livre aucun secret de webhook.

API-24.2 — Clé par client : avec `account_id`, le secret est chiffré par une clé DÉRIVÉE de
la clé maîtresse pour ce compte seul (HKDF-SHA256, info = identifiant du compte). Un secret
d'un compte ne se déchiffre pas avec la clé d'un autre, même recopié en base. Ces jetons
portent le préfixe `a1:` ; les anciens (sans préfixe, clé maîtresse) restent lisibles.
"""

from __future__ import annotations

import base64

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_PREFIXE_COMPTE = "a1:"


class FernetSecretCipher:
    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("WEBHOOK_ENC_KEY manquante : impossible de chiffrer les secrets.")
        self._maitre = key.encode() if isinstance(key, str) else key
        self._f = Fernet(self._maitre)
        self._par_compte: dict[int, Fernet] = {}

    def _compte(self, account_id: int) -> Fernet:
        f = self._par_compte.get(account_id)
        if f is None:
            brute = HKDF(
                algorithm=hashes.SHA256(), length=32, salt=b"djeli-secrets-v1",
                info=f"compte:{account_id}".encode(),
            ).derive(base64.urlsafe_b64decode(self._maitre))
            f = self._par_compte[account_id] = Fernet(base64.urlsafe_b64encode(brute))
        return f

    def encrypt(self, plain: str, account_id: int | None = None) -> str:
        if account_id is None:
            return self._f.encrypt(plain.encode("utf-8")).decode("ascii")
        jeton = self._compte(account_id).encrypt(plain.encode("utf-8")).decode("ascii")
        return _PREFIXE_COMPTE + jeton

    def decrypt(self, token: str, account_id: int | None = None) -> str:
        try:
            if token.startswith(_PREFIXE_COMPTE):
                if account_id is None:
                    raise ValueError("Secret chiffré par compte : identifiant du compte requis.")
                corps = token[len(_PREFIXE_COMPTE):]
                return self._compte(account_id).decrypt(corps.encode("ascii")).decode("utf-8")
            return self._f.decrypt(token.encode("ascii")).decode("utf-8")  # ancien format
        except InvalidToken as exc:
            raise ValueError("Secret indéchiffrable (clé ou compte différent ?)") from exc
