import pytest

from services.identidad import presentar_identidad


def test_presentar_identidad_conserva_nombre_completo_y_deriva_primero():
    assert presentar_identidad("user-1", "  María José Pérez  ") == {
        "user_id": "user-1",
        "full_name": "  María José Pérez  ",
        "first_name": "María",
    }


def test_presentar_identidad_rechaza_nombre_vacio():
    with pytest.raises(ValueError, match="display_name is required"):
        presentar_identidad("user-1", "   ")
