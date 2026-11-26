from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
from typing import Any, Optional

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_KEY_LENGTH = 64
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
TOKEN_SALT = "community360-api-token"
TOKEN_MAX_AGE_SECONDS = 8 * 60 * 60


def hash_password(password: str) -> str:
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"La contraseña debe tener entre {MIN_PASSWORD_LENGTH} y "
            f"{MAX_PASSWORD_LENGTH} caracteres."
        )
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_KEY_LENGTH,
    )
    return "$".join(
        (
            "scrypt",
            str(SCRYPT_N),
            str(SCRYPT_R),
            str(SCRYPT_P),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(digest).decode("ascii"),
        )
    )


def verify_password(password: str, encoded_hash: str) -> bool:
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    try:
        algorithm, n, r, p, salt_value, digest_value = encoded_hash.split("$")
        if algorithm != "scrypt":
            return False
        if (int(n), int(r), int(p)) != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
            return False
        salt = base64.b64decode(salt_value, validate=True)
        expected_digest = base64.b64decode(digest_value, validate=True)
        if len(salt) != 16 or len(expected_digest) != SCRYPT_KEY_LENGTH:
            return False
        actual_digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=len(expected_digest),
        )
    except (ValueError, TypeError, binascii.Error, OverflowError):
        return False
    return hmac.compare_digest(actual_digest, expected_digest)


def create_access_token(user: dict[str, str], secret: str) -> str:
    """Genera un token firmado temporal para clientes REST y WebSocket (ej. Postman)."""
    serializer = URLSafeTimedSerializer(secret, salt=TOKEN_SALT)
    return serializer.dumps(
        {
            "id": str(user.get("id", "")),
            "username": str(user.get("username", "")),
            "role": str(user.get("role", "")),
        }
    )


def verify_access_token(
    token: str,
    secret: str,
    max_age: int = TOKEN_MAX_AGE_SECONDS,
) -> Optional[dict[str, str]]:
    """Valida un token firmado de administrador y devuelve sus datos o None."""
    if not token:
        return None
    serializer = URLSafeTimedSerializer(secret, salt=TOKEN_SALT)
    try:
        payload: Any = serializer.loads(token, max_age=max_age)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(payload, dict) or not payload.get("id") or str(payload.get("role", "")) != "admin":
        return None
    return {
        "id": str(payload.get("id", "")),
        "username": str(payload.get("username", "")),
        "role": "admin",
    }
