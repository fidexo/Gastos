"""
tests/test_verificar_migraciones_aplicadas.py -- scripts/verificar_migraciones_aplicadas.py

Gate de deploy.ps1 (3-sep-26): antes de gcloud run deploy, compara los
archivos de db/migrations/ contra fincheck.schema_migrations en
produccion y aborta si falta alguno. Encontrado real al construirlo:
schema_migrations tenia RLS activado sin ninguna policy (migracion
0006) -- toda lectura devolvia 0 filas, asi que el chequeo marcaba
TODAS las migraciones como faltantes. Fix real: migracion 0045 agrega
una policy de lectura abierta (contenido no sensible, sin sesion de
usuario detras de un script de deploy).

Correr: pytest tests/ -v
"""
from unittest.mock import MagicMock, patch

import pytest

import scripts.verificar_migraciones_aplicadas as verificar


@pytest.fixture(autouse=True)
def _migraciones_falsas(monkeypatch, tmp_path):
    for nombre in ("0001_primera", "0002_segunda"):
        (tmp_path / f"{nombre}.sql").write_text("-- noop", encoding="utf-8")
    monkeypatch.setattr(verificar, "MIGRATIONS_DIR", tmp_path)


def _fake_conn(filas):
    cur = MagicMock()
    cur.fetchall.return_value = filas
    cur.__enter__.return_value = cur
    conn = MagicMock()
    conn.cursor.return_value = cur
    conn.__enter__.return_value = conn
    return conn


def test_sin_database_url_aborta_con_codigo_2(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert verificar.main() == 2


def test_todo_aplicado_devuelve_0(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    conn = _fake_conn([("0001_primera",), ("0002_segunda",)])
    with patch.object(verificar.psycopg, "connect", return_value=conn):
        assert verificar.main() == 0


def test_migracion_faltante_devuelve_1(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    conn = _fake_conn([("0001_primera",)])
    with patch.object(verificar.psycopg, "connect", return_value=conn):
        assert verificar.main() == 1
    assert "0002_segunda" in capsys.readouterr().err


def test_error_de_conexion_devuelve_2(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    with patch.object(verificar.psycopg, "connect", side_effect=RuntimeError("sin red")):
        assert verificar.main() == 2


def test_sin_migraciones_locales_devuelve_2(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake")
    vacio = tmp_path / "vacio"
    vacio.mkdir()
    monkeypatch.setattr(verificar, "MIGRATIONS_DIR", vacio)
    assert verificar.main() == 2
