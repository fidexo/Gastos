"""Generación local de verificadores PostgreSQL SCRAM-SHA-256."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os


def scram_verifier(password: str, *, salt: bytes | None = None, iterations: int = 4096) -> str:
    if len(password) < 20:
        raise ValueError("La contraseña debe tener al menos 20 caracteres")
    if iterations < 4096:
        raise ValueError("SCRAM requiere al menos 4096 iteraciones")
    salt = salt or os.urandom(16)
    salted_password = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    client_key = hmac.new(salted_password, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted_password, b"Server Key", hashlib.sha256).digest()
    return (
        f"SCRAM-SHA-256${iterations}:{base64.b64encode(salt).decode()}$"
        f"{base64.b64encode(stored_key).decode()}:{base64.b64encode(server_key).decode()}"
    )
