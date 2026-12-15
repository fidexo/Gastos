"""
tests/test_personal_data_mirror.py — services/personal_data_mirror.py.

Los flujos productivos escriben Postgres (`guardar_gasto_tc_postgres`,
`guardar_continuacion_cuota_postgres`, etc.) -- `reflejar_gasto_bot`/
`reflejar_gasto_tc`/`reflejar_mail` (el espejo Sheets -> Postgres original
de Bloque 1, 18-ago-26) se retiraron el 3-sep-26 por no tener ningún
caller en producción, ver commit `c110dde` y Skills/fincheck-supabase-
migration/SKILL.md. `crear_categoria_propia` tenía además un espejo
Postgres -> Sheets propio (dirección inversa), retirado el 8-sep-26 (B3,
desligar Sheets) -- ver TestCrearCategoriaPropia.

`_store` es un singleton de módulo (mismo patrón que webapp/backend/
shared_ledger_pg.py::_store) -- se monkeypatchea acá con un fake en vez
de necesitar una conexión real (no hay DATABASE_URL local a propósito).

Correr: pytest tests/ -v
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

import services.personal_data_mirror as pdm
import services.shared_ledger_db as shared_ledger_db

MARTIN_UID = "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
DANI_UID = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"


def _fake_store():
    store = AsyncMock()
    store.resolver_categoria = AsyncMock(return_value="cat-id-123")
    store.upsert_transaccion = AsyncMock(return_value="tx-id-1")
    store.marcar_papelera_transaccion = AsyncMock(return_value=True)
    store.restaurar_transaccion = AsyncMock(return_value=True)
    store.upsert_regla_categoria = AsyncMock(return_value="regla-id-1")
    store.marcar_papelera_regla = AsyncMock(return_value=True)
    store.restaurar_regla = AsyncMock(return_value=True)
    store.agregar_categoria_propia = AsyncMock(return_value=None)
    store.resolver_card_alias = AsyncMock(return_value="card-id-visa")
    store.migrar_external_ref = AsyncMock(return_value=True)
    store.guardar_continuacion_cuota_si_descubierta = AsyncMock(return_value="tx-id-continuacion")
    return store


@pytest.fixture(autouse=True)
def fake_store(monkeypatch):
    store = _fake_store()
    monkeypatch.setattr(pdm, "_store", store)
    shared_ledger_db._identity_cache.clear()
    identidades = {
        "martin@example.com": (MARTIN_UID, "Martin"),
        "dani@example.com": (DANI_UID, "Daniela"),
    }
    monkeypatch.setattr(
        shared_ledger_db, "_query_identidad_por_email",
        lambda email: identidades.get(email))
    return store


class TestGuardarGastoTcPostgres:
    """Bug real, ago-26: reprocesar el PDF de Mastercard tras resolverse
    resumen_nro (antes "0") generaba un external_ref nuevo para la misma
    compra, duplicándola en GASTOS TC/Cuotas -- external_ref_legado migra
    la fila vieja en vez de dejar que se cree una nueva."""

    def _sheets(self):
        sheets = AsyncMock()
        sheets.mes_a_serial = MagicMock(return_value=46265)
        sheets.limpiar_numero = lambda s: float(str(s).replace(".", "").replace(",", "."))
        return sheets

    def _correr(self, fake_store, **overrides):
        import asyncio
        kwargs = dict(
            actor_email="martin@example.com",
            external_ref="pdf-bna-master-099000000136-09127",
            mes="sep-26", tarjeta="MC", descripcion="DLO*Pideweb /3",
            monto_texto="105.555,00", categoria="Compras",
        )
        kwargs.update(overrides)
        return asyncio.run(pdm.guardar_gasto_tc_postgres(self._sheets(), **kwargs))

    def test_sin_legado_no_intenta_migrar(self, fake_store):
        self._correr(fake_store)
        fake_store.migrar_external_ref.assert_not_awaited()
        fake_store.upsert_transaccion.assert_awaited_once()

    def test_con_legado_migra_antes_de_upsert(self, fake_store):
        self._correr(fake_store, external_ref_legado="pdf-bna-master-0-09127")
        fake_store.migrar_external_ref.assert_awaited_once_with(
            MARTIN_UID, "gastos_tc", "pdf-bna-master-0-09127",
            "pdf-bna-master-099000000136-09127",
            "pdf:pdf-bna-master-099000000136-09127",
        )
        fake_store.upsert_transaccion.assert_awaited_once()

    def test_legado_igual_al_nuevo_no_migra(self, fake_store):
        """resumen_nro ya venia resuelto de antes -- no hay nada que migrar."""
        self._correr(
            fake_store, external_ref="pdf-bna-master-0-09127",
            external_ref_legado="pdf-bna-master-0-09127")
        fake_store.migrar_external_ref.assert_not_awaited()

    def test_sin_compartido_tipo_infiere_amount_del_valor_legado(self, fake_store):
        """Caso legado (compartido_tipo=None): compatibilidad con el único
        caller que nunca lo manda -- el lump-sum familiar."""
        self._correr(fake_store, compartido_valor=1500.0)
        assert fake_store.upsert_transaccion.await_args.kwargs["shared_type"] == "amount"

    def test_compartido_tipo_percentage_se_respeta_en_vez_de_forzar_amount(self, fake_store):
        """Bug real (4-sep-26): antes esto se guardaba como "amount" sin
        importar el tipo real -- ver services/personal_data_mirror.py::
        _resolver_shared_type."""
        self._correr(fake_store, compartido_valor=1500.0, compartido_tipo="percentage")
        assert fake_store.upsert_transaccion.await_args.kwargs["shared_type"] == "percentage"

    def test_compartido_tipo_invalido_rompe_en_vez_de_guardar_dato_corrupto(self, fake_store):
        """Hallazgo de Codex (auditoría 4-sep-26): un compartido_tipo=""
        no debe colarse silenciosamente como "amount"."""
        with pytest.raises(ValueError):
            self._correr(fake_store, compartido_valor=1500.0, compartido_tipo="")

    def test_plan_de_cuotas_viaja_en_el_mismo_upsert(self, fake_store):
        self._correr(
            fake_store, installment_number=2, installment_count=6,
            monto_texto="10.000,00")

        kwargs = fake_store.upsert_transaccion.await_args.kwargs
        assert kwargs["plan_cuotas"] == {
            "installment_number": 2,
            "installment_count": 6,
            "amount": 10000.0,
            "due_period": pdm._fecha_de_serial(46265),
        }
        fake_store.upsert_plan_cuotas.assert_not_awaited()


class TestGuardarContinuacionCuotaPostgres:
    def test_delega_check_y_escritura_atomicos_al_store(self, fake_store):
        import asyncio
        sheets = AsyncMock()
        sheets.mes_a_serial = MagicMock(return_value=46265)
        sheets.limpiar_numero = lambda s: float(str(s).replace(".", "").replace(",", "."))

        resultado = asyncio.run(pdm.guardar_continuacion_cuota_postgres(
            sheets, actor_email="martin@example.com",
            external_ref="pdf-bna-master-099000000136-08870",
            mes="sep-26", tarjeta="MC", comercio="TIENDA MICROFAST",
            descripcion="TIENDA MICROFAST /6", monto_texto="21.222,00",
            categoria="Compras", installment_number=5, installment_count=6,
        ))

        assert resultado == "tx-id-continuacion"
        fake_store.upsert_transaccion.assert_not_awaited()
        fake_store.upsert_plan_cuotas.assert_not_awaited()
        fake_store.guardar_continuacion_cuota_si_descubierta.assert_awaited_once()
        kwargs = fake_store.guardar_continuacion_cuota_si_descubierta.await_args.kwargs
        assert kwargs["user_id"] == MARTIN_UID
        assert kwargs["comercio"] == "TIENDA MICROFAST"
        assert kwargs["monto"] == 21222.0
        assert kwargs["installment_number"] == 5
        assert kwargs["cuotas"] == 6


class TestCrearCategoriaPropia:
    def test_agrega_la_categoria_del_usuario_correcto(self, fake_store):
        import asyncio
        asyncio.run(pdm.crear_categoria_propia("Mascotas", "martin@example.com"))

        fake_store.agregar_categoria_propia.assert_awaited_once_with(MARTIN_UID, "Mascotas")

    def test_dani_resuelve_su_propio_user_id(self, fake_store):
        import asyncio
        asyncio.run(pdm.crear_categoria_propia("Comidas casa", "dani@example.com"))

        fake_store.agregar_categoria_propia.assert_awaited_once_with(DANI_UID, "Comidas casa")

    def test_store_none_bloquea_el_alta(self, monkeypatch):
        import asyncio
        monkeypatch.setattr(pdm, "_store", None)
        with pytest.raises(RuntimeError, match="Postgres no está configurado"):
            asyncio.run(pdm.crear_categoria_propia("Mascotas", "martin@example.com"))

    def test_error_en_postgres_se_propaga(self, fake_store):
        import asyncio
        fake_store.agregar_categoria_propia = AsyncMock(side_effect=RuntimeError("boom"))
        with pytest.raises(RuntimeError, match="boom"):
            asyncio.run(pdm.crear_categoria_propia("Mascotas", "martin@example.com"))

    def test_actor_email_es_obligatorio(self, fake_store):
        import asyncio
        with pytest.raises(ValueError, match="actor_email es obligatorio"):
            asyncio.run(pdm.crear_categoria_propia("Mascotas", None))


class TestEditarCategoriaPropia:
    def test_renombrar_resuelve_actor_y_delega(self, fake_store):
        import asyncio
        fake_store.renombrar_categoria_propia = AsyncMock(return_value=True)
        assert asyncio.run(pdm.renombrar_categoria_propia("Mascotas", "Animales", "martin@example.com")) is True
        fake_store.renombrar_categoria_propia.assert_awaited_once_with(MARTIN_UID, "Mascotas", "Animales")

    def test_archivar_resuelve_actor_y_delega(self, fake_store):
        import asyncio
        fake_store.archivar_categoria_propia = AsyncMock(return_value=True)
        assert asyncio.run(pdm.archivar_categoria_propia("Mascotas", "dani@example.com")) is True
        fake_store.archivar_categoria_propia.assert_awaited_once_with(DANI_UID, "Mascotas")


class TestCargarDiccionarioBot:
    """Compartido por PdfImportContext, WatcherPostgresContext y
    webapp/backend/gastos.py::crear_gasto (onboarding Fase 1, "final
    sweep" de Depends(servicios), 9-sep-26) -- antes triplicado."""

    def test_arma_el_dict_pattern_categoria_en_minuscula(self, monkeypatch):
        import asyncio
        store = AsyncMock()
        store.listar_reglas_categoria = AsyncMock(return_value=[
            {"pattern": "Farmacity", "category": "Salud"},
            {"pattern": "  ", "category": "Ignorado"},
        ])
        monkeypatch.setattr("services.personal_data_mirror.PersonalDataStore", MagicMock(return_value=store))

        resultado = asyncio.run(pdm.cargar_diccionario_bot(MARTIN_UID))

        assert resultado == {"farmacity": "Salud"}
        store.listar_reglas_categoria.assert_awaited_once_with(MARTIN_UID)
        store.close.assert_awaited_once()

