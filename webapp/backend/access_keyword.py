"""Hash y validación local de la palabra de acceso de onboarding."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets


ALGORITHM = "pbkdf2_sha256"
DEFAULT_ITERATIONS = 600_000


def hash_keyword(keyword: str, *, iterations: int = DEFAULT_ITERATIONS) -> str:
    if not keyword:
        raise ValueError("La palabra de acceso no puede estar vacía")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", keyword.encode(), salt, iterations)
    return "$".join((
        ALGORITHM,
        str(iterations),
        base64.urlsafe_b64encode(salt).decode().rstrip("="),
        base64.urlsafe_b64encode(digest).decode().rstrip("="),
    ))


def verify_keyword(keyword: str, encoded: str) -> bool:
    try:
        algorithm, iterations_raw, salt_raw, digest_raw = encoded.split("$", 3)
        if algorithm != ALGORITHM:
            return False
        iterations = int(iterations_raw)
        if iterations < 100_000 or iterations > 2_000_000:
            return False
        salt = base64.urlsafe_b64decode(salt_raw + "=" * (-len(salt_raw) % 4))
        expected = base64.urlsafe_b64decode(digest_raw + "=" * (-len(digest_raw) % 4))
        actual = hashlib.pbkdf2_hmac("sha256", keyword.encode(), salt, iterations)
        return hmac.compare_digest(actual, expected)
    except (TypeError, ValueError):
        return False
