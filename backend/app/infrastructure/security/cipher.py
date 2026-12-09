"""Chiffrement des secrets stockés (EPIC 16) : Fernet (AES-128-CBC + HMAC-SHA256).

La clé vient de l'environnement (`WEBHOOK_ENC_KEY`, 32 octets en base64 urlsafe) :
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Une base volée sans la clé ne livre aucun secret de webhook.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


class FernetSecretCipher:
    def __init__(self, key: str) -> None:
        if not key:
            raise ValueError("WEBHOOK_ENC_KEY manquante : impossible de chiffrer les secrets.")
        self._f = Fernet(key.encode() if isinstance(key, str) else key)

    def encrypt(self, plain: str) -> str:
        return self._f.encrypt(plain.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._f.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("Secret indéchiffrable (clé de chiffrement différente ?)") from exc
