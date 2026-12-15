"""
tests/test_deshacer_mail_bna.py — services/undo.py::_revertir_cambio,
tipos "mail_bna" y "diccionario_actualizar".

Bug real (jul-26): Martin eligió mal la categoría de un consumo BNA
("Rappi Pro" -> Hogar en vez de Servicios digitales) y no pudo deshacerlo.
Causa: _revertir_cambio nunca tuvo una rama para "mail_bna" (el docstring
del módulo decía que sí, pero el código no) — cualquier /deshacer sobre un
consumo cargado desde MAILS_BNA caía siempre en "Tipo de cambio
desconocido". Además, elegir "Otra categoría" sobre una palabra YA
aprendida sobreescribe DICCIONARIO BOT sin dejar rastro para deshacer esa
sobreescritura — de ahí que Martin haya tenido que arreglar a mano tanto
MAILS_BNA como DICCIONARIO BOT.

Segundo bug real, encontrado por la auditoría de jul-26: los mensajes de
_revertir_cambio interpolaban `descripcion` (nombres de comercio, casi
siempre con `*`, ej. "DLO*Rappi Pro") y el literal "MAILS_BNA" SIN escapar,
en mensajes con parse_mode="Markdown" -- un asterisco o guion bajo sin
pareja rompe el parseo de Telegram (mismo patrón que el bug de /ayuda con
"/resumen_anual"). Fix: envolver `descripcion` con `esc_md()` y escapar
"MAILS\\_BNA" a mano.

Correr: pytest tests/ -v
"""
import asyncio
from unittest.mock import AsyncMock, patch

from services.undo import _revertir_cambio


class _FakeSheets:
    def __init__(self, fila_encontrada=5):
        self.fila_encontrada = fila_encontrada
        self.eliminadas = []
        self.papelera = []
        self.categorias_actualizadas = []
        self.encontrar_fila_mail_bna = AsyncMock(side_effect=self._encontrar)
        self.eliminar_fila = AsyncMock(side_effect=self._eliminar)
        self.marcar_papelera = AsyncMock(side_effect=self._marcar_papelera)
        self.actualizar_categoria_diccionario_bot = AsyncMock(side_effect=self._actualizar_cat)

    async def _encontrar(self, descripcion, monto, hoja_nombre="MAILS_BNA"):
        self.hoja_buscada = hoja_nombre
        return self.fila_encontrada

    async def _eliminar(self, hoja, fila_idx):
        self.eliminadas.append((hoja, fila_idx))

    async def _marcar_papelera(self, hoja, fila_idx, columna_inicio):
        self.papelera.append((hoja, fila_idx, columna_inicio))

    async def _actualizar_cat(self, palabra, categoria, actor_email):
        self.categorias_actualizadas.append((palabra, categoria, actor_email))
        return True


class _FakeContext:
    def __init__(self, sheets):
        self.bot_data = {"sheets_service": sheets}


class _FakeUndoStore:
    ids = []
    def __init__(self, _database_url): pass
    async def marcar_papelera_por_id(self, _user_id, transaction_id):
        type(self).ids.append(transaction_id)
        return True
    async def close(self): pass


class TestRevertirMailBna:
    def test_elimina_la_fila_correcta_en_mails_bna(self):
        sheets = _FakeSheets(fila_encontrada=12)
        ctx = _FakeContext(sheets)
        cambio = {"tipo": "mail_bna", "descripcion": "DLO*Rappi Pro", "monto": 9990,
                  "id_mail": "abc123", "transaction_id": "tx-mail-1",
                  "actor_email": "martin@example.com"}

        with patch("services.personal_data_db.PersonalDataStore", _FakeUndoStore), \
                patch("services.shared_ledger_db.resolver_actor_user_id", return_value="user-id"):
            ok, msg = asyncio.run(_revertir_cambio(ctx, cambio))

        assert ok is True
        # Escapado a propósito (ver docstring del módulo): el * de "DLO*Rappi
        # Pro" y el _ de "MAILS_BNA" romperían parse_mode="Markdown" si no.
        assert "DLO\\*Rappi Pro" in msg
        assert "MAILS\\_BNA" in msg

    def test_fila_no_encontrada_no_rompe(self):
        sheets = _FakeSheets(fila_encontrada=None)
        ctx = _FakeContext(sheets)
        cambio = {"tipo": "mail_bna", "descripcion": "Algo", "monto": 100,
                  "actor_email": "martin@example.com"}

        ok, msg = asyncio.run(_revertir_cambio(ctx, cambio))

        assert ok is False
        assert sheets.eliminadas == []

    def test_usa_el_source_del_banco_no_siempre_mails_bna(self):
        """Bug real (ago-18): antes esto buscaba/borraba SIEMPRE contra
        MAILS_BNA sin importar qué banco traía el cambio. 100% Postgres
        desde el 8-sep-26 -- el equivalente hoy es resolver `source`
        ("mails_bna" vs "mails_santander") por la hoja del cambio al buscar
        por external_ref (sin transaction_id, el camino de un cambio viejo
        en CAMBIOS_PENDIENTES)."""
        sheets = _FakeSheets()
        ctx = _FakeContext(sheets)
        cambio = {"tipo": "mail_bna", "hoja": "MAILS_SANTANDER",
                  "descripcion": "MEGATONE", "monto": 30000,
                  "id_mail": "santander-1",
                  "actor_email": "martin@example.com"}

        sources_buscados = []

        class _FakeUndoStoreConSource(_FakeUndoStore):
            async def marcar_papelera_por_external_ref(self, _user_id, source, _external_ref):
                sources_buscados.append(source)
                return True

        with patch("services.personal_data_db.PersonalDataStore", _FakeUndoStoreConSource), \
                patch("services.shared_ledger_db.resolver_actor_user_id", return_value="user-id"):
            ok, msg = asyncio.run(_revertir_cambio(ctx, cambio))

        assert ok is True
        assert sources_buscados == ["mails_santander"]


class TestRevertirDiccionarioActualizar:
    def test_restaura_la_categoria_anterior(self):
        sheets = _FakeSheets()
        ctx = _FakeContext(sheets)
        ctx.bot_data["diccionario_bot"] = {"rappi pro": "Hogar"}
        cambio = {
            "tipo": "diccionario_actualizar", "palabra": "rappi pro",
            "categoria_anterior": "Servicios digitales", "categoria_nueva": "Hogar",
            "actor_email": "martin@example.com",
        }

        ok, msg = asyncio.run(_revertir_cambio(ctx, cambio))

        assert ok is True
        assert sheets.categorias_actualizadas == [(
            "rappi pro", "Servicios digitales", "martin@example.com")]
        assert ctx.bot_data["diccionario_bot"]["rappi pro"] == "Servicios digitales"
        assert "Servicios digitales" in msg
