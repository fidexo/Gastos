import base64

import pytest

from webapp.backend.scram import scram_verifier


def test_scram_verifier_has_postgresql_format_and_no_plaintext():
    password = "correct-horse-battery-staple-2026"
    salt = bytes(range(16))
    verifier = scram_verifier(password, salt=salt)
    assert verifier.startswith("SCRAM-SHA-256$4096:")
    assert password not in verifier
    _, params, keys = verifier.split("$")
    iterations, encoded_salt = params.split(":")
    stored_key, server_key = keys.split(":")
    assert iterations == "4096"
    assert base64.b64decode(encoded_salt) == salt
    assert len(base64.b64decode(stored_key)) == 32
    assert len(base64.b64decode(server_key)) == 32


def test_scram_rejects_short_password_and_weak_iterations():
    with pytest.raises(ValueError):
        scram_verifier("short")
    with pytest.raises(ValueError):
        scram_verifier("x" * 20, iterations=1000)
