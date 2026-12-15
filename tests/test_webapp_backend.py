"""
tests/test_webapp_backend.py — webapp/backend/main.py (API FastAPI de la webapp).

Multi-usuario (jul-26): sheets/dashboard/proyeccion_visual dejaron de ser
globals de módulo -- históricamente se resolvían por request vía la
dependency `wm.servicios` (ver `Servicios` en `webapp/backend/servicios.py`),
sobreescrita acá con un fake fijo (fake_sheets/fake_dashboard/
fake_proyeccion_visual, MagicMock/AsyncMock según corresponda) vía FastAPI
dependency_overrides. Onboarding Fase 1 (9-sep-26, "final sweep" de
Depends(servicios)/USUARIOS_WEBAPP) sacó el último caller real de esa
dependency de todos los endpoints HTTP -- `fake_sheets` sigue siendo el
double para las fachadas Postgres de `SheetsService` que otros endpoints
todavía usan (BCRA, mails, etc.), ya no vía `Depends(servicios)`.

Override de require_auth (jul-26): estos tests validan lógica de negocio,
no el gate de login -- deben pasar igual sea cual sea el AUTH_ENABLED real
del .env de quien los corra (bug real: dejaron de andar en esta máquina en
cuanto se cargaron credenciales de OAuth reales, porque AUTH_ENABLED pasó
a True y ningún test venía autenticado). El override de FastAPI se aplica
UNA vez a nivel de módulo -- ver test_webapp_auth.py para los tests que sí
validan el comportamiento real de require_auth/AUTH_ENABLED.

Correr: pytest tests/ -v
"""
import asyncio
import hashlib
import re
from datetime import date, datetime
from types import SimpleNamespace
from uuid import UUID
from unittest.mock import ANY, AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import config
from finance.utils import parse_fecha
import webapp.backend.main as wm
import webapp.backend.servicios as ws
import webapp.backend.tarjetas as wt
import webapp.backend.conexiones as woc
import webapp.backend.cargas as wcg
import webapp.backend.gastos as wg
import webapp.backend.pdf_import as wpi
import webapp.backend.paneles as wpn
import webapp.backend.diccionario as wd
import services.cambios as cambios_module
from services.sheets import SheetsService
from webapp.backend.auth import require_auth
from finance.constants import CATEGORIAS_BASE
from finance.utils import mes_actual, mes_a_serial as _mes_a_serial, limpiar_numero as _limpiar_numero

wm.app.dependency_overrides[require_auth] = lambda: None


@pytest.mark.parametrize("payload", [
    {
        "total_ultimos_7_dias": 15000.0,
        "total_7_dias_anteriores": 10000.0,
        "diferencia_monto": 5000.0,
        "variacion_porcentual": 50.0,
        "top_categorias": [{"categoria": "Comida", "monto": 9000.0}],
        "hay_datos": True,
    },
    {
        "total_ultimos_7_dias": 0.0,
        "total_7_dias_anteriores": 0.0,
        "diferencia_monto": 0.0,
        "variacion_porcentual": None,
        "top_categorias": [],
        "hay_datos": False,
    },
])
def test_resumen_semanal_devuelve_calculo_autenticado(monkeypatch, payload):
    monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://test")
    obtener = AsyncMock(return_value=payload)
    monkeypatch.setattr(wm, "obtener_resumen_semanal", obtener)

    respuesta = TestClient(wm.app).get("/api/resumen-semanal")

    assert respuesta.status_code == 200
    assert respuesta.json() == payload
    obtener.assert_awaited_once_with("postgresql://test", wm._user_id_postgres(None))

fake_sheets = MagicMock()
# limpiar_numero es puro (nunca toca self, solo parsea el string) -- se
# bindea la implementación REAL en vez de dejarlo como MagicMock genérico,
# porque varios endpoints dependen de que devuelva el número de verdad
# (no un MagicMock) para armar su respuesta/payload correctamente.
fake_sheets.limpiar_numero = SheetsService.limpiar_numero.__get__(fake_sheets)
# mes_a_serial es @staticmethod (puro, no toca self) -- mismo motivo que
# limpiar_numero: modificar_gasto/modificar_gasto_tc (campo "mes", ago-10)
# necesitan el serial real, no un MagicMock genérico.
fake_sheets.mes_a_serial = SheetsService.mes_a_serial
# Default sin categorías propias (== CATEGORIAS_BASE tal cual) para no
# romper tests existentes que no les importa esto; los que sí necesitan una
# categoría propia lo overridean puntualmente. Caller real hoy: el mirror
# legacy (services/personal_data_mirror.py) y scripts/migrar_categorias_
# propias_martin.py -- _categorias_de (Fase D, dead code) se borró
# 9-sep-26 (onboarding Fase 1, lote 2, tajada B1).
fake_sheets.leer_categorias_propias = AsyncMock(return_value=[])
# Enseñanza del diccionario/categorías propias al aceptar un movimiento
# (Fase D) -- defaults inertes, los tests que verifican esto puntualmente
# los overridean.
fake_sheets.agregar_categoria_propia = AsyncMock()
fake_sheets.cargar_diccionario_bot = AsyncMock(return_value={})
fake_sheets.agregar_palabra_diccionario_bot = AsyncMock()
fake_sheets.actualizar_categoria_diccionario_bot = AsyncMock()
fake_dashboard = MagicMock()
fake_proyeccion_visual = MagicMock()

client = TestClient(wm.app)
TX_ID = "00000000-0000-0000-0000-000000000007"
SHARED_USER_ID = "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"
OTHER_SHARED_USER_ID = "a105373c-0a61-5b61-9bdc-2de655cb6909"


class _FakePendingChangesStore:
    """Pila de /deshacer en memoria (services/pending_changes_db.py) --
    evita que _bot_data_fresco (webapp/backend/servicios.py) pegue contra
    Postgres real en cada test. Keyed por user_id, igual que la tabla
    real; se resetea por test vía el fixture autouse de abajo."""
    _datos: dict = {}

    def __init__(self, database_url=None):
        pass

    async def close(self):
        pass

    async def cargar(self, user_id):
        return list(self._datos.get(user_id, []))

    async def push(self, user_id, cambio):
        lista = self._datos.setdefault(user_id, [])
        lista.append(cambio)
        del lista[:-cambios_module.MAX_CAMBIOS]
        return list(lista)

    async def replace_top(self, user_id, esperado, cambio):
        lista = self._datos.setdefault(user_id, [])
        actual = lista[-1] if lista else None
        if actual != esperado:
            return list(lista), False
        if lista:
            lista[-1] = cambio
        else:
            lista.append(cambio)
        return list(lista), True

    async def pop(self, user_id, esperado):
        lista = self._datos.setdefault(user_id, [])
        actual = lista[-1] if lista else None
        if actual != esperado:
            return list(lista), False
        if lista:
            lista.pop()
        return list(lista), True


class _FakeDetectedMovementsStore:
    """Adaptador de los mocks históricos al store Postgres productivo."""
    def __init__(self, _database_url=None):
        pass

    async def close(self):
        pass

    async def leer(self, _user_id, external_id):
        return await fake_sheets.leer_movimiento(external_id)

    async def actualizar_estado(
        self, _user_id, external_id, nuevo_estado, ledger_pendiente=None,
    ):
        if ledger_pendiente is None:
            return await fake_sheets.actualizar_estado_movimiento(
                external_id, nuevo_estado)
        return await fake_sheets.actualizar_estado_movimiento(
            external_id, nuevo_estado, ledger_pendiente=ledger_pendiente)


@pytest.fixture(autouse=True)
def _fake_pending_changes_store(monkeypatch):
    _FakePendingChangesStore._datos = {}
    monkeypatch.setattr(cambios_module, "PendingChangesStore", _FakePendingChangesStore)


class _FakePersonalDataStore:
    """Store en memoria para probar el contrato HTTP Postgres-first.

    Los fixtures históricos siguen declarando filas tabulares porque son
    cómodos de leer; este adaptador las presenta como transacciones, pero
    ninguna ruta productiva vuelve a ejecutar código Sheets-first.
    """
    upserts = []
    updates = []
    papelera = []
    amount = 5000
    es_compra_cuotas = False
    tiene_plan_cuotas = False
    posted_on = None
    source = "gastos_bot"

    def __init__(self, _database_url):
        self.rows = {}

    async def close(self):
        pass

    async def listar_categorias(self, _user_id):
        propias = await fake_sheets.leer_categorias_propias()
        return sorted(set(CATEGORIAS_BASE) | set(propias), key=str.casefold)

    async def listar_categorias_detalle(self, _user_id):
        propias = await fake_sheets.leer_categorias_propias()
        filas = [{"name": nombre, "is_base": True} for nombre in CATEGORIAS_BASE]
        filas.extend({"name": nombre, "is_base": False} for nombre in propias)
        return sorted(filas, key=lambda fila: fila["name"].casefold())

    async def listar_reglas_categoria(self, _user_id):
        return [{
            "pattern": "farmacity", "category": "Farmacia",
            "created_at": datetime(2026, 7, 16), "times_used": 3,
        }]

    categoria_archivada_resultado = False

    async def categoria_archivada(self, _user_id, _nombre):
        return type(self).categoria_archivada_resultado

    async def resolver_categoria(self, _user_id, nombre):
        return f"cat:{nombre}" if nombre else None

    async def resolver_card_alias(self, _user_id, alias, bank=None):
        return f"card:{bank or 'generic'}:{alias}" if alias else None

    insertado_por_defecto = True

    async def upsert_transaccion(self, **kwargs):
        type(self).upserts.append(kwargs)
        transaction_id = "00000000-0000-0000-0000-000000000005"
        self.rows[transaction_id] = dict(kwargs, id=transaction_id)
        return transaction_id

    async def upsert_transaccion_con_resultado(self, *, reemplazo_plan_cuotas=None, **kwargs):
        from services.personal_data_db import ResultadoUpsertTransaccion
        transaction_id = await self.upsert_transaccion(**kwargs)
        # Migración 16-sep-26 (atomicidad): main.py ya no llama a
        # reemplazar_plan_cuotas() por separado -- va adentro del mismo
        # upsert. Si el plan falla acá (fake simula lo mismo que haría un
        # ROLLBACK real: la fila nunca queda persistida), la excepción
        # sube ANTES de devolver el resultado, igual que produciría
        # Postgres real revirtiendo la transacción completa.
        if reemplazo_plan_cuotas is not None:
            await self.reemplazar_plan_cuotas(
                user_id=kwargs.get("user_id"), transaction_id=transaction_id,
                **reemplazo_plan_cuotas,
            )
        return ResultadoUpsertTransaccion(
            transaction_id=transaction_id, insertado=type(self).insertado_por_defecto)

    async def upsert_plan_cuotas(self, **_kwargs):
        return 1

    async def reemplazar_plan_cuotas(self, **_kwargs):
        return 1

    async def actualizar_transaccion(self, _user_id, transaction_id, **cambios):
        type(self).updates.append((transaction_id, cambios))
        self.rows.setdefault(transaction_id, {}).update(cambios)
        return True

    async def obtener_transaccion(self, _user_id, transaction_id):
        return {
            "id": transaction_id,
            "amount": self.rows.get(transaction_id, {}).get("amount", type(self).amount),
            "es_compra_cuotas": type(self).es_compra_cuotas,
            "source": type(self).source,
            "occurred_on": date(2026, 12, 1),
            "tiene_plan_cuotas": type(self).tiene_plan_cuotas,
            "posted_on": type(self).posted_on,
        }

    async def marcar_papelera_por_id(self, _user_id, _transaction_id, *, restaurar=False):
        type(self).papelera.append((_transaction_id, restaurar))
        return True

    async def marcar_papelera_transaccion_por_id(self, _user_id, transaction_id):
        type(self).papelera.append((transaction_id, False))
        return True

    async def listar_transacciones(self, _user_id, *, sources, occurred_on=None, eliminadas=False):
        mes = (f"{wm._MESES[occurred_on.month - 1]}-{str(occurred_on.year)[2:]}"
               if occurred_on else None)
        salida = []
        grupos = [
            ({"gastos_bot", "sheets_gastos_bot"}, wm.HOJA_GASTOS_APP, "gastos_bot", 0, 3, 4, 5, 10),
            ({"gastos_tc", "sheets_gastos_tc"}, wm.HOJA_GASTOS_TC, "gastos_tc", 0, 3, 4, 5, 8),
            ({"mails_bna"}, "MAILS_BNA", "mails_bna", 6, 2, 3, 7, 12),
            ({"mails_santander"}, "MAILS_SANTANDER", "mails_santander", 6, 2, 3, 7, 12),
        ]
        for aliases, hoja, source, idx_mes, idx_desc, idx_monto, idx_cat, idx_estado in grupos:
            if not aliases.intersection(sources):
                continue
            try:
                rango = "A:O" if source.startswith("mails_") else ("A:M" if source == "gastos_tc" else "A:K")
                filas = fake_sheets.leer_valores_cacheados(
                    hoja, rango, value_render_option="UNFORMATTED_VALUE")
            except Exception:
                continue
            if not isinstance(filas, list):
                continue
            for numero, fila in enumerate(filas[1:], 2):
                if len(fila) <= max(idx_mes, idx_desc, idx_monto):
                    continue
                fecha = parse_fecha(fila[idx_mes])
                if not fecha:
                    continue
                mes_fila = f"{wm._MESES[fecha.month - 1]}-{str(fecha.year)[2:]}"
                if mes and mes_fila != mes:
                    continue
                borrada = len(fila) > idx_estado and str(fila[idx_estado]).strip().lower() == "papelera"
                if eliminadas is True and not borrada:
                    continue
                if eliminadas is False and borrada:
                    continue
                try:
                    monto = fake_sheets.limpiar_numero(str(fila[idx_monto]))
                except (ValueError, TypeError):
                    monto = 0
                shared_value = None
                shared_type = None
                shared_with_user_id = None
                if source == "gastos_bot":
                    tipo = str(fila[7]).strip() if len(fila) > 7 else ""
                    shared_type = {"%": "percentage", "$": "amount"}.get(tipo)
                    if shared_type and len(fila) > 8 and str(fila[8]).strip() not in ("", "-"):
                        shared_value = fake_sheets.limpiar_numero(str(fila[8]))
                    shared_with_user_id = str(fila[9]) if len(fila) > 9 and fila[9] else None
                elif source == "gastos_tc" and len(fila) > 7 and str(fila[7]).strip() not in ("", "-"):
                    shared_type = "amount"
                    shared_value = fake_sheets.limpiar_numero(str(fila[7]))
                transaction_id = f"00000000-0000-0000-0000-{numero:012d}"
                created_at = None
                if source == "gastos_bot" and len(fila) > 2 and fila[2]:
                    try:
                        created_at = datetime.strptime(str(fila[2]), "%d/%m/%Y %H:%M:%S")
                    except ValueError:
                        pass
                salida.append({
                    "id": transaction_id, "source": source, "source_ref": str(numero),
                    "occurred_on": date(fecha.year, fecha.month, 1),
                    "description": str(fila[idx_desc]), "amount": abs(monto),
                    "direction": "income" if monto < 0 else "expense", "shared_type": shared_type,
                    "shared_value": shared_value, "shared_with_user_id": shared_with_user_id,
                    "created_at": created_at, "deleted_at": datetime.now() if borrada else None,
                    "category": str(fila[idx_cat]) if len(fila) > idx_cat else "",
                    "network": str(fila[1]) if len(fila) > 1 and fila[1] else None,
                })
        return salida


class _FakeResumenStore:
    def __init__(self, _database_url):
        pass

    async def close(self):
        pass

    async def listar_periodos(self, _user_id):
        datos = fake_dashboard._leer_resumen_web()
        if not isinstance(datos, dict):
            return []
        return [date(2000 + int(m[-2:]), wm._MESES.index(m[:3]) + 1, 1)
                for m in datos.get("meses", [])]

    async def mes_activo(self, _user_id):
        # None por defecto: los tests existentes de "mes activo" ejercitan
        # el fallback a listar_periodos() sin tener que conocer este método.
        return None

    async def calcular_resumen(self, _user_id, mes, _periodo):
        datos = fake_dashboard._leer_resumen_web()
        return dict((datos or {}).get("kpis", {}).get(mes, {}))


class _FakeCategoriasStore:
    def __init__(self, _database_url):
        pass

    async def close(self):
        pass

    async def calcular_categorias(self, _user_id, periodo):
        mes = f"{wm._MESES[periodo.month - 1]}-{str(periodo.year)[2:]}"
        categorias = sorted(CATEGORIAS_BASE, key=str.casefold)
        datos = fake_dashboard._leer_categorias_web(categorias)
        if not isinstance(datos, dict):
            return {}
        meses = datos.get("meses", [])
        if mes not in meses:
            return {}
        indice = meses.index(mes)
        return {nombre: valores[indice] for nombre, valores in datos.get("series", {}).items()
                if indice < len(valores)}


class _FakeResumenProyectadoStore:
    def __init__(self, _database_url):
        pass

    async def close(self):
        pass

    async def calcular_resumen_proyectado(self, _user_id, _inicio, _meses_futuros):
        # 2-sep-26: el motor real agrupa por tarjeta (card_id/etiqueta), no
        # por red fija -- este fake sigue leyendo del shape legacy de
        # fake_sheets (compartido por muchos otros tests de este archivo)
        # pero lo reempaqueta al shape nuevo, tratando la clave de red
        # ("visa"/"mastercard") como si fuera directamente la etiqueta.
        datos = await fake_sheets.leer_resumen_proyectado()
        filas = []
        for indice, mes in enumerate(datos.get("meses", [])):
            fecha = parse_fecha(mes)
            tarjetas = []
            for clave, etiqueta in (("visa", "Visa"), ("mastercard", "Mastercard")):
                tarjeta = datos.get("tarjetas", {}).get(clave, {})
                if not tarjeta:
                    continue
                tarjetas.append({
                    "card_id": clave, "etiqueta": etiqueta,
                    **{
                        campo: tarjeta.get(campo, [0] * (indice + 1))[indice]
                        for campo in ("consumos", "cuotas", "total")
                    },
                })
            filas.append({
                "mes": fecha.isoformat(),
                "total": sum(t["total"] for t in tarjetas),
                "tarjetas": tarjetas,
            })
        return filas


class _FakeProyeccionStore:
    def __init__(self, _database_url):
        pass

    async def close(self):
        pass

    async def calcular_proyeccion(self, _user_id, _mes, _inicio, **_kwargs):
        viejo = fake_proyeccion_visual._leer_todo()
        if not isinstance(viejo, dict):
            return []
        filas = []
        for mes in viejo.get("meses", []):
            dato = viejo.get("datos", {}).get(mes, {})
            filas.append({
                "mes": parse_fecha(mes).isoformat(),
                "ingresos_total": dato.get("ingresos", 0),
                "fijos_total": dato.get("fijos", 0),
                "variable_total": dato.get("variable", 0),
                "cuotas_comprometidas": {"visa": dato.get("cuotas", 0)},
                "total_egresos": dato.get("total_egresos", 0),
                "saldo": dato.get("saldo", 0),
                "variable": dict(dato.get("top", [])),
            })
        return filas


@pytest.fixture(autouse=True)
def _postgres_personal_en_memoria(monkeypatch):
    import services.personal_data_db as personal_data_db
    import services.resumen_db as resumen_db
    import services.categorias_db as categorias_db
    import services.resumen_proyectado_db as resumen_proyectado_db
    import services.proyeccion_db as proyeccion_db

    monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://tests")
    # paneles.py (H4, séptima tajada) importa su propia copia de
    # DATABASE_URL por valor -- parchear solo wm no alcanza para las rutas
    # que ahora viven ahí (mis-pagos, adicionales, proyectado, proyección),
    # mismo patrón ya documentado para DATABASE_AUTH_ENABLED/_ledger_svc.
    monkeypatch.setattr(wpn, "DATABASE_URL", "postgresql://tests")
    _FakePersonalDataStore.upserts = []
    _FakePersonalDataStore.updates = []
    _FakePersonalDataStore.papelera = []
    _FakePersonalDataStore.amount = 5000
    _FakePersonalDataStore.es_compra_cuotas = False
    _FakePersonalDataStore.source = "gastos_bot"
    _FakePersonalDataStore.tiene_plan_cuotas = False
    _FakePersonalDataStore.posted_on = None
    _FakePersonalDataStore.insertado_por_defecto = True
    _FakePersonalDataStore.categoria_archivada_resultado = False
    monkeypatch.setattr(personal_data_db, "PersonalDataStore", _FakePersonalDataStore)
    monkeypatch.setattr(wm, "PersonalDataStore", _FakePersonalDataStore)
    monkeypatch.setattr(wm, "DetectedMovementsStore", _FakeDetectedMovementsStore)
    # servicios.py::_bot_data_fresco importa su propia copia de
    # DetectedMovementsStore (para actualizar_estado_movimiento durante
    # /deshacer, ver revertir_estado_movimiento_asociado) -- mismo patrón
    # ya documentado para DATABASE_URL/_ledger_svc: parchear solo wm no
    # alcanza para el módulo que la importó por su cuenta.
    monkeypatch.setattr(ws, "DetectedMovementsStore", _FakeDetectedMovementsStore)
    monkeypatch.setattr(wm, "agregar_palabra_diccionario", AsyncMock())
    monkeypatch.setattr(wm, "actualizar_categoria_diccionario", AsyncMock())
    monkeypatch.setattr(resumen_db, "ResumenStore", _FakeResumenStore)
    monkeypatch.setattr(categorias_db, "CategoriasStore", _FakeCategoriasStore)
    monkeypatch.setattr(resumen_proyectado_db, "ResumenProyectadoStore", _FakeResumenProyectadoStore)
    monkeypatch.setattr(proyeccion_db, "ProyeccionStore", _FakeProyeccionStore)
    monkeypatch.setattr(
        wm.mis_pagos, "alertas_para_hoy_postgres", AsyncMock(return_value=[]))


class TestBotDataFrescoConUserIdBare:
    """Onboarding Fase 1, B3 (9-sep-26): _bot_data_fresco ahora acepta un
    user_id directo (sin construir Servicios/SheetsService) para los
    callers Postgres-first de aceptar_movimiento/rechazar_movimiento.

    Regresión real encontrada en la revisión de este mismo cambio: el
    primer intento solo cubría _detected_movements_user_id (necesario
    para cargar_cambios/push_cambio/pop_cambio), pero
    revertir_estado_movimiento_asociado (services/cambios.py, llamada por
    /deshacer para devolver un movimiento a PENDIENTE) también necesita
    bot_data["sheets_service"].actualizar_estado_movimiento(...) -- con
    solo un SimpleNamespace(_detected_movements_user_id=...), esa llamada
    tira AttributeError, atrapado en silencio por el try/except
    best-effort de esa función. Resultado: tras un /deshacer, el
    movimiento quedaba CARGADO para siempre -- exactamente el bug de
    ago-14 que esa función existe para evitar. Este test ejercita la
    integración real (no un fake armado a mano), para que una futura
    edición de _bot_data_fresco no vuelva a romper esto en silencio."""

    def test_actualizar_estado_movimiento_funciona_tras_bot_data_fresco_de_user_id(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))

        bot_data = asyncio.run(ws._bot_data_fresco("user-id-postgres"))

        asyncio.run(cambios_module.revertir_estado_movimiento_asociado(
            bot_data, {"tipo": "gasto_bot", "id_mov": "mp-1"}))

        fake_sheets.actualizar_estado_movimiento.assert_awaited_once_with("mp-1", "PENDIENTE")

    def test_expone_interfaz_completa_del_motor_deshacer(self, monkeypatch):
        actualizar = AsyncMock(return_value=True)
        borrar = AsyncMock(return_value=True)
        monkeypatch.setattr(ws, "actualizar_categoria_diccionario", actualizar)
        monkeypatch.setattr(ws, "borrar_palabra_diccionario", borrar)

        identidad = asyncio.run(ws._bot_data_fresco("user-id-postgres"))["sheets_service"]

        assert identidad._detected_movements_user_id == "user-id-postgres"
        assert identidad.limpiar_numero("1.234,56") == 1235
        asyncio.run(identidad.actualizar_categoria_diccionario_bot(
            "farmacity", "Salud", "actor@ejemplo.com"))
        asyncio.run(identidad.borrar_palabra_diccionario_bot(
            "farmacity", "actor@ejemplo.com"))
        actualizar.assert_awaited_once_with("farmacity", "Salud", "actor@ejemplo.com")
        borrar.assert_awaited_once_with("farmacity", "actor@ejemplo.com")


def test_health_sin_revision(monkeypatch):
    monkeypatch.delenv("K_REVISION", raising=False)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "revision": None}


def test_health_con_revision(monkeypatch):
    monkeypatch.setenv("K_REVISION", "fincheck-00205-fsn")
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "revision": "fincheck-00205-fsn"}


def test_estado_operativo_es_agregado_y_solo_lectura(monkeypatch):
    import services.operational_status as operativo

    esperado = {
        "status": "ok", "checked_at": "2026-08-30T00:00:00+00:00",
        "components": [{"key": "database", "label": "Base de datos", "status": "ok", "detail": "Disponible"}],
        "reconciliations": [],
    }
    construir = AsyncMock(return_value=esperado)
    monkeypatch.setattr(operativo, "construir_estado_operativo", construir)
    monkeypatch.setattr(wm, "_pdf_jobs_store", lambda: None)
    anterior = wm.app.dependency_overrides.get(wm.require_ledger_user_id)
    wm.app.dependency_overrides[wm.require_ledger_user_id] = lambda: "user-1"
    try:
        respuesta = client.get("/api/estado-operativo")
    finally:
        if anterior is None:
            wm.app.dependency_overrides.pop(wm.require_ledger_user_id, None)
        else:
            wm.app.dependency_overrides[wm.require_ledger_user_id] = anterior

    assert respuesta.status_code == 200
    assert respuesta.json() == esperado
    assert construir.await_args.kwargs["user_id"] == "user-1"
    assert construir.await_args.kwargs["database_url"] == wm.DATABASE_URL


def test_headers_de_privacidad_incluyen_csp():
    r = client.get("/api/health")

    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "private, no-store"
    assert re.fullmatch(r"[a-f0-9]{16}", r.headers["x-request-id"])


def test_request_id_valido_se_propaga():
    r = client.get(
        "/api/health", headers={"X-Request-ID": "ABCDEF0123456789"},
    )

    assert r.status_code == 200
    assert r.headers["x-request-id"] == "abcdef0123456789"


def test_request_id_invalido_se_reemplaza():
    r = client.get(
        "/api/health", headers={"X-Request-ID": "../../dato-inyectado"},
    )

    assert r.status_code == 200
    assert re.fullmatch(r"[a-f0-9]{16}", r.headers["x-request-id"])
    assert r.headers["x-request-id"] != "../../dato-inyectado"


def test_error_inesperado_es_seguro_y_correlacionable(caplog, monkeypatch):
    caplog.set_level("ERROR")
    client_sin_raise = TestClient(wm.app, raise_server_exceptions=False)
    monkeypatch.setattr(
        wm, "_listar_categorias_detalle_postgres",
        AsyncMock(side_effect=Exception("detalle interno que no debe salir al cliente")),
    )

    r = client_sin_raise.get(
        "/api/categorias",
        headers={"X-Request-ID": "abcdef0123456789"},
    )

    assert r.status_code == 500
    assert r.headers["x-request-id"] == "abcdef0123456789"
    assert r.json() == {
        "detail": "Ocurrió un error inesperado. Reintentá; si continúa, informá el código.",
        "error_id": "abcdef0123456789",
    }
    assert "detalle interno" not in r.text
    assert "request_id=abcdef0123456789" in caplog.text


def test_rate_limit_devuelve_codigo_y_retry_after(monkeypatch):
    monkeypatch.setattr(wm, "WEBAPP_RATE_LIMIT_PER_MINUTE", 0)

    r = client.get("/api/health")

    assert r.status_code == 429
    assert r.json()["error_id"] == r.headers["x-request-id"]
    assert r.headers["retry-after"] == "60"


def test_escritura_rechaza_origin_externo():
    r = client.post(
        "/api/auth/logout",
        headers={"Origin": "https://evil.example.com"},
    )

    assert r.status_code == 403
    assert r.json()["detail"] == "Origen no autorizado para modificar datos."


def test_escritura_acepta_origin_local_de_desarrollo():
    r = client.post(
        "/api/auth/logout",
        headers={"Origin": "http://localhost:5173"},
    )

    assert r.status_code == 200


def test_escritura_sin_origin_sigue_permitiendo_clientes_servidor():
    r = client.post("/api/auth/logout")

    assert r.status_code == 200


def test_origen_run_app_de_otro_servicio_no_es_confiable(monkeypatch):
    monkeypatch.setattr(wm, "WEBAPP_TRUSTED_HOSTS", {"mi-sitio-firebase.web.app"})

    assert wm._origen_web_permitido("https://evil.run.app") is False


def test_origen_cloud_run_exacto_configurado_es_confiable(monkeypatch):
    monkeypatch.setattr(
        wm, "WEBAPP_TRUSTED_HOSTS", {"mi-servicio-abc123-uc.a.run.app"},
    )

    assert wm._origen_web_permitido("https://mi-servicio-abc123-uc.a.run.app") is True


def test_host_arbitrario_es_rechazado():
    r = client.get("/api/health", headers={"Host": "evil.example.com"})

    assert r.status_code == 400


def test_categorias():
    r = client.get("/api/categorias")
    assert r.status_code == 200
    assert "Supermercado" in r.json()["categorias"]
    assert {"name": "Supermercado", "is_base": True} in r.json()["detalle"]


def test_categorias_suma_las_propias_del_usuario(monkeypatch):
    # Fase D (jul-30): CATEGORIAS_BASE sigue siendo la
    # semilla -- una categoría propia agregada por un usuario secundario
    # se SUMA, no reemplaza nada.
    monkeypatch.setattr(fake_sheets, "leer_categorias_propias", AsyncMock(return_value=["Mascotas"]))
    r = client.get("/api/categorias")
    assert r.status_code == 200
    assert "Supermercado" in r.json()["categorias"]
    assert "Mascotas" in r.json()["categorias"]
    assert {"name": "Mascotas", "is_base": False} in r.json()["detalle"]


class TestResumen:
    def test_ok(self, monkeypatch):
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", lambda: {"meses": ["jul-26"], "kpis": {}})
        r = client.get("/api/resumen")
        assert r.status_code == 200
        assert r.json()["meses"] == ["jul-26"]

    def test_sin_datos_502(self, monkeypatch):
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", lambda: None)
        r = client.get("/api/resumen")
        assert r.status_code == 502


class TestResumenPostgres:
    """GET /api/resumen-postgres -- diagnóstico de Bloque 2 (ver
    services/resumen_db.py), calcula en paralelo a /api/resumen sin
    reemplazarlo. No usa DATABASE_URL local a propósito -- se
    monkeypatchea ResumenStore entero."""

    def test_ok_calcula_con_la_fecha_correcta(self, monkeypatch):
        import services.resumen_db as resumen_db_module

        instancia = AsyncMock()
        instancia.calcular_resumen = AsyncMock(return_value={"visa_bruto": 1595834})
        instancia.close = AsyncMock()
        monkeypatch.setattr(resumen_db_module, "ResumenStore", MagicMock(return_value=instancia))
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://fake")

        r = client.get("/api/resumen-postgres", params={"mes": "ago-26"})

        assert r.status_code == 200
        assert r.json() == {"visa_bruto": 1595834}
        instancia.calcular_resumen.assert_awaited_once()
        args = instancia.calcular_resumen.call_args.args
        assert args[1] == "ago-26"
        assert args[2] == date(2026, 8, 1)
        instancia.close.assert_awaited_once()

    def test_sin_database_url_503(self, monkeypatch):
        monkeypatch.setattr(wm, "DATABASE_URL", None)
        r = client.get("/api/resumen-postgres", params={"mes": "ago-26"})
        assert r.status_code == 503

    def test_dani_usa_el_mismo_motor_generico(self, monkeypatch):
        import services.resumen_db as resumen_db_module
        import services.shared_ledger_db as shared_ledger_db

        instancia = AsyncMock()
        instancia.calcular_resumen = AsyncMock(return_value={"saldo": 123})
        instancia.close = AsyncMock()
        monkeypatch.setattr(resumen_db_module, "ResumenStore", MagicMock(return_value=instancia))
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://fake")
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (
                "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee", "Daniela")
            if email == "dani@example.com" else None)
        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: "dani@example.com"
        try:
            r = client.get("/api/resumen-postgres", params={"mes": "ago-26"})
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert r.status_code == 200
        assert r.json() == {"saldo": 123}
        assert instancia.calcular_resumen.call_args.args[0] == "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"

    def test_periodo_anterior_al_corte_es_404(self, monkeypatch):
        import services.resumen_db as resumen_db_module

        instancia = AsyncMock()
        instancia.calcular_resumen = AsyncMock(side_effect=resumen_db_module.ResumenNoDisponible(
            "RESUMEN no está disponible para períodos anteriores a ago-26."))
        instancia.close = AsyncMock()
        monkeypatch.setattr(resumen_db_module, "ResumenStore", MagicMock(return_value=instancia))
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://fake")

        r = client.get("/api/resumen-postgres", params={"mes": "jul-26"})
        assert r.status_code == 404


class TestProyeccionPostgresGenerica:
    def _store(self, monkeypatch, *, resultado=None, error=None):
        import services.proyeccion_db as proyeccion_module

        instancia = AsyncMock()
        instancia.calcular_proyeccion = AsyncMock(
            return_value=resultado or [], side_effect=error)
        instancia.close = AsyncMock()
        monkeypatch.setattr(
            proyeccion_module, "ProyeccionStore", MagicMock(return_value=instancia))
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://fake")
        return instancia

    def test_usuario_secundario_aceptado(self, monkeypatch):
        import services.shared_ledger_db as shared_ledger_db

        instancia = self._store(monkeypatch, resultado=[{"mes": "2026-08-01"}])
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (
                "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee", "Daniela")
            if email == "dani@example.com" else None)
        anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: "dani@example.com"
        try:
            r = client.get("/api/proyeccion-postgres", params={"mes": "ago-26"})
        finally:
            wm.app.dependency_overrides[require_auth] = anterior
        assert r.status_code == 200
        assert instancia.calcular_proyeccion.call_args.args[0] == "ba08d6d4-088d-51f4-80e7-5fbf885bf5ee"

    def test_corte_viejo_es_404(self, monkeypatch):
        from services.resumen_db import ResumenNoDisponible
        self._store(monkeypatch, error=ResumenNoDisponible("corte"))
        assert client.get(
            "/api/proyeccion-postgres", params={"mes": "jul-26"}).status_code == 404

    def test_configuracion_incompleta_es_409(self, monkeypatch):
        from services.proyeccion_db import ProyeccionNoDisponible
        self._store(monkeypatch, error=ProyeccionNoDisponible("configurá buckets"))
        assert client.get(
            "/api/proyeccion-postgres", params={"mes": "ago-26"}).status_code == 409

    def test_panel_proyeccion_incompleta_es_409(self, monkeypatch):
        from services.proyeccion_db import ProyeccionNoDisponible
        self._store(monkeypatch, error=ProyeccionNoDisponible("configurá buckets"))
        assert client.get("/api/proyeccion").status_code == 409

    def test_panel_proyeccion_sin_resumen_es_404(self, monkeypatch):
        from services.resumen_db import ResumenNoDisponible
        self._store(monkeypatch, error=ResumenNoDisponible("corte"))
        assert client.get("/api/proyeccion").status_code == 404


class TestCategoriasPostgres:
    """GET /api/categorias-postgres -- diagnóstico de Bloque 2 (ver
    services/categorias_db.py), corre en paralelo a CATEGORÍAS real."""

    def test_ok_calcula_con_la_fecha_correcta(self, monkeypatch):
        import services.categorias_db as categorias_db_module

        instancia = AsyncMock()
        instancia.calcular_categorias = AsyncMock(return_value={"Seguros": 104247.0})
        instancia.close = AsyncMock()
        monkeypatch.setattr(categorias_db_module, "CategoriasStore", MagicMock(return_value=instancia))
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://fake")

        r = client.get("/api/categorias-postgres", params={"mes": "ago-26"})

        assert r.status_code == 200
        assert r.json() == {"Seguros": 104247.0}
        instancia.calcular_categorias.assert_awaited_once()
        args = instancia.calcular_categorias.call_args.args
        assert args[1] == date(2026, 8, 1)
        instancia.close.assert_awaited_once()

    def test_sin_database_url_503(self, monkeypatch):
        monkeypatch.setattr(wm, "DATABASE_URL", None)
        r = client.get("/api/categorias-postgres", params={"mes": "ago-26"})
        assert r.status_code == 503


class TestCuotas:
    def test_usa_postgres_y_cierra_store(self, monkeypatch):
        import services.cuotas_db as cuotas_db_module

        datos = {"meses": ["ago-26"], "mesnum": {"ago-26": 24319}, "cuotas": []}
        instancia = AsyncMock()
        instancia.leer_cuotas = AsyncMock(return_value=datos)
        instancia.close = AsyncMock()
        monkeypatch.setattr(cuotas_db_module, "CuotasStore", MagicMock(return_value=instancia))

        r = client.get("/api/cuotas")

        assert r.status_code == 200
        assert r.json() == datos
        instancia.leer_cuotas.assert_awaited_once_with("41bfbfa0-6f02-5c97-82b9-39c7f5a1de14")
        instancia.close.assert_awaited_once()

    def test_sin_database_url_503(self, monkeypatch):
        # _user_id_postgres vive en servicios.py desde H4 (7-sep-26) -- el
        # guard de "sin DATABASE_URL" chequea la copia de ESE módulo, no la
        # de main.py (que solo la usa para instanciar el store).
        monkeypatch.setattr(wm, "DATABASE_URL", None)
        monkeypatch.setattr(ws, "DATABASE_URL", None)
        assert client.get("/api/cuotas").status_code == 503


class TestCuotasPostgres:
    def test_ok_usa_actor_y_cierra_store(self, monkeypatch):
        import services.cuotas_db as cuotas_db_module

        instancia = AsyncMock()
        instancia.leer_cuotas = AsyncMock(return_value={"meses": ["ago-26"], "cuotas": []})
        instancia.close = AsyncMock()
        monkeypatch.setattr(cuotas_db_module, "CuotasStore", MagicMock(return_value=instancia))
        monkeypatch.setattr(wm, "DATABASE_URL", "postgresql://fake")

        r = client.get("/api/cuotas-postgres")

        assert r.status_code == 200
        assert r.json() == {"meses": ["ago-26"], "cuotas": []}
        instancia.leer_cuotas.assert_awaited_once_with("41bfbfa0-6f02-5c97-82b9-39c7f5a1de14")
        instancia.close.assert_awaited_once()

    def test_sin_database_url_503(self, monkeypatch):
        monkeypatch.setattr(wm, "DATABASE_URL", None)
        monkeypatch.setattr(ws, "DATABASE_URL", None)
        assert client.get("/api/cuotas-postgres").status_code == 503


class TestMesSugerido:
    """Onboarding Fase 1, "final sweep" de Depends(servicios) (9-sep-26):
    era el único uso de svc en este endpoint, mes_imputado_bna
    (services/gmail_watcher.py) ya es Postgres-only vía duck-typing
    (_database_url/_detected_movements_user_id)."""

    def test_devuelve_el_mes_calculado(self, monkeypatch):
        calculado = AsyncMock(return_value="ago-26")
        monkeypatch.setattr(wm, "mes_imputado_bna", calculado)

        r = client.get("/api/mes-sugerido", params={"tarjeta": "VISA"})

        assert r.status_code == 200
        assert r.json() == {"mes": "ago-26"}
        identidad = calculado.await_args.args[0]
        assert identidad._detected_movements_user_id == "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14"
        assert calculado.await_args.args[1] == "VISA"


class TestParaHoy:
    @pytest.fixture(autouse=True)
    def _sin_solicitudes_de_conexion(self, monkeypatch):
        svc = AsyncMock()
        svc.listar_conexiones = AsyncMock(return_value=[])
        svc.listar_recurrencias_bloqueadas = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "_ledger_svc", lambda: svc)

    def test_agrega_alertas_sin_consultar_la_cola_legacy_del_ledger(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "filas_cargas_manuales", {})
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[
            {"tipo": "vencimiento", "tarjeta": "Visa", "fecha": "2026-08-03", "dias": 1, "monto": 1000, "descripcion": ""}
        ]))
        # Onboarding Fase 1, lote 2, tajada A1 (9-sep-26): para_hoy ya no
        # pasa por svc.sheets -- llama DetectedMovementsStore/
        # oauth_connections directo, sin depender de USUARIOS_WEBAPP.
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[{"id": "mp-1"}])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": False}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        r = client.get("/api/para-hoy")
        assert r.status_code == 200
        # 2, no 3: gmail:False acá es "nunca conectado" (default de
        # fake_sheets.conexiones_rotas=[]), no una conexión rota -- eso no es
        # urgente (se resuelve tranquilo desde Ajustes). Solo lo que aparece
        # en conexiones_rotas (reauth_required) suma al total, ver el test de
        # abajo (1-sep-26, pedido de Martin: revierte ago-26 para ESE caso).
        assert r.json()["total"] == 2
        assert r.json()["conexiones"] == {"mp": True, "gmail": False}
        assert r.json()["conexiones_rotas"] == []
        assert "sincronizaciones_pendientes" not in r.json()

    def test_conexion_rota_de_verdad_si_suma_al_total_y_aparece_en_el_payload(self, monkeypatch):
        # 1-sep-26, pedido explícito de Martin: a diferencia de "nunca
        # conectado" (test de arriba), una conexión que ESTABA andando y se
        # rompió (reauth_required) sí es urgente y sí tiene que aparecer acá
        # -- significa que dejamos de leer gastos reales sin que el usuario
        # se entere. Para TODOS los usuarios, no solo Martin por Telegram.
        monkeypatch.setattr(fake_sheets, "filas_cargas_manuales", {})
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": False}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=["gmail"]))

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert r.json()["total"] == 1
        assert r.json()["conexiones_rotas"] == ["gmail"]

    def test_solicitud_de_conexion_recibida_pendiente_suma_al_total(self, monkeypatch):
        # 29-sep-26 (auditoría UX): quien recibe la solicitud no se enteraba
        # hasta entrar a Ajustes. Solo cuentan las RECIBIDAS y PENDIENTES.
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": True}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        svc = AsyncMock()
        svc.listar_conexiones = AsyncMock(return_value=[
            {"id": "c1", "rol": "recibido", "status": "pending", "actor_name": "Martin", "placeholder_name": "Daniela"},
            {"id": "c2", "rol": "enviado", "status": "pending", "actor_name": "Martin", "placeholder_name": "Bea"},
            {"id": "c3", "rol": "recibido", "status": "accepted", "actor_name": "Martin", "placeholder_name": "Papa"},
        ])
        svc.listar_recurrencias_bloqueadas = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "_ledger_svc", lambda: svc)

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert r.json()["solicitudes_conexion"] == [
            {"id": "c1", "actor_name": "Martin", "placeholder_name": "Daniela"}]
        assert r.json()["total"] == 1

    def test_recurrencia_bloqueada_por_periodo_cerrado_suma_al_total(self, monkeypatch):
        # 8-oct-26 (auditoría): el materializador omite en silencio una serie
        # cuyo próximo mes está cerrado; Hoy tiene que avisarlo.
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": True}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        svc = AsyncMock()
        svc.listar_conexiones = AsyncMock(return_value=[])
        svc.listar_recurrencias_bloqueadas = AsyncMock(return_value=[])
        svc.listar_recurrencias_bloqueadas = AsyncMock(return_value=[
            {"id": "rec-1", "descripcion": "Expensas", "periodo": "dic-26"}])
        monkeypatch.setattr(wm, "_ledger_svc", lambda: svc)

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert r.json()["recurrencias_bloqueadas"] == [
            {"id": "rec-1", "descripcion": "Expensas", "periodo": "dic-26"}]
        assert r.json()["total"] == 1

    def test_recurrencias_bloqueadas_caida_se_distingue_de_no_hay_nada(self, monkeypatch):
        # Hallazgo de auditoría (11-oct-26): antes, si listar_recurrencias_
        # bloqueadas tiraba, _gather_tolerante lo reemplazaba por [] -- Hoy
        # mostraba exactamente lo mismo que "no hay ninguna serie
        # detenida", aunque en realidad no se pudo ni chequear.
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": True}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        svc = AsyncMock()
        svc.listar_conexiones = AsyncMock(return_value=[])
        svc.listar_recurrencias_bloqueadas = AsyncMock(side_effect=RuntimeError("boom"))
        monkeypatch.setattr(wm, "_ledger_svc", lambda: svc)

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert r.json()["recurrencias_bloqueadas"] == []
        assert r.json()["secciones_degradadas"] == ["recurrencias_bloqueadas"]
        # El total no cuenta la sección caída como "cero pendientes" ni
        # como urgencia inventada -- solo refleja lo que sí se pudo leer.
        assert r.json()["total"] == 0

    def test_cargas_manuales_pendientes_avisa_por_todo_concepto_activo(self, monkeypatch):
        # 3-sep-26, pedido de Martin ("estaría bueno sumarlo a Hoy si está
        # pendiente"): TODO concepto self-service activo del usuario cuenta
        # acá, no una lista fija -- ver main.py::para_hoy. El reader
        # Postgres resuelve los conceptos en batch: una sola query, sin
        # ninguna lectura de Sheets.
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": True}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[
            {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
            {"concept": "depto", "label": "Depto", "bucket": "fijo"},
        ])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        store = AsyncMock()
        store.leer_estados = AsyncMock(return_value={
            "sueldo": {"concept": "sueldo", "amount": 100000, "confirmed": True},
        })
        monkeypatch.setattr(wcg, "ManualChargesStore", MagicMock(return_value=store))
        # 31-oct-26: el mes a chequear es el activo de RESUMEN (el mismo que
        # abre Mis Pagos), no el calendario.
        monkeypatch.setattr(wm, "_mes_mas_reciente_postgres", AsyncMock(return_value="nov-26"))

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        body = r.json()
        assert body["cargas_manuales_pendientes"] == ["depto"]
        assert body["cargas_manuales_mes"] == "nov-26"
        assert body["total"] == 1
        store.leer_estados.assert_awaited_once_with(
            user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14",
            concepts=["sueldo", "depto"], period="nov-26")

    def _para_hoy_base(self, monkeypatch):
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": True, "gmail": True}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        svc = AsyncMock()
        svc.listar_conexiones = AsyncMock(return_value=[])
        svc.listar_recurrencias_bloqueadas = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "_ledger_svc", lambda: svc)

    def test_cargas_manuales_caida_no_tumba_hoy(self, monkeypatch):
        # Síntesis de auditorías 3-nov-26: las cargas manuales corrían fuera
        # de _gather_tolerante -- una excepción ahí devolvía 500.
        self._para_hoy_base(monkeypatch)
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(side_effect=RuntimeError("boom"))
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert r.json()["cargas_manuales_pendientes"] == []
        assert r.json()["secciones_degradadas"] == ["cargas_manuales"]

    def test_mes_activo_caido_usa_calendario_y_lo_declara(self, monkeypatch):
        self._para_hoy_base(monkeypatch)
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        monkeypatch.setattr(wm, "_mes_mas_reciente_postgres", AsyncMock(side_effect=RuntimeError("boom")))

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert r.json()["cargas_manuales_mes"] == wm.mes_actual().lower()
        assert r.json()["secciones_degradadas"] == ["mes_activo"]

    def test_mis_pagos_sin_resumen_usa_mes_calendario(self, monkeypatch):
        # 3-nov-26: sin ningún resumen, mes_financiero es None y Mis Pagos
        # recibía None -> ValueError -> sección siempre degradada.
        self._para_hoy_base(monkeypatch)
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        monkeypatch.setattr(wm, "_mes_mas_reciente_postgres", AsyncMock(return_value=None))
        alertas = AsyncMock(return_value=[])
        monkeypatch.setattr(wm.mis_pagos, "alertas_para_hoy_postgres", alertas)

        r = client.get("/api/para-hoy")

        assert r.status_code == 200
        assert alertas.await_args.args[2] == wm.mes_actual().lower()
        assert r.json()["secciones_degradadas"] == []

    def test_funciona_para_un_usuario_fuera_de_usuarios_webapp(self, monkeypatch):
        """Criterio de aceptación de la tajada A1 (onboarding Fase 1, lote 2,
        9-sep-26): un usuario Postgres-only, que NO figura en USUARIOS_WEBAPP
        (ver config.py), tiene que poder usar /api/para-hoy igual -- antes
        Depends(servicios) exigía esa entrada y devolvía 409 (_config_de,
        webapp/backend/servicios.py). No se toca USUARIOS_WEBAPP acá a
        propósito: si el endpoint todavía dependiera de él, este test
        fallaría con 409 tal cual está el entorno de test real."""
        import services.shared_ledger_db as shared_ledger_db
        from config import USUARIOS_WEBAPP

        email_nuevo = "nueva-sin-sheet@ejemplo.com"
        user_id_nuevo = "11111111-1111-1111-1111-111111111111"
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (user_id_nuevo, "Nueva") if email == email_nuevo else None)
        monkeypatch.setattr(wm, "_mes_mas_reciente_postgres", AsyncMock(return_value="sep-26"))
        monkeypatch.setattr(wm, "_leer_vencimientos_para_hoy_postgres", AsyncMock(return_value=[]))
        movimientos_store = AsyncMock()
        movimientos_store.pendientes = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=movimientos_store))
        monkeypatch.setattr(wm, "estado_conexiones", AsyncMock(return_value={"mp": False, "gmail": False}))
        monkeypatch.setattr(wm, "conexiones_rotas", AsyncMock(return_value=[]))
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))

        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
        try:
            r = client.get("/api/para-hoy")
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert r.status_code == 200
        assert email_nuevo not in USUARIOS_WEBAPP

    def test_ventana_de_fechas_es_siete_antes_y_tres_despues(self, monkeypatch):
        instancia = AsyncMock()
        instancia.alertas_tarjetas = AsyncMock(return_value=[
            {"tipo": "vencimiento", "tarjeta": "MC", "fecha": "2026-07-30", "dias": -3,
             "monto": 200, "descripcion": ""},
            {"tipo": "vencimiento", "tarjeta": "Visa", "fecha": "2026-08-09", "dias": 7,
             "monto": 100, "descripcion": ""},
        ])
        monkeypatch.setattr(wm, "ResumenStore", MagicMock(return_value=instancia))
        alertas = asyncio.run(wm._leer_vencimientos_para_hoy_postgres(
            "user-id", datetime(2026, 8, 2).date()))
        assert [a["tarjeta"] for a in alertas] == ["MC", "Visa"]


class TestDashboardCategorias:
    def test_usa_lector_especifico(self, monkeypatch):
        datos = {"meses": ["ago-26"], "series": {"Hogar": [100]}}
        lector = MagicMock(return_value=datos)
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["ago-26"], "kpis": {},
        }))
        monkeypatch.setattr(fake_dashboard, "_leer_categorias_web", lector)
        r = client.get("/api/dashboard/categorias")
        assert r.status_code == 200
        assert r.json()["meses"] == ["ago-26"]
        assert r.json()["series"] == {"Hogar": [100]}
        lector.assert_called_once_with(sorted(CATEGORIAS_BASE, key=str.casefold))


def test_conexiones_estado_en_una_sola_llamada(monkeypatch):
    # Onboarding Fase 1, lote 2, tajada D2/D3 (9-sep-26): ya no pasa por
    # svc.sheets -- services.oauth_connections.estado_conexiones directo.
    lector = AsyncMock(return_value={"mp": True, "gmail": False})
    monkeypatch.setattr(woc, "_estado_conexiones_pg", lector)
    r = client.get("/api/conexiones/estado")
    assert r.status_code == 200
    assert r.json() == {"mp": True, "gmail": False}
    lector.assert_awaited_once_with("martin@example.com")


def test_los_3_estados_de_conexion_funcionan_para_un_usuario_fuera_de_usuarios_webapp(monkeypatch):
    """Criterio de aceptación de la tajada D2/D3: /api/mp/estado,
    /api/gmail/estado y /api/conexiones/estado ya no dependen de
    Depends(servicios)/USUARIOS_WEBAPP."""
    from config import USUARIOS_WEBAPP

    email_nuevo = "nueva-sin-sheet@ejemplo.com"
    monkeypatch.setattr(woc, "leer_conexion", AsyncMock(return_value=None))
    monkeypatch.setattr(woc, "_estado_conexiones_pg", AsyncMock(return_value={"mp": False, "gmail": False}))

    override_anterior = wm.app.dependency_overrides.get(require_auth)
    wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
    try:
        r1 = client.get("/api/mp/estado")
        r2 = client.get("/api/gmail/estado")
        r3 = client.get("/api/conexiones/estado")
    finally:
        wm.app.dependency_overrides[require_auth] = override_anterior

    assert (r1.status_code, r2.status_code, r3.status_code) == (200, 200, 200)
    assert email_nuevo not in USUARIOS_WEBAPP


class TestCrearGasto:
    @pytest.fixture(autouse=True)
    def _diccionario_postgres_defaults(self, monkeypatch):
        # crear_gasto (webapp/backend/gastos.py) llama directo a
        # services.personal_data_mirror (onboarding Fase 1, "final sweep"
        # de Depends(servicios), 9-sep-26) -- default inerte para no
        # romper los tests que no les importa esto; los que sí lo
        # necesitan lo overridean puntualmente.
        monkeypatch.setattr(wg, "cargar_diccionario_bot", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "agregar_palabra_diccionario", AsyncMock())
        monkeypatch.setattr(wg, "actualizar_categoria_diccionario", AsyncMock())

    def _payload(self, **overrides):
        base = {
            "mes": "jul-26", "medio_pago": "Efectivo", "descripcion": "verduleria",
            "monto": "8000", "categoria": "Supermercado", "compartido": False,
        }
        base.update(overrides)
        return base

    def test_con_categoria_no_llama_claude(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=8000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=5))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))  # no tocar CAMBIOS_PENDIENTES real
        monkeypatch.setattr(wg, "push_cambio", AsyncMock())
        claude_mock = AsyncMock()
        monkeypatch.setattr(ws.claude, "clasificar_gasto", claude_mock)

        r = client.post("/api/gastos", json=self._payload())

        assert r.status_code == 200
        body = r.json()
        assert body == {
            "fila": "00000000-0000-0000-0000-000000000005", "monto": 8000,
            "categoria": "Supermercado", "metodo": "manual",
            "palabra_candidata": None, "compartido_valor_final": 0.0,
            "advertencia": None,
        }
        claude_mock.assert_not_awaited()
        assert _FakePersonalDataStore.upserts[-1]["source"] == "gastos_bot"
        assert _FakePersonalDataStore.upserts[-1]["payment_rail"] == "cash"
        assert _FakePersonalDataStore.upserts[-1]["card_id"] is None
        # /deshacer (13-sep-26): un alta manual insertada de cero SIEMPRE
        # empuja su propia entrada de undo, tipo "gasto_bot" -- mismo tipo
        # que ya archiva handlers/deshacer.py.
        wg.push_cambio.assert_awaited_once()
        cambio = wg.push_cambio.await_args.args[1]
        assert cambio["tipo"] == "gasto_bot"
        assert cambio["transaction_id"] == "00000000-0000-0000-0000-000000000005"

    def test_tarjeta_manual_conserva_medio_y_card_id(self):
        r = client.post("/api/gastos", json=self._payload(
            medio_pago="Tarjeta (Visa)", descripcion="Compra con Visa"))

        assert r.status_code == 200
        creado = _FakePersonalDataStore.upserts[-1]
        assert creado["payment_rail"] == "credit_card"
        assert creado["card_id"] == "card:BNA:VISA"

    def test_tarjeta_manual_no_hardcodea_que_redes_existen(self):
        """14-sep-26, auditoría cruzada: antes solo "Tarjeta (Visa)"/
        "Tarjeta (Mastercard)" resolvían card_id -- cualquier otra tarjeta
        que el usuario ya tenga cargada (ej. Amex) quedaba sin resolver.
        Ahora extrae la red del texto entre paréntesis sin lista fija."""
        r = client.post("/api/gastos", json=self._payload(
            medio_pago="Tarjeta (Amex)", descripcion="Compra con Amex"))

        assert r.status_code == 200
        creado = _FakePersonalDataStore.upserts[-1]
        assert creado["card_id"] == "card:BNA:AMEX"

    def test_idempotency_key_se_usa_como_source_ref(self):
        # Bug real (3-sep-26): sin esto, un doble-submit (doble click,
        # reintento de red) generaba un source_ref aleatorio cada vez y
        # nunca podia disparar el ON CONFLICT -- creaba dos gastos iguales
        # en vez de que el reintento actualizara el primero.
        r = client.post("/api/gastos", json=self._payload(idempotency_key="clave-fija-123"))

        assert r.status_code == 200
        assert _FakePersonalDataStore.upserts[-1]["source_ref"] == "app:clave-fija-123"

    def test_sin_idempotency_key_sigue_generando_una_aleatoria(self):
        # Retrocompatibilidad: un frontend viejo que todavia no manda la
        # clave no debe romperse.
        r1 = client.post("/api/gastos", json=self._payload())
        r2 = client.post("/api/gastos", json=self._payload())

        assert r1.status_code == 200 and r2.status_code == 200
        refs = [u["source_ref"] for u in _FakePersonalDataStore.upserts[-2:]]
        assert refs[0] != refs[1]
        assert all(ref.startswith("app:") for ref in refs)

    def test_sin_categoria_clasifica_local(self, monkeypatch):
        monkeypatch.setattr(wg, "cargar_diccionario_bot", AsyncMock(return_value={}))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={
            "categoria": "Farmacia", "metodo": "local", "palabra_candidata": None,
        }))
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=5000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=9))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock())

        r = client.post("/api/gastos", json=self._payload(categoria=None, descripcion="farmacity"))

        assert r.status_code == 200
        assert r.json()["categoria"] == "Farmacia"
        assert r.json()["metodo"] == "local"

    def test_sin_match_devuelve_422(self, monkeypatch):
        monkeypatch.setattr(wg, "cargar_diccionario_bot", AsyncMock(return_value={}))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={
            "categoria": None, "metodo": "sin_match", "palabra_candidata": "xyz",
        }))

        r = client.post("/api/gastos", json=self._payload(categoria=None, descripcion="xyz raro"))

        assert r.status_code == 422
        assert r.json()["detail"]["error"] == "sin_categoria"
        assert r.json()["detail"]["palabra_candidata"] == "xyz"

    def test_categoria_invalida_del_clasificador_no_se_escribe(self, monkeypatch):
        monkeypatch.setattr(wg, "cargar_diccionario_bot", AsyncMock(return_value={}))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={
            "categoria": "Categoria borrada", "metodo": "local", "palabra_candidata": None,
        }))
        guardar = AsyncMock()
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", guardar)

        r = client.post("/api/gastos", json=self._payload(categoria=None, descripcion="comercio viejo"))

        assert r.status_code == 422
        assert r.json()["detail"]["error"] == "categoria_archivada"
        assert r.json()["detail"]["categoria"] == "Categoria borrada"
        guardar.assert_not_awaited()

    def test_categoria_archivada_del_diccionario_pide_reactivar(self, monkeypatch):
        monkeypatch.setattr(wg, "cargar_diccionario_bot", AsyncMock(return_value={}))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={
            "categoria": "Desconocido", "categoria_invalida": "Mascotas",
            "metodo": "local", "palabra_candidata": None,
        }))
        guardar = AsyncMock()
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", guardar)

        r = client.post("/api/gastos", json=self._payload(categoria=None, descripcion="veterinaria"))

        assert r.status_code == 422
        assert r.json()["detail"] == {
            "error": "categoria_archivada", "categoria": "Mascotas",
            "mensaje": "La categoría 'Mascotas' está archivada.",
        }
        guardar.assert_not_awaited()

    def test_categoria_invalida_422(self):
        r = client.post("/api/gastos", json=self._payload(categoria="NoExiste"))
        assert r.status_code == 422

    def test_mes_invalido_422_no_500(self, monkeypatch):
        r = client.post("/api/gastos", json=self._payload(mes="noesunmes"))

        assert r.status_code == 422
        assert "mes" in r.json()["detail"].lower()

    def test_ensena_el_diccionario_con_descripcion_nueva(self, monkeypatch):
        # Bug real (ago-11, encontrado auditando la misma familia de bugs
        # que Registros/transferencias esta sesión): "Cargar gasto" nunca
        # enseñaba nada al diccionario, a diferencia de aceptar un
        # movimiento en Registros o de cargar por texto libre en Telegram
        # (origen "manual_nueva"). Martin tipeaba un comercio nuevo, elegía
        # categoría, y el mes siguiente volvía a pedírsela.
        monkeypatch.setattr(wg, "cargar_diccionario_bot", AsyncMock(return_value={}))
        agregar_mock = AsyncMock()
        monkeypatch.setattr(wg, "agregar_palabra_diccionario", agregar_mock)
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=8000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=5))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock())

        r = client.post("/api/gastos", json=self._payload(descripcion="Kiosco Don Pepe", categoria="Transportes"))

        assert r.status_code == 200
        agregar_mock.assert_awaited_once_with(
            "kiosco don pepe", "Transportes", "martin@example.com")

    def test_no_reescribe_si_ya_estaba_aprendida_con_la_misma_categoria(self, monkeypatch):
        monkeypatch.setattr(wg, "cargar_diccionario_bot",
                             AsyncMock(return_value={"verduleria": "Supermercado"}))
        agregar_mock, actualizar_mock = AsyncMock(), AsyncMock()
        monkeypatch.setattr(wg, "agregar_palabra_diccionario", agregar_mock)
        monkeypatch.setattr(wg, "actualizar_categoria_diccionario", actualizar_mock)
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=8000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=5))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock())

        r = client.post("/api/gastos", json=self._payload(categoria="Supermercado"))

        assert r.status_code == 200
        agregar_mock.assert_not_awaited()
        actualizar_mock.assert_not_awaited()

    def test_corrige_la_categoria_aprendida_si_cambio(self, monkeypatch):
        monkeypatch.setattr(wg, "cargar_diccionario_bot",
                             AsyncMock(return_value={"verduleria": "Hogar"}))
        actualizar_mock = AsyncMock()
        monkeypatch.setattr(wg, "actualizar_categoria_diccionario", actualizar_mock)
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=8000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=5))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock())

        r = client.post("/api/gastos", json=self._payload(categoria="Supermercado"))

        assert r.status_code == 200
        actualizar_mock.assert_awaited_once_with(
            "verduleria", "Supermercado", "martin@example.com")

    def test_compartido_default_50_porciento(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=20000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=3))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wg, "push_cambio", push_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={"id": "exp-manual-1", "recurrente": False, "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)

        r = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID))

        assert r.status_code == 200
        assert r.json()["compartido_valor_final"] == 10000.0
        assert _FakePersonalDataStore.upserts[-1]["shared_type"] == "percentage"
        assert _FakePersonalDataStore.upserts[-1]["shared_value"] == 10000
        assert _FakePersonalDataStore.upserts[-1]["shared_with_user_id"] == SHARED_USER_ID
        # Hallazgo de auditoría (13-sep-26): antes de este fix, "compartido"
        # solo quedaba en la transacción personal -- nunca movía la deuda
        # real en fincheck.shared_expenses. Ahora reusa el mismo camino que
        # aceptar_movimiento (compartir_movimiento_pendiente).
        ledger_mock.assert_awaited_once()
        _, kwargs = ledger_mock.await_args
        assert kwargs["compartido_con"] == SHARED_USER_ID
        assert kwargs["valor_compartido"] == 10000.0
        assert kwargs["monto_total"] == 20000.0
        assert kwargs["recurrencia_tipo"] == "unico"
        # Dos entradas de /deshacer agrupadas (gasto_bot + ledger_mov_pg),
        # mismo _grupo -- un solo /deshacer revierte las dos juntas.
        assert push_mock.await_count == 2
        cambios = [call.args[1] for call in push_mock.await_args_list]
        tipos = {c["tipo"] for c in cambios}
        assert tipos == {"gasto_bot", "ledger_mov_pg"}
        # push_cambio (mockeado acá) es quien agrega "_grupo" al cambio real
        # -- lo que este endpoint le pasa es el kwarg `grupo`, mismo valor
        # en ambas llamadas para que /deshacer las revierta juntas.
        grupos = {call.kwargs.get("grupo") for call in push_mock.await_args_list}
        assert len(grupos) == 1 and None not in grupos

    def test_compartido_ledger_falla_devuelve_502_pero_conserva_el_gasto_personal(self, monkeypatch):
        # El gasto personal ya se confirmó cuando se intenta compartir --
        # a diferencia de aceptar_movimiento (que tiene una fila en
        # MOVIMIENTOS DETECTADOS donde guardar un ledger_pendiente para
        # reintentar más tarde), "Cargar gasto" no tiene ese lugar: si el
        # ledger falla, hay que decirlo en vez de devolver éxito en
        # silencio (el bug original que esto corrige).
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=20000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=3))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wg, "push_cambio", push_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente",
                             AsyncMock(side_effect=RuntimeError("ledger caído (simulado)")))

        r = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID))

        assert r.status_code == 502
        assert "no pude registrar la parte compartida" in r.json()["detail"].lower()
        # El gasto personal ya quedó grabado y con su propia entrada de
        # undo antes de intentar el ledger -- no se pierde.
        assert _FakePersonalDataStore.upserts[-1]["shared_with_user_id"] == SHARED_USER_ID
        push_mock.assert_awaited_once()
        assert push_mock.await_args.args[1]["tipo"] == "gasto_bot"

    def test_compartido_contraparte_sin_relacion_activa_propaga_404(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=20000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=3))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock())
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        from fastapi import HTTPException as _HTTPException
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente",
                             AsyncMock(side_effect=_HTTPException(status_code=404, detail="sin relacion")))

        r = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID))

        assert r.status_code == 404

    def test_compartido_retry_mismo_idempotency_key_no_duplica_ledger(self, monkeypatch):
        # resultado.insertado=False simula el retry: el upsert de la
        # transacción personal pisó la fila existente (ON CONFLICT) en vez
        # de insertar de cero -- no debe empujarse una segunda entrada de
        # /deshacer para el gasto. compartir_movimiento_pendiente, con el
        # bug de contrato ya corregido (creado_ahora real), tampoco debe
        # empujar una segunda para el ledger.
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=20000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=3))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wg, "push_cambio", push_mock)
        monkeypatch.setattr(_FakePersonalDataStore, "insertado_por_defecto", False)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={"id": "exp-manual-1", "recurrente": False, "creado_ahora": False})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)

        r = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID,
            idempotency_key="retry-compartido-1"))

        assert r.status_code == 200
        ledger_mock.assert_awaited_once()
        push_mock.assert_not_awaited()

    def test_reintento_tras_502_del_ledger_agrupa_undo_con_el_mismo_grupo(self, monkeypatch):
        # Hallazgo real (14-oct-26, auditoría cruzada Claude+Codex): `grupo`
        # se generaba con secrets.token_hex(4) en cada intento -- un
        # reintento con el mismo idempotency_key (tras el 502 de
        # test_compartido_ledger_falla_devuelve_502_pero_conserva_el_gasto_
        # personal) terminaba con el push_cambio de "gasto_bot" del primer
        # intento en un grupo distinto al de "ledger_mov_pg" del segundo --
        # /deshacer ya no revertía las dos entradas juntas.
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=20000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=3))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wg, "push_cambio", push_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente",
                             AsyncMock(side_effect=RuntimeError("ledger caído (simulado)")))

        # Intento 1: el gasto personal se confirma e inserta su propio
        # push_cambio ("gasto_bot"); el ledger falla antes de escribir nada
        # -> 502, el frontend pide reintentar con el mismo idempotency_key.
        r1 = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID,
            idempotency_key="retry-grupo-1"))
        assert r1.status_code == 502
        push_mock.assert_awaited_once()
        grupo_gasto = push_mock.await_args.kwargs.get("grupo")
        assert push_mock.await_args.args[1]["tipo"] == "gasto_bot"
        assert grupo_gasto is not None

        # Intento 2 (mismo idempotency_key): el upsert pisa la fila
        # existente (insertado=False) -> no repite el push_cambio del
        # gasto; el ledger ahora sí escribe (creado_ahora=True) y empuja su
        # propio push_cambio ("ledger_mov_pg"). Debe compartir el MISMO
        # grupo que el del intento 1 para que /deshacer las revierta juntas.
        monkeypatch.setattr(_FakePersonalDataStore, "insertado_por_defecto", False)
        ledger_mock = AsyncMock(return_value={"id": "exp-manual-1", "recurrente": False, "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)

        r2 = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID,
            idempotency_key="retry-grupo-1"))
        assert r2.status_code == 200
        assert push_mock.await_count == 2
        segunda_llamada = push_mock.await_args
        assert segunda_llamada.args[1]["tipo"] == "ledger_mov_pg"
        assert segunda_llamada.kwargs.get("grupo") == grupo_gasto

    def test_falla_push_cambio_del_gasto_personal_devuelve_200_con_advertencia(self, monkeypatch):
        """14-sep-26, auditoría cruzada, residual de los Hallazgos 1/5 del
        13-sep-26: el gasto YA está guardado cuando este push_cambio corre
        -- un 500 acá mentiría sobre el estado real. Best-effort a
        propósito (ver AGENTS.md/decisión de Martin): no hay reconciliación
        en background, solo se avisa."""
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=8000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=5))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock(side_effect=ConnectionError("Postgres caído (simulado)")))

        r = client.post("/api/gastos", json=self._payload())

        assert r.status_code == 200
        body = r.json()
        assert body["fila"] == "00000000-0000-0000-0000-000000000005"
        assert body["advertencia"] == "El gasto se guardó, pero no quedó en /deshacer."

    def test_falla_push_cambio_del_ledger_devuelve_200_con_advertencia(self, monkeypatch):
        """Mismo criterio, para el segundo push_cambio (undo del lado del
        ledger) -- a esta altura tanto el gasto como la deuda compartida ya
        se escribieron de verdad."""
        monkeypatch.setattr(fake_sheets, "guardar_gasto_bot", AsyncMock(return_value=20000))
        monkeypatch.setattr(fake_sheets, "encontrar_fila_gasto", AsyncMock(return_value=3))
        monkeypatch.setattr(wg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wg, "push_cambio", AsyncMock(
            side_effect=[None, ConnectionError("Postgres caído (simulado)")]))
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", AsyncMock(
            return_value={"id": "exp-manual-1", "recurrente": False, "creado_ahora": True}))

        r = client.post("/api/gastos", json=self._payload(
            monto="20000", compartido=True, compartido_con=SHARED_USER_ID))

        assert r.status_code == 200
        body = r.json()
        assert body["advertencia"] == "El gasto y la deuda compartida se guardaron, pero la deuda no quedó en /deshacer."
        assert _FakePersonalDataStore.upserts[-1]["shared_with_user_id"] == SHARED_USER_ID


class TestListarGastos:
    def test_filtra_por_mes_y_parsea_columnas(self, monkeypatch):
        ws = MagicMock()
        ws.get.return_value = [
            ["header"],
            ["jul-26", "Efectivo", "12/08/2026 09:30:15", "Verduleria", "8.000,00", "Supermercado", "raw", "%", "4.000,00", SHARED_USER_ID],
            ["jul-26", "Bna", "ts", "Odontologo", "170.000,00", "Trámites", "raw", "No", "-", ""],
            ["ago-26", "Efectivo", "ts", "Otro mes", "1.000,00", "Hogar", "raw", "", "", ""],
        ]
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", lambda *_args, **_kwargs: ws.get.return_value)

        r = client.get("/api/gastos", params={"mes": "jul-26"})

        assert r.status_code == 200
        filas = r.json()
        assert len(filas) == 2
        assert filas[0]["fila"] == "00000000-0000-0000-0000-000000000002"
        assert filas[0]["descripcion"] == "Verduleria"
        assert filas[0]["monto"] == 8000
        assert filas[0]["compartido_con"] == SHARED_USER_ID
        assert filas[0]["timestamp"] == "2026-08-12T09:30:15"
        # "-" es el placeholder real que guarda guardar_gasto_bot para "no
        # compartido" -- no debe intentar convertirse a número (bug real,
        # ago-10: reventaba /api/gastos con "No se pudo convertir '-'...").
        assert filas[1]["compartido_valor"] is None

    def test_transferencia_recibida_vuelve_con_monto_negativo(self, monkeypatch):
        # Bug real (auditoría 5-sep-26): fincheck.transactions guarda amount
        # siempre positivo y el signo en direction ("income"/"expense");
        # main.py releía "amount" sin consultar "direction" y una
        # transferencia recibida volvía como gasto positivo en
        # /api/gastos, /api/gastos-tc, /api/mails, /api/papelera y
        # /api/movimientos/buscar. Este test simula un monto negativo en la
        # fila fuente (igual que _FakePersonalDataStore.listar_transacciones
        # lo traduce a amount positivo + direction="income") y verifica que
        # el GET reconstruya el signo.
        ws = MagicMock()
        ws.get.return_value = [
            ["header"],
            ["jul-26", "Transferencia", "ts", "Transferencia recibida", "-8.800,00", "Ingresos", "", "-"],
        ]
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", lambda *_args, **_kwargs: ws.get.return_value)

        r = client.get("/api/gastos", params={"mes": "jul-26"})

        assert r.status_code == 200
        filas = r.json()
        assert filas[0]["descripcion"] == "Transferencia recibida"
        assert filas[0]["monto"] == -8800


class TestListarGastosTC:
    def test_filtra_por_mes_y_maneja_guion_como_sin_compartido(self, monkeypatch):
        ws = MagicMock()
        ws.get.return_value = [
            ["header"],
            ["jul-26", "VISA", "242150*", "MERPAGO*CASLA", "12.110", "Club", "", "-"],
            ["jul-26", "VISA", "951218*", "DLO*Suplementacion", "44.111", "Farmacia", "", "20.000"],
            ["ago-26", "VISA", "999999*", "Otro mes", "1.000", "Hogar", "", "-"],
        ]
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", lambda *_args, **_kwargs: ws.get.return_value)

        r = client.get("/api/gastos-tc", params={"mes": "jul-26"})

        assert r.status_code == 200
        filas = r.json()
        assert len(filas) == 2
        assert filas[0]["compartido_valor"] is None
        assert filas[1]["compartido_valor"] == 20000
        assert filas[1]["compartido_tipo"] == "$"
        assert filas[0]["medio"] == "VISA"
        assert filas[0]["timestamp"] is None


class TestBuscarMovimientos:
    def test_busca_historico_en_todas_las_fuentes_y_totaliza(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_categorias_propias",
                            AsyncMock(return_value=["Entretenimiento", "Supermercado"]))
        datos = {
            wm.HOJA_GASTOS_APP: [
                ["Mes", "Medio", "Timestamp", "Descripcion", "Monto", "Categoria"],
                ["jul-26", "Efectivo", "01/07/2026 10:00:00", "Netflix", "10.000", "Entretenimiento"],
                ["ago-26", "Efectivo", "", "Verduleria", "5.000", "Supermercado"],
            ],
            wm.HOJA_GASTOS_TC: [
                ["Mes", "Tarjeta", "Op", "Descripcion", "Monto", "Categoria"],
                ["ago-26", "VISA", "1", "NETFLIX.COM", "12.000", "Entretenimiento", "", "-"],
            ],
            "MAILS_BNA": [
                ["Fecha", "Tipo", "Comercio", "Monto", "Ult4", "Cuotas", "Mes", "Categoria"],
                ["01/09/2026", "VISA", "Netflix anticipado", "13.000", "1234", "1", "01/09/2026", "Entretenimiento", "mail-1", "No", "0", ""],
            ],
        }
        monkeypatch.setattr(
            fake_sheets, "leer_valores_cacheados",
            lambda hoja, *_args, **_kwargs: datos[hoja],
        )

        r = client.get("/api/movimientos/buscar", params={"texto": "netflix", "fuente": "todas"})

        assert r.status_code == 200
        body = r.json()
        # sep-26 (mail) entra como fallback: ese mes no tiene nada todavía en
        # GASTOS TC (que solo tiene ago-26), así que "todas" no lo excluye --
        # hallazgo real reportado por Martin (ago-26): un mes sin resumen
        # oficial cargado daba "todas" vacío aunque el mail ya lo detectó.
        assert body["cantidad"] == 3
        assert body["total"] == 35000
        assert [f["hoja"] for f in body["resultados"]] == ["MAILS_BNA", wm.HOJA_GASTOS_TC, wm.HOJA_GASTOS_APP]
        assert [f["mes"] for f in body["resultados"]] == ["sep-26", "ago-26", "jul-26"]

    def test_todas_las_fuentes_puede_filtrar_por_mes_sin_texto(self, monkeypatch):
        datos = {
            wm.HOJA_GASTOS_APP: [["header"], ["jul-26", "Efectivo", "", "Kiosco", "1.000", "Comida"]],
            wm.HOJA_GASTOS_TC: [["header"], ["ago-26", "VISA", "", "Farmacia", "2.000", "Farmacia", "", "-"]],
            "MAILS_BNA": [["header"]],
        }
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", lambda hoja, *_args, **_kwargs: datos[hoja])

        r = client.get("/api/movimientos/buscar", params={"mes": "jul-26", "fuente": "todas"})

        assert r.status_code == 200
        assert [f["descripcion"] for f in r.json()["resultados"]] == ["Kiosco"]

    def test_ignora_hojas_ausentes_en_cuentas_secundarias(self, monkeypatch):
        def leer(hoja, *_args, **_kwargs):
            if hoja != wm.HOJA_GASTOS_APP:
                raise wm.WorksheetNotFound(hoja)
            return [["header"], ["jul-26", "Efectivo", "", "Netflix", "1.000", "Entretenimiento"]]

        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", leer)

        r = client.get("/api/movimientos/buscar", params={"texto": "netflix", "fuente": "todas"})

        assert r.status_code == 200
        assert r.json()["cantidad"] == 1

    def test_todas_excluye_consumos_de_familia_en_gastos_tc(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_categorias_propias",
                            AsyncMock(return_value=["Entretenimiento"]))
        datos = {
            wm.HOJA_GASTOS_APP: [["header"]],
            wm.HOJA_GASTOS_TC: [
                ["header"],
                ["jul-26", "VISA", "", "Netflix propio", "10.000", "Entretenimiento", "", "-"],
                ["jul-26", "VISA", "", "Netflix Tomas", "8.000", "Tomas", "", "-"],
            ],
            "MAILS_BNA": [["header"]],
        }
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", lambda hoja, *_args, **_kwargs: datos[hoja])

        r = client.get("/api/movimientos/buscar", params={"texto": "netflix", "fuente": "todas"})

        assert [f["descripcion"] for f in r.json()["resultados"]] == ["Netflix propio"]

    def test_categoria_filtra_exacto_no_por_substring(self, monkeypatch):
        # Drill-down desde Categorías (bug real 26-oct-26, auditoría de
        # cobertura 28-oct-26): "Hogar" no debe traer "Hogar y Jardín" ni un
        # gasto que solo menciona "hogar" en la descripción.
        datos = {
            wm.HOJA_GASTOS_APP: [
                ["header"],
                ["jul-26", "Efectivo", "", "Pintura", "1.000", "Hogar"],
                ["jul-26", "Efectivo", "", "Maceta", "2.000", "Hogar y Jardín"],
                ["jul-26", "Efectivo", "", "Regalo hogar", "3.000", "Regalos"],
            ],
            wm.HOJA_GASTOS_TC: [["header"]],
            "MAILS_BNA": [["header"]],
        }
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", lambda hoja, *_args, **_kwargs: datos[hoja])

        r = client.get("/api/movimientos/buscar", params={"categoria": "hogar", "fuente": "todas"})

        assert r.status_code == 200
        assert [f["descripcion"] for f in r.json()["resultados"]] == ["Pintura"]

    def test_exige_texto_o_mes_y_valida_fuente(self):
        assert client.get("/api/movimientos/buscar").status_code == 422
        assert client.get("/api/movimientos/buscar", params={"texto": "x"}).status_code == 422
        assert client.get("/api/movimientos/buscar", params={"texto": "netflix", "fuente": "otra"}).status_code == 422


class TestModificarYEliminar:
    def test_modificar_campo_valido(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "modificar_campo_gasto", mock)

        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "monto", "valor": "15000"})

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1] == (TX_ID, {"amount": 15000})

    def test_modificar_campo_invalido_422(self):
        r = client.patch("/api/gastos/7", json={"campo": "no_existe", "valor": "x"})
        assert r.status_code == 422

    def test_modificar_mes_convierte_a_serial(self, monkeypatch):
        # ago-10: "mes" editable para corregir un gasto mal imputado desde
        # Movimientos sin tener que editar el Sheet a mano (auditoría de Mis
        # Finanzas #8) -- columna A SIEMPRE serial, nunca texto.
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "modificar_campo_gasto", mock)

        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "mes", "valor": "sep-26"})

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1][0] == TX_ID

    def test_modificar_mes_formato_invalido_422(self):
        r = client.patch("/api/gastos/7", json={"campo": "mes", "valor": "no-es-un-mes"})
        assert r.status_code == 422

    def test_eliminar_manda_a_papelera_no_borra(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "marcar_papelera", mock)

        r = client.delete(f"/api/gastos/{TX_ID}")

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, False)

    def test_restaurar(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "restaurar_de_papelera", mock)

        r = client.post(f"/api/gastos/{TX_ID}/restaurar")

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, True)

    def test_eliminar_compartido_no_archiva_si_falla_el_ledger(self, monkeypatch):
        """Hallazgo de la auditoría de cobertura del 26-sep-26:
        _papelera_transaccion_pg (webapp/backend/gastos.py) reordenó su
        escritura igual que _actualizar_compartido_pg (24-sep-26,
        identidad/atomicidad) -- primero sincroniza el ledger, recién
        después archiva la transacción -- para que un reintento tras un
        fallo del ledger no la deje archivada sin la contraparte
        actualizada. Ningún test cubría esta rama, ni la feliz ni la de
        fallo (mismo patrón que
        test_fallo_ledger_conserva_contraparte_anterior_para_reintento)."""
        fila = {
            "id": TX_ID, "source_ref": "detected:mov-1", "amount": 20000,
            "description": "Cena", "category_name": "Hogar",
            "occurred_on": date(2026, 9, 1), "shared_type": "percentage",
            "shared_value": 10000, "shared_with_user_id": SHARED_USER_ID,
        }
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion",
            AsyncMock(return_value=fila),
        )
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        sincronizar = AsyncMock(side_effect=[RuntimeError("fallo simulado"), None])
        monkeypatch.setattr(ledger_pg_module, "sincronizar_gasto_manual", sincronizar)

        with pytest.raises(RuntimeError, match="fallo simulado"):
            asyncio.run(wg._papelera_transaccion_pg(None, TX_ID))
        assert _FakePersonalDataStore.papelera == []

        asyncio.run(wg._papelera_transaccion_pg(None, TX_ID))
        assert sincronizar.await_count == 2
        assert sincronizar.await_args.kwargs["papelera"] is True
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, False)


class TestEditarMesNoMueveElLedgerDeUnResumen:
    """Corregir el mes de resumen de un gasto de tarjeta compartido no debe
    mover su período del ledger (sale de la fecha real del consumo); en un
    gasto manual la fecha es una sola y el ledger la sigue. Hallazgo del
    1-oct-26: "Editar mes" movía la deuda de Dani de septiembre a octubre."""

    def _fila(self, source):
        return {
            "id": TX_ID, "source": source, "source_ref": "detected:mov-1", "amount": 20000,
            "description": "Cena", "category_name": "Hogar",
            "occurred_on": date(2026, 9, 1), "shared_type": "percentage",
            "shared_value": 10000, "shared_with_user_id": SHARED_USER_ID,
        }

    def _correr(self, monkeypatch, source, campo="mes", valor=46296):
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion",
            AsyncMock(return_value=self._fila(source)))
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        sincronizar = AsyncMock()
        monkeypatch.setattr(ledger_pg_module, "sincronizar_gasto_manual", sincronizar)
        asyncio.run(wg._actualizar_transaccion_pg(None, TX_ID, campo, valor))
        return sincronizar

    @pytest.mark.parametrize("source", ["mails_santander", "mails_bna", "gastos_tc"])
    def test_mes_de_un_gasto_de_tarjeta_no_toca_el_ledger(self, monkeypatch, source):
        sincronizar = self._correr(monkeypatch, source)

        sincronizar.assert_not_awaited()
        assert "occurred_on" in _FakePersonalDataStore.updates[-1][1]

    def test_mes_de_un_gasto_manual_sigue_moviendo_el_ledger(self, monkeypatch):
        sincronizar = self._correr(monkeypatch, "gastos_bot")

        sincronizar.assert_awaited_once()

    def test_otro_campo_de_un_gasto_de_tarjeta_si_sincroniza(self, monkeypatch):
        sincronizar = self._correr(monkeypatch, "mails_santander", campo="descripcion", valor="Otra")

        sincronizar.assert_awaited_once()
        assert sincronizar.await_args.kwargs["conservar_periodo"] is True

    def test_otro_campo_de_un_gasto_manual_no_conserva_periodo(self, monkeypatch):
        sincronizar = self._correr(monkeypatch, "gastos_bot", campo="descripcion", valor="Otra")

        assert sincronizar.await_args.kwargs["conservar_periodo"] is False

    def test_fallo_ledger_no_deja_el_dato_personal_desincronizado_para_reintento(self, monkeypatch):
        """Hallazgo real de la auditoría de bugs del 4-oct-26:
        _actualizar_transaccion_pg escribía primero el dato personal y recién
        después sincronizaba el ledger -- si la sincronización fallaba, el
        valor personal ya había cambiado y un reintento ya no podía detectar
        la diferencia contra el valor viejo (mismo patrón que
        test_fallo_ledger_conserva_contraparte_anterior_para_reintento y
        test_eliminar_compartido_no_archiva_si_falla_el_ledger)."""
        fila = self._fila("gastos_bot")
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion",
            AsyncMock(return_value=fila),
        )
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        sincronizar = AsyncMock(side_effect=[RuntimeError("fallo simulado"), None])
        monkeypatch.setattr(ledger_pg_module, "sincronizar_gasto_manual", sincronizar)

        with pytest.raises(RuntimeError, match="fallo simulado"):
            asyncio.run(wg._actualizar_transaccion_pg(None, TX_ID, "descripcion", "Cena corregida"))
        assert _FakePersonalDataStore.updates == []

        asyncio.run(wg._actualizar_transaccion_pg(None, TX_ID, "descripcion", "Cena corregida"))
        assert [c.kwargs["descripcion"] for c in sincronizar.await_args_list] == (
            ["Cena corregida", "Cena corregida"])
        assert _FakePersonalDataStore.updates[-1][1]["description"] == "Cena corregida"


class TestModificarCompartidoGasto:
    """PATCH /api/gastos/{fila}/compartido -- corrige "No compartido" <->
    "Compartido con X" de un gasto YA cargado, en el lugar. Antes la única
    forma era Eliminar + recargar, y Eliminar no deja ningún rastro
    recuperable (incidente real de Dani, ago-26, ver skill webapp-frontend)."""

    def test_marca_compartido_default_50_por_ciento(self, monkeypatch):
        _FakePersonalDataStore.amount = 20000
        monkeypatch.setattr(fake_sheets, "leer_monto_gasto", AsyncMock(return_value=20000))
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "actualizar_compartido_gasto_bot", mock)

        r = client.patch(f"/api/gastos/{TX_ID}/compartido", json={
            "compartido": True, "compartido_con": SHARED_USER_ID})

        assert r.status_code == 200
        assert r.json() == {"ok": True, "fila": TX_ID, "compartido_tipo": "%", "compartido_valor": 10000, "compartido_con": SHARED_USER_ID}
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1][1]["shared_value"] == 10000

    def test_fallo_ledger_conserva_contraparte_anterior_para_reintento(self, monkeypatch):
        anterior = SHARED_USER_ID
        nueva = OTHER_SHARED_USER_ID
        fila = {
            "id": TX_ID, "source_ref": "detected:mov-1", "amount": 20000,
            "description": "Cena", "category_name": "Hogar",
            "occurred_on": date(2026, 9, 1), "shared_type": "percentage",
            "shared_value": 10000, "shared_with_user_id": anterior,
        }
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion",
            AsyncMock(return_value=fila),
        )
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        sincronizar = AsyncMock(side_effect=[RuntimeError("fallo simulado"), None])
        monkeypatch.setattr(ledger_pg_module, "sincronizar_gasto_manual", sincronizar)
        cambio = wg.ModificarCompartido(
            compartido=True, compartido_con=nueva,
            compartido_tipo="%", compartido_valor=50,
        )

        with pytest.raises(RuntimeError, match="fallo simulado"):
            asyncio.run(wg._actualizar_compartido_pg(None, TX_ID, cambio))
        assert _FakePersonalDataStore.updates == []

        asyncio.run(wg._actualizar_compartido_pg(None, TX_ID, cambio))
        assert [c.kwargs["compartido_con_anterior"] for c in sincronizar.await_args_list] == [anterior, anterior]
        assert _FakePersonalDataStore.updates[-1][1]["shared_with_user_id"] == nueva

    @pytest.mark.parametrize("source,esperada", [
        ("mails_santander", date(2026, 8, 28)),  # tarjeta: fecha real del consumo
        ("gastos_bot", date(2026, 9, 1)),         # manual: la fecha es una sola
    ])
    def test_primera_vez_gasto_de_tarjeta_usa_fecha_real_del_consumo(
            self, monkeypatch, source, esperada):
        """Hallazgo de la auditoría del 9-oct-26: compartir por primera vez un
        gasto de tarjeta ya aceptado creaba la deuda en el mes del resumen
        (occurred_on) en vez de la fecha real, a diferencia de
        aceptar_movimiento."""
        fila = {
            "id": TX_ID, "source": source, "source_ref": "detected:mov-1", "amount": 20000,
            "description": "Cena", "category_name": "Hogar",
            "occurred_on": date(2026, 9, 1), "shared_type": None,
            "shared_value": None, "shared_with_user_id": None,
        }
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value=fila))
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        import services.detected_movements_db as dm
        sincronizar = AsyncMock()
        monkeypatch.setattr(ledger_pg_module, "sincronizar_gasto_manual", sincronizar)
        monkeypatch.setattr(dm.DetectedMovementsStore, "__init__", lambda self, *_a, **_k: None)
        monkeypatch.setattr(dm.DetectedMovementsStore, "leer",
                            AsyncMock(return_value={"fecha_real": "28/08/2026"}))
        monkeypatch.setattr(dm.DetectedMovementsStore, "close", AsyncMock())
        cambio = wg.ModificarCompartido(
            compartido=True, compartido_con=SHARED_USER_ID,
            compartido_tipo="%", compartido_valor=50)

        asyncio.run(wg._actualizar_compartido_pg(None, TX_ID, cambio))

        assert sincronizar.await_args.kwargs["fecha"] == esperada

    def test_primera_vez_consumo_de_tarjeta_va_al_mes_de_cierre(self, monkeypatch):
        """30-nov-26: el período de Compartido es el mes en que cierra el
        resumen (comprado el 24-oct, después del cierre del 22-oct -> nov)."""
        fila = {
            "id": TX_ID, "source": "mails_bna", "source_ref": "detected:mov-1", "amount": 20000,
            "description": "Cena", "category_name": "Hogar",
            "occurred_on": date(2026, 11, 1), "shared_type": None,
            "shared_value": None, "shared_with_user_id": None,
        }
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value=fila))
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        import services.detected_movements_db as dm
        import services.gmail_watcher as gw
        sincronizar = AsyncMock()
        monkeypatch.setattr(ledger_pg_module, "sincronizar_gasto_manual", sincronizar)
        monkeypatch.setattr(dm.DetectedMovementsStore, "__init__", lambda self, *_a, **_k: None)
        monkeypatch.setattr(dm.DetectedMovementsStore, "leer",
                            AsyncMock(return_value={"fecha_real": "24/10/2026", "tarjeta": "VISA"}))
        monkeypatch.setattr(dm.DetectedMovementsStore, "close", AsyncMock())
        cierre = AsyncMock(return_value="nov-26")
        monkeypatch.setattr(gw, "periodo_compartido_tarjeta", cierre)
        cambio = wg.ModificarCompartido(
            compartido=True, compartido_con=SHARED_USER_ID,
            compartido_tipo="%", compartido_valor=50)

        asyncio.run(wg._actualizar_compartido_pg(None, TX_ID, cambio))

        kwargs = sincronizar.await_args.kwargs
        assert kwargs["fecha"] == date(2026, 10, 24)
        assert kwargs["periodo_nuevo"] == "nov-26"
        assert cierre.await_args.args[2:] == ("VISA", date(2026, 10, 24))

    def test_marca_compartido_monto_fijo(self, monkeypatch):
        _FakePersonalDataStore.amount = 20000
        monkeypatch.setattr(fake_sheets, "leer_monto_gasto", AsyncMock(return_value=20000))
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "actualizar_compartido_gasto_bot", mock)

        r = client.patch(f"/api/gastos/{TX_ID}/compartido", json={
            "compartido": True, "compartido_con": OTHER_SHARED_USER_ID, "compartido_tipo": "$", "compartido_valor": 5000,
        })

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1][1]["shared_type"] == "amount"

    def test_desmarca_compartido(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_monto_gasto", AsyncMock(return_value=20000))
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "actualizar_compartido_gasto_bot", mock)

        r = client.patch(f"/api/gastos/{TX_ID}/compartido", json={"compartido": False})

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1][1]["shared_type"] is None

    def test_monto_fijo_mayor_al_gasto_422(self, monkeypatch):
        _FakePersonalDataStore.amount = 1000
        monkeypatch.setattr(fake_sheets, "leer_monto_gasto", AsyncMock(return_value=1000))

        r = client.patch(f"/api/gastos/{TX_ID}/compartido", json={
            "compartido": True, "compartido_con": SHARED_USER_ID, "compartido_tipo": "$", "compartido_valor": 5000,
        })

        assert r.status_code == 422

    def test_valor_compartido_explicitamente_nulo_es_422(self):
        r = client.patch(f"/api/gastos/{TX_ID}/compartido", json={
            "compartido": True, "compartido_con": SHARED_USER_ID,
            "compartido_tipo": "%", "compartido_valor": None,
        })

        assert r.status_code == 422


class TestGastosTCEditable:
    def test_modificar_categoria_valida(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "modificar_campo_gasto", mock)

        r = client.patch(f"/api/gastos-tc/{TX_ID}", json={"campo": "categoria", "valor": "Hogar"})

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1] == (TX_ID, {"category_id": "cat:Hogar"})

    def test_modificar_categoria_invalida_422(self):
        r = client.patch("/api/gastos-tc/50", json={"campo": "categoria", "valor": "NoExiste"})
        assert r.status_code == 422

    def test_modificar_mes_convierte_a_serial(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "modificar_campo_gasto", mock)

        r = client.patch(f"/api/gastos-tc/{TX_ID}", json={"campo": "mes", "valor": "sep-26"})

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1][0] == TX_ID

    def test_modificar_monto_compra_en_cuotas_422(self):
        """Hallazgo real, auditoría 18-sep: transactions.amount y
        transaction_installments.amount son independientes (migración 0053)
        -- editar el monto de una compra en cuotas por acá dejaba
        RESUMEN/proyección/cuotas contabilizando el monto viejo en cada
        vencimiento para siempre. Bloqueado en vez de desincronizar en
        silencio."""
        _FakePersonalDataStore.es_compra_cuotas = True

        r = client.patch(f"/api/gastos-tc/{TX_ID}", json={"campo": "monto", "valor": "12000"})

        assert r.status_code == 422
        assert "cuotas" in r.json()["detail"].lower()
        assert not any(u[0] == TX_ID and "amount" in u[1] for u in _FakePersonalDataStore.updates)

    def test_modificar_monto_gasto_sin_cuotas_ok(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "modificar_campo_gasto", mock)

        r = client.patch(f"/api/gastos-tc/{TX_ID}", json={"campo": "monto", "valor": "12000"})

        assert r.status_code == 200
        assert _FakePersonalDataStore.updates[-1] == (TX_ID, {"amount": 12000.0})

    def test_eliminar_manda_a_papelera_no_borra(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "marcar_papelera", mock)

        r = client.delete(f"/api/gastos-tc/{TX_ID}")

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, False)

    def test_restaurar(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "restaurar_de_papelera", mock)

        r = client.post(f"/api/gastos-tc/{TX_ID}/restaurar")

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, True)


class TestDiaDeMovimientos:
    """8-dic-26, Movimientos v3: cada fila trae su día real (o None) y en las
    cargas manuales el día se edita sin mover el mes."""

    def test_editar_dia_de_carga_manual_va_a_posted_on(self):
        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "fecha", "valor": "2026-12-14"})

        assert r.status_code == 200
        assert _FakePersonalDataStore.updates[-1] == (TX_ID, {"posted_on": date(2026, 12, 14)})

    def test_dia_de_otro_mes_422(self):
        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "fecha", "valor": "2026-11-30"})

        assert r.status_code == 422
        assert "mismo mes" in r.json()["detail"]

    def test_dia_de_tarjeta_no_se_edita(self):
        _FakePersonalDataStore.source = "gastos_tc"

        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "fecha", "valor": "2026-12-14"})

        assert r.status_code == 422

    def test_mover_de_mes_una_carga_manual_borra_el_dia_viejo(self):
        _FakePersonalDataStore.posted_on = date(2026, 12, 14)

        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "mes", "valor": "ene-27"})

        assert r.status_code == 200
        assert _FakePersonalDataStore.updates[-1][1]["posted_on"] is None

    def test_monto_con_centavos_no_se_redondea(self):
        r = client.patch(f"/api/gastos/{TX_ID}", json={"campo": "monto", "valor": "15000.5"})

        assert r.status_code == 200
        assert _FakePersonalDataStore.updates[-1] == (TX_ID, {"amount": 15000.5})

    def test_plan_de_cuotas_sin_marca_bloquea_editar_el_monto(self):
        """Fase 5 guarda el plan sin es_compra_cuotas (35 filas reales)."""
        _FakePersonalDataStore.tiene_plan_cuotas = True

        r = client.patch(f"/api/gastos-tc/{TX_ID}", json={"campo": "monto", "valor": "12000"})

        assert r.status_code == 422

    def test_fecha_fila(self):
        from datetime import timezone
        dic = date(2026, 12, 1)
        assert ws.fecha_fila({"posted_on": date(2026, 11, 25), "occurred_on": dic}) == "2026-11-25"
        assert ws.fecha_fila({"fecha_detectada": date(2026, 12, 3), "occurred_on": dic}) == "2026-12-03"
        # Manual sin día: cuándo se cargó (hora AR), solo si cae en el mismo mes.
        cargado = datetime(2026, 12, 5, 2, 0, tzinfo=timezone.utc)  # 4/12 23:00 AR
        assert ws.fecha_fila({"source": "gastos_bot", "occurred_on": dic, "created_at": cargado}) == "2026-12-04"
        assert ws.fecha_fila({"source": "gastos_bot", "occurred_on": date(2026, 11, 1), "created_at": cargado}) is None
        # Tarjeta importada sin día: None (Movimientos la agrupa por tarjeta).
        assert ws.fecha_fila({"source": "gastos_tc", "occurred_on": dic, "created_at": cargado}) is None


class TestAdicionales:
    """/api/adicionales -- ago-26, reemplaza a /api/estado y /api/deuda
    (que quedaron sin usuario real: DeudaCard nunca se llegó a montar en
    ninguna pantalla). Dato puramente informativo, sin restante/saldo/pagos."""

    def test_devuelve_los_montos_del_mes(self, monkeypatch):
        monkeypatch.setattr(wpn, "montos_por_adicional_postgres",
                             AsyncMock(return_value={"Papá": {"Visa": 20000}}))

        r = client.get("/api/adicionales", params={"mes": "jul-26"})

        assert r.status_code == 200
        assert r.json() == {"mes": "jul-26", "adicionales": {"Papá": {"Visa": 20000}}}

    def test_sin_adicionales_devuelve_vacio(self, monkeypatch):
        monkeypatch.setattr(wpn, "montos_por_adicional_postgres", AsyncMock(return_value=None))

        r = client.get("/api/adicionales", params={"mes": "jul-26"})

        assert r.status_code == 200
        assert r.json()["adicionales"] == {}

    def test_sin_mes_usa_mes_mas_reciente_en_resumen(self, monkeypatch):
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["jul-26", "ago-26"], "kpis": {},
        }))
        monkeypatch.setattr(wpn, "montos_por_adicional_postgres", AsyncMock(return_value={}))

        r = client.get("/api/adicionales")

        assert r.status_code == 200
        assert r.json()["mes"] == "ago-26"


class TestMesActivo:
    def test_devuelve_el_mes_mas_reciente_en_resumen(self, monkeypatch):
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["jul-26", "ago-26"], "kpis": {},
        }))
        r = client.get("/api/mes-activo")
        assert r.status_code == 200
        assert r.json() == {"mes": "ago-26"}

    def test_no_avanza_por_transacciones_sueltas_del_ciclo_siguiente(self, monkeypatch):
        """Bug real, ago-26: alertas de mail de Mastercard ya registradas
        para oct-26 (ciclo posterior al cierre del 20/08, antes de que ese
        mes tenga su propio resumen) hacían que mes-activo saltara a oct-26
        en vez de sep-26 -- ver services/resumen_db.py::ResumenStore.mes_activo."""
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["ago-26", "sep-26", "oct-26"], "kpis": {},
        }))
        monkeypatch.setattr(
            _FakeResumenStore, "mes_activo", AsyncMock(return_value=date(2026, 9, 1)))

        r = client.get("/api/mes-activo")

        assert r.status_code == 200
        assert r.json() == {"mes": "sep-26"}

    def test_sin_resumen_procesado_cae_al_mes_mas_reciente_de_transacciones(self, monkeypatch):
        """Usuario nuevo sin ningún resumen todavía: mes_activo() devuelve
        None, no debe romper -- cae al comportamiento anterior a este fix."""
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["ago-26"], "kpis": {},
        }))
        monkeypatch.setattr(_FakeResumenStore, "mes_activo", AsyncMock(return_value=None))

        r = client.get("/api/mes-activo")

        assert r.status_code == 200
        assert r.json() == {"mes": "ago-26"}


class TestMesesDisponibles:
    def test_devuelve_los_meses_reales_de_resumen(self, monkeypatch):
        # Bug real, 5-sep-26: tras acotar RESUMEN a partir de ago-26, los
        # selectores de mes de Movimientos/Mis Pagos seguian ofreciendo
        # meses viejos sin nada cargado (rango de calendario fijo, no
        # ligado a listar_periodos()) -- en Mis Pagos eso terminaba en el
        # error crudo de ResumenNoDisponible en vez de no ofrecer el mes.
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["ago-26", "sep-26"], "kpis": {},
        }))

        r = client.get("/api/meses-disponibles")

        assert r.status_code == 200
        assert r.json() == {"meses": ["ago-26", "sep-26"]}


class TestMisPagos:
    """/api/mis-pagos -- ago-26, reconstruido tras el corte de PagosService
    (se había ido de más: la parte de "mis propios gastos fijos" no era lo
    que Martin quería sacar). Ver services/mis_pagos.py."""

    def test_get_devuelve_el_estado_del_mes(self, monkeypatch):
        estado = {"mes": "jul-26", "conceptos": {"Visa": {"corresponde": 120000, "pagado": 0, "cubierto": False, "pagos": []}},
                   "corresponde_total": 120000, "pagado_total": 0, "pct": 0.0}
        monkeypatch.setattr(wm.mis_pagos, "estado_mes_postgres", AsyncMock(return_value=estado))

        r = client.get("/api/mis-pagos", params={"mes": "jul-26"})

        assert r.status_code == 200
        assert r.json() == estado

    def test_get_mes_no_esta_en_resumen_502(self, monkeypatch):
        monkeypatch.setattr(wm.mis_pagos, "estado_mes_postgres", AsyncMock(return_value=None))

        r = client.get("/api/mis-pagos", params={"mes": "xxx-99"})

        assert r.status_code == 502

    def test_get_sin_mes_usa_mes_mas_reciente_en_resumen(self, monkeypatch):
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["ago-26"], "kpis": {},
        }))
        monkeypatch.setattr(wm.mis_pagos, "estado_mes_postgres", AsyncMock(return_value={"mes": "ago-26", "conceptos": {}}))

        r = client.get("/api/mis-pagos")

        assert r.status_code == 200
        assert r.json()["mes"] == "ago-26"

    def test_get_funciona_para_un_usuario_fuera_de_usuarios_webapp(self, monkeypatch):
        """Onboarding Fase 1, lote 2, tajada B1 (9-sep-26): Depends(servicios)
        era un parámetro muerto en este endpoint (nada del cuerpo usaba
        `svc`) -- se sacó. Mismo criterio de aceptación que A1/A2."""
        import services.shared_ledger_db as shared_ledger_db
        from config import USUARIOS_WEBAPP

        email_nuevo = "nueva-sin-sheet@ejemplo.com"
        user_id_nuevo = "11111111-1111-1111-1111-111111111111"
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (user_id_nuevo, "Nueva") if email == email_nuevo else None)
        monkeypatch.setattr(wpn, "_mes_mas_reciente_postgres", AsyncMock(return_value="ago-26"))
        monkeypatch.setattr(wm.mis_pagos, "estado_mes_postgres",
                             AsyncMock(return_value={"mes": "ago-26", "conceptos": {}}))

        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
        try:
            r = client.get("/api/mis-pagos")
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert r.status_code == 200
        assert email_nuevo not in USUARIOS_WEBAPP

    def test_post_registra_y_pushea_para_deshacer(self, monkeypatch):
        mock = AsyncMock(return_value={"id": "payment-id", "fecha": "2026-08-08", "mes": "ago-26", "concepto": "Visa", "label": "Visa", "monto": 120000.0, "insertado": True})
        monkeypatch.setattr(wm.mis_pagos, "registrar_pago_postgres", mock)
        push_mock = AsyncMock()
        monkeypatch.setattr(wpn, "push_cambio", push_mock)

        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "Visa", "monto": "120000", "fecha_pago": "2026-08-08",
        })

        assert r.status_code == 200
        mock.assert_awaited_once_with(
            "postgresql://tests", "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14",
            "ago-26", "Visa", 120000, "2026-08-08", "", None)
        push_mock.assert_called_once()
        assert push_mock.call_args[0][1]["payment_id"] == "payment-id"
        assert "advertencia" not in r.json()

    def test_post_concepto_manual_pushea_slug_y_label_para_deshacer(self, monkeypatch):
        """15-sep-26, fix de identidad de concepto: push_cambio tiene que
        llevar tanto el slug (`concepto`, con el que se revierte por
        payment_id de todos modos) como el `label` vigente al momento del
        pago (para que /deshacer pueda mostrar un nombre legible en vez del
        slug crudo, ver handlers/deshacer.py)."""
        mock = AsyncMock(return_value={"id": "payment-id", "fecha": "2026-08-08", "mes": "ago-26", "concepto": "expensas", "label": "Expensas", "monto": 50000.0, "insertado": True})
        monkeypatch.setattr(wm.mis_pagos, "registrar_pago_postgres", mock)
        push_mock = AsyncMock()
        monkeypatch.setattr(wpn, "push_cambio", push_mock)

        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "expensas", "monto": "50000", "fecha_pago": "2026-08-08",
        })

        assert r.status_code == 200
        assert push_mock.call_args[0][1]["concepto"] == "expensas"
        assert push_mock.call_args[0][1]["label"] == "Expensas"

    def test_post_pasa_idempotency_key_a_registrar_pago(self, monkeypatch):
        mock = AsyncMock(return_value={"id": "payment-id", "fecha": "2026-08-08", "mes": "ago-26", "concepto": "Visa", "monto": 120000.0, "insertado": True})
        monkeypatch.setattr(wm.mis_pagos, "registrar_pago_postgres", mock)
        monkeypatch.setattr(wpn, "push_cambio", AsyncMock())

        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "Visa", "monto": "120000", "fecha_pago": "2026-08-08",
            "idempotency_key": "clave-fija-456",
        })

        assert r.status_code == 200
        assert mock.await_args.args[-1] == "clave-fija-456"

    def test_post_falla_push_cambio_devuelve_pago_guardado_con_advertencia(self, monkeypatch):
        """14-sep-26, auditoría cruzada: el pago YA se guardó (registrar_pago_
        postgres devolvió bien) -- si push_cambio falla después, la respuesta
        no debe ser un 500 que miente sobre el estado real."""
        mock = AsyncMock(return_value={"id": "payment-id", "fecha": "2026-08-08", "mes": "ago-26", "concepto": "Visa", "monto": 120000.0, "insertado": True})
        monkeypatch.setattr(wm.mis_pagos, "registrar_pago_postgres", mock)
        monkeypatch.setattr(wpn, "push_cambio", AsyncMock(side_effect=ConnectionError("Postgres caído (simulado)")))

        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "Visa", "monto": "120000", "fecha_pago": "2026-08-08",
        })

        assert r.status_code == 200
        body = r.json()
        assert body["id"] == "payment-id"
        assert "advertencia" in body
        assert "insertado" not in body  # bookkeeping interno, no se filtra a la respuesta

    def test_post_reintento_con_misma_idempotency_key_no_duplica_el_undo(self, monkeypatch):
        """Bug real encontrado por Codex revisando el commit (14-sep-26): sin
        `insertado`, un reintento con la misma idempotency_key -- upsert_pago
        pisa la fila existente vía ON CONFLICT, sin crear un pago nuevo --
        igual llamaba a push_cambio, duplicando la entrada de /deshacer para
        el mismo payment_id."""
        mock = AsyncMock(return_value={
            "id": "payment-id", "fecha": "2026-08-08", "mes": "ago-26", "concepto": "Visa",
            "monto": 120000.0, "insertado": False,
        })
        monkeypatch.setattr(wm.mis_pagos, "registrar_pago_postgres", mock)
        push_mock = AsyncMock()
        monkeypatch.setattr(wpn, "push_cambio", push_mock)

        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "Visa", "monto": "120000", "fecha_pago": "2026-08-08",
            "idempotency_key": "clave-repetida",
        })

        assert r.status_code == 200
        assert "insertado" not in r.json()
        push_mock.assert_not_awaited()

    def test_post_monto_invalido_422(self):
        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "Visa", "monto": "0", "fecha_pago": "2026-08-08",
        })
        assert r.status_code == 422

    def test_post_concepto_desconocido_422(self, monkeypatch):
        monkeypatch.setattr(
            wm.mis_pagos, "registrar_pago_postgres",
            AsyncMock(side_effect=ValueError("Concepto desconocido: Netflix")))

        r = client.post("/api/mis-pagos", json={
            "mes": "ago-26", "concepto": "Netflix", "monto": "5000", "fecha_pago": "2026-08-08",
        })

        assert r.status_code == 422


class TestProyectado:
    """/api/proyectado -- agrupado por mes primero (2-sep-26, pedido de
    Martin: "así sé cuánto voy a gastar mes a mes"), tarjeta real como
    detalle secundario. Ver skill bna-gmail-watcher."""

    def test_ok(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_resumen_proyectado", AsyncMock(return_value={
            "meses": ["ago-26", "sep-26"],
            "tarjetas": {
                "visa": {"consumos": [1000, 0], "cuotas": [500, 500], "total": [1500, 500]},
                "mastercard": {"consumos": [0, 0], "cuotas": [200, 200], "total": [200, 200]},
            },
        }))

        r = client.get("/api/proyectado")

        assert r.status_code == 200
        body = r.json()
        assert body["disponible"] is True
        assert [m["mes"] for m in body["meses"]] == ["ago-26", "sep-26"]
        # ago-26: Visa 1500 + Mastercard 200 = 1700 total del mes.
        assert body["meses"][0]["total"] == 1700
        por_etiqueta = {t["etiqueta"]: t for t in body["meses"][0]["tarjetas"]}
        assert por_etiqueta["Visa"]["total"] == 1500

    def test_usuario_sin_la_hoja_da_disponible_false(self, monkeypatch):
        # Dani no tiene MAILS_BNA/RESUMEN_PROYECTADO -- el service ya
        # devuelve listas vacías en vez de tirar error (ver
        # test_resumen_proyectado.py::test_hoja_inexistente_no_rompe).
        monkeypatch.setattr(fake_sheets, "leer_resumen_proyectado", AsyncMock(return_value={
            "meses": [], "tarjetas": {},
        }))

        r = client.get("/api/proyectado")

        assert r.status_code == 200
        assert r.json()["disponible"] is False


_SIN_OVERRIDE_PREVIO = object()


@pytest.fixture
def _fake_ledger_user_id(monkeypatch):
    """Varios tests de este módulo dependen de require_ledger_user_id para
    calcular en vivo desde Postgres -- acotado a esas clases (fixture, no
    módulo) porque tests/test_shared_ledger_pg.py
    overridea la MISMA dependency al UUID real de Martin sobre el mismo
    `wm.app` compartido; un override a nivel de módulo pisaría ese otro
    según el orden de import de pytest.

    El teardown RESTAURA el valor anterior (sentinel si no había ninguno)
    en vez de simplemente hacer `pop()` -- bug real encontrado por Codex
    21-ago-26: un `pop()` a secas borra el override global que
    test_shared_ledger_pg.py instala a nivel de módulo, y con otro orden
    de ejecución de archivos (aleatorio, o corriendo ambos archivos juntos
    en el orden inverso) esos tests se quedarían sin el override después
    de que corra cualquier test de esta clase."""
    anterior = wm.app.dependency_overrides.get(wm.require_ledger_user_id, _SIN_OVERRIDE_PREVIO)
    wm.app.dependency_overrides[wm.require_ledger_user_id] = lambda: "test-user-id"
    yield
    if anterior is _SIN_OVERRIDE_PREVIO:
        wm.app.dependency_overrides.pop(wm.require_ledger_user_id, None)
    else:
        wm.app.dependency_overrides[wm.require_ledger_user_id] = anterior


class TestSplitwisePagoRetirado:
    def test_path_no_existe_en_openapi_y_post_no_llega_al_handler_viejo(self):
        assert "/api/splitwise-pago" not in wm.app.openapi()["paths"]

        r = client.post("/api/splitwise-pago", json={"tipo": "le_pague_yo", "monto": "1000"})

        # El path ya no tiene ninguna ruta propia -- lo unico que lo matchea
        # es el catch-all GET de la SPA (main.py::"/{full_path:path}"), que
        # devuelve 405 (metodo no permitido) para un POST. Sin frontend
        # compilado (dist/ ausente) no hay catch-all y responde 404.
        assert r.status_code in (404, 405)


class TestDeshacer:
    def test_listar_cambios(self, monkeypatch):
        monkeypatch.setattr(ws, "cargar_cambios", AsyncMock(return_value=[
            {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Test", "monto": 100},
        ]))

        r = client.get("/api/deshacer")

        assert r.status_code == 200
        assert r.json() == [{"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Test", "monto": 100}]

    def test_sin_cambios_404(self, monkeypatch):
        monkeypatch.setattr(ws, "cargar_cambios", AsyncMock(return_value=[]))

        r = client.post("/api/deshacer")

        assert r.status_code == 404

    def test_revierte_un_paso(self, monkeypatch):
        monkeypatch.setattr(ws, "cargar_cambios", AsyncMock(return_value=[
            {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Test", "monto": 100},
        ]))
        revertir_mock = AsyncMock(side_effect=[(["Gasto Test ($100) eliminado"], None), ([], None)])
        monkeypatch.setattr(wpn, "_revertir_un_paso", revertir_mock)

        r = client.post("/api/deshacer")

        assert r.status_code == 200
        assert r.json() == {"hechos": ["Gasto Test ($100) eliminado"], "error": None}
        revertir_mock.assert_awaited_once()

    def test_para_en_el_primer_error(self, monkeypatch):
        monkeypatch.setattr(ws, "cargar_cambios", AsyncMock(return_value=[
            {"tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Test", "monto": 100},
        ]))
        monkeypatch.setattr(wpn, "_revertir_un_paso", AsyncMock(return_value=([], "no encontré la fila")))

        r = client.post("/api/deshacer", params={"n": 3})

        assert r.status_code == 200
        assert r.json() == {"hechos": [], "error": "no encontré la fila"}


class TestDiccionario:
    """Onboarding Fase 1, lote 2, tajada B2 (9-sep-26): los endpoints ya no
    pasan por svc.sheets -- mockean services.personal_data_mirror directo
    (reimportado en webapp/backend/diccionario.py, ver wd)."""

    def test_listar_desde_postgres(self):
        r = client.get("/api/diccionario")

        assert r.status_code == 200
        assert r.json() == [{"palabra": "farmacity", "categoria": "Farmacia", "fecha_agregada": "16/07/2026", "veces_usada": 3}]

    def test_agregar_categoria_valida(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(wd, "agregar_palabra_diccionario", mock)

        r = client.post("/api/diccionario", json={"palabra": "farmacity", "categoria": "Farmacia"})

        assert r.status_code == 200
        mock.assert_awaited_once_with(
            "farmacity", "Farmacia", "martin@example.com")

    def test_agregar_palabra_de_otra_categoria_409_sin_reasignar(self, monkeypatch):
        # Síntesis de auditorías 3-nov-26: el upsert movía "farmacity" de
        # Farmacia a otra categoría en silencio. Ahora se rechaza y se mueve
        # explícitamente vía PATCH.
        mock = AsyncMock()
        monkeypatch.setattr(wd, "agregar_palabra_diccionario", mock)

        r = client.post("/api/diccionario", json={"palabra": " Farmacity ", "categoria": "Supermercado"})

        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "palabra_en_otra_categoria"
        assert r.json()["detail"]["categoria_actual"] == "Farmacia"
        mock.assert_not_awaited()

    def test_agregar_categoria_invalida_422(self):
        r = client.post("/api/diccionario", json={"palabra": "x", "categoria": "NoExiste"})
        assert r.status_code == 422
        assert isinstance(r.json()["detail"], str)

    def test_agregar_categoria_archivada_422_estructurado(self, monkeypatch):
        # Hallazgo real, auditoría UX 16-oct-26: antes caía en el 422
        # genérico de arriba, que dumpeaba el listado completo de
        # categorías válidas en vez de explicar que está archivada.
        monkeypatch.setattr(_FakePersonalDataStore, "categoria_archivada_resultado", True)

        r = client.post("/api/diccionario", json={"palabra": "x", "categoria": "Mascotas"})

        assert r.status_code == 422
        assert r.json()["detail"] == {
            "error": "categoria_archivada", "categoria": "Mascotas",
            "mensaje": "La categoría 'Mascotas' está archivada. Creala de nuevo en Ajustes (mismo nombre) para reactivarla.",
        }

    def test_modificar_categoria_valida(self, monkeypatch):
        mock = AsyncMock(return_value=True)
        monkeypatch.setattr(wd, "actualizar_categoria_diccionario", mock)

        r = client.patch("/api/diccionario/farmacity", json={"categoria": "Hogar"})

        assert r.status_code == 200
        mock.assert_awaited_once_with(
            "farmacity", "Hogar", "martin@example.com")

    def test_modificar_no_encontrada_404(self, monkeypatch):
        monkeypatch.setattr(wd, "actualizar_categoria_diccionario", AsyncMock(return_value=False))

        r = client.patch("/api/diccionario/noexiste", json={"categoria": "Hogar"})

        assert r.status_code == 404

    def test_eliminar_ok(self, monkeypatch):
        mock = AsyncMock(return_value=True)
        monkeypatch.setattr(wd, "borrar_palabra_diccionario", mock)

        r = client.delete("/api/diccionario/farmacity")

        assert r.status_code == 200
        mock.assert_awaited_once_with(
            "farmacity", "martin@example.com")

    def test_eliminar_no_encontrada_404(self, monkeypatch):
        monkeypatch.setattr(wd, "borrar_palabra_diccionario", AsyncMock(return_value=False))

        r = client.delete("/api/diccionario/noexiste")

        assert r.status_code == 404

    def test_restaurar_ok(self, monkeypatch):
        mock = AsyncMock(return_value=True)
        monkeypatch.setattr(wd, "restaurar_palabra_diccionario", mock)

        r = client.post("/api/diccionario/farmacity/restaurar")

        assert r.status_code == 200
        mock.assert_awaited_once_with(
            "farmacity", "martin@example.com")

    def test_restaurar_no_estaba_en_papelera_404(self, monkeypatch):
        monkeypatch.setattr(wd, "restaurar_palabra_diccionario", AsyncMock(return_value=False))

        r = client.post("/api/diccionario/farmacity/restaurar")

        assert r.status_code == 404

    def test_los_4_endpoints_de_escritura_funcionan_para_un_usuario_fuera_de_usuarios_webapp(self, monkeypatch):
        """Criterio de aceptación de la tajada B2: Depends(servicios) era
        una dependencia accidental acá (las 4 operaciones ya eran Postgres
        puro) -- un usuario fuera de USUARIOS_WEBAPP no podía usar POST/
        PATCH/DELETE/restaurar aunque GET sí funcionara."""
        import services.shared_ledger_db as shared_ledger_db
        from config import USUARIOS_WEBAPP

        email_nuevo = "nueva-sin-sheet@ejemplo.com"
        user_id_nuevo = "11111111-1111-1111-1111-111111111111"
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (user_id_nuevo, "Nueva") if email == email_nuevo else None)
        monkeypatch.setattr(wd, "agregar_palabra_diccionario", AsyncMock())
        monkeypatch.setattr(wd, "actualizar_categoria_diccionario", AsyncMock(return_value=True))
        monkeypatch.setattr(wd, "borrar_palabra_diccionario", AsyncMock(return_value=True))
        monkeypatch.setattr(wd, "restaurar_palabra_diccionario", AsyncMock(return_value=True))

        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
        try:
            r1 = client.post("/api/diccionario", json={"palabra": "farmacity", "categoria": "Farmacia"})
            r2 = client.patch("/api/diccionario/farmacity", json={"categoria": "Hogar"})
            r3 = client.delete("/api/diccionario/farmacity")
            r4 = client.post("/api/diccionario/farmacity/restaurar")
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert (r1.status_code, r2.status_code, r3.status_code, r4.status_code) == (200, 200, 200, 200)
        assert email_nuevo not in USUARIOS_WEBAPP


class TestProyeccion:
    def test_ok(self, monkeypatch):
        monkeypatch.setattr(fake_proyeccion_visual, "_leer_todo", MagicMock(return_value={
            "meses": ["ago-26"], "datos": {"ago-26": {"saldo": 100}},
        }))

        r = client.get("/api/proyeccion")

        assert r.status_code == 200
        body = r.json()
        assert body["meses"] == ["ago-26"]
        assert body["datos"]["ago-26"]["top"] == []

    def test_sin_datos_502(self, monkeypatch):
        monkeypatch.setattr(fake_proyeccion_visual, "_leer_todo", MagicMock(return_value=None))

        r = client.get("/api/proyeccion")

        assert r.status_code == 502

    def _capturar_inicio(self, monkeypatch):
        import services.proyeccion_db as proyeccion_module
        instancia = AsyncMock()
        instancia.calcular_proyeccion = AsyncMock(return_value=[])
        instancia.close = AsyncMock()
        monkeypatch.setattr(proyeccion_module, "ProyeccionStore", MagicMock(return_value=instancia))
        client.get("/api/proyeccion")
        _user_id, mes, inicio = instancia.calcular_proyeccion.await_args.args
        return mes, inicio

    def test_ancla_al_mes_financiero_activo(self, monkeypatch):
        # 4-nov-26 (auditoría UX): usaba date.today() y quedaba desfasada de
        # Hoy/Mis Pagos cuando el PDF del mes siguiente ya estaba cargado.
        monkeypatch.setattr(wpn, "_mes_mas_reciente_postgres", AsyncMock(return_value="dic-26"))
        assert self._capturar_inicio(monkeypatch) == ("dic-26", date(2026, 12, 1))

    def test_sin_mes_activo_usa_calendario(self, monkeypatch):
        monkeypatch.setattr(wpn, "_mes_mas_reciente_postgres", AsyncMock(return_value=None))
        hoy = date.today().replace(day=1)
        assert self._capturar_inicio(monkeypatch) == (wpn._periodo_etiqueta(hoy), hoy)


class TestMercadoPagoConnect:
    """/api/mp/conectar, /api/mp/callback, /api/mp/estado -- Fase A (jul-30)
    del rediseño de conexiones propias de Dani: OAuth real de Mercado Pago
    para que un usuario secundario conecte SU cuenta sin que Martin le
    genere un access_token a mano. require_auth está overrideado a
    `lambda: None` a nivel de módulo (ver arriba) -- estos tests que
    necesitan simular "logueado" pisan ese override puntualmente y lo
    restauran en el finally, mismo cuidado que test_webapp_auth.py."""

    def _con_auth(self, email="dani@example.com"):
        wm.app.dependency_overrides[require_auth] = lambda: email

    def _sin_auth(self):
        wm.app.dependency_overrides[require_auth] = lambda: None

    def test_conectar_401_sin_auth(self, monkeypatch):
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        r = client.get("/api/mp/conectar")
        assert r.status_code == 401

    def test_conectar_503_sin_configurar(self, monkeypatch):
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", False)
        self._con_auth()
        try:
            r = client.get("/api/mp/conectar")
        finally:
            self._sin_auth()
        assert r.status_code == 503

    def test_conectar_devuelve_url_con_state_en_sesion(self, monkeypatch):
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "MP_OAUTH_CLIENT_ID", "cid-de-prueba")
        self._con_auth()
        try:
            r = client.get("/api/mp/conectar")
        finally:
            self._sin_auth()
        assert r.status_code == 200
        url = r.json()["url"]
        assert "auth.mercadopago.com/authorization" in url
        assert "client_id=cid-de-prueba" in url
        assert "state=" in url

    def test_callback_401_sin_auth(self, monkeypatch):
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        r = client.get("/api/mp/callback", params={"code": "x", "state": "y"})
        assert r.status_code == 401

    def test_callback_state_invalido_redirige_con_error_sin_llamar_a_mp(self, monkeypatch):
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        intercambiar_mock = AsyncMock()
        monkeypatch.setattr(woc.MercadoPagoService, "intercambiar_code", intercambiar_mock)
        self._con_auth()
        try:
            r = client.get("/api/mp/callback", params={"code": "x", "state": "state-que-no-coincide"},
                            follow_redirects=False)
        finally:
            self._sin_auth()
        assert r.status_code in (302, 307)
        assert "mp_error=1" in r.headers["location"]
        intercambiar_mock.assert_not_called()

    def test_callback_ok_guarda_la_conexion_y_redirige(self, monkeypatch):
        # Onboarding Fase 1, lote 2, tajada D-mirror (9-sep-26): el callback
        # ya no depende de svc.sheets -- guardar_conexion() se llama directo
        # (services.oauth_connections), el espejo a Sheets se retiró.
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "MP_OAUTH_CLIENT_ID", "cid-de-prueba")
        guardar_mock = AsyncMock()
        monkeypatch.setattr(woc, "guardar_conexion", guardar_mock)
        intercambiar_mock = AsyncMock(return_value={
            "access_token": "tok-nuevo", "refresh_token": "ref-nuevo",
            "expires_in": 15552000, "user_id": 12345678,
        })
        monkeypatch.setattr(woc.MercadoPagoService, "intercambiar_code", intercambiar_mock)

        self._con_auth()
        try:
            # 1er request: /conectar, para que la sesión tenga el state real
            r1 = client.get("/api/mp/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/mp/callback", params={"code": "el-code", "state": state},
                             follow_redirects=False)
        finally:
            self._sin_auth()

        assert r2.status_code in (302, 307)
        assert "mp_conectado=1" in r2.headers["location"]
        guardar_mock.assert_called_once()
        args = guardar_mock.call_args[0]
        assert args[0] == "mp"
        assert args[1] == "tok-nuevo"
        assert args[2] == "ref-nuevo"
        assert args[4] == 12345678
        assert args[5] == "dani@example.com"
        # El instante exacto no es determinístico, pero el contrato exige UTC
        # explícito para no depender del timezone de la imagen de ejecución.
        expira = datetime.fromisoformat(args[3])
        assert expira.utcoffset().total_seconds() == 0

    def test_callback_redirige_a_ajustes_no_a_registros(self, monkeypatch):
        """14-sep-26, auditoría cruzada: la UI de conexiones (ConexionesCard)
        vive en /ajustes, no en /registros -- el redirect apuntaba a la
        pantalla equivocada."""
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "MP_OAUTH_CLIENT_ID", "cid-de-prueba")
        monkeypatch.setattr(woc, "guardar_conexion", AsyncMock())
        monkeypatch.setattr(woc.MercadoPagoService, "intercambiar_code", AsyncMock(return_value={
            "access_token": "tok", "refresh_token": "ref", "expires_in": 100, "user_id": 1,
        }))
        self._con_auth()
        try:
            r1 = client.get("/api/mp/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/mp/callback", params={"code": "c", "state": state}, follow_redirects=False)
        finally:
            self._sin_auth()
        assert r2.headers["location"].split("?")[0].endswith("/ajustes")

    def test_callback_falla_intercambiar_code_redirige_con_error_en_vez_de_500(self, monkeypatch):
        """14-sep-26, auditoría cruzada: antes esta excepción subía sin
        capturar hasta el handler genérico -- JSON crudo en vez de volver a
        la webapp con un error legible."""
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "MP_OAUTH_CLIENT_ID", "cid-de-prueba")
        guardar_mock = AsyncMock()
        monkeypatch.setattr(woc, "guardar_conexion", guardar_mock)
        monkeypatch.setattr(woc.MercadoPagoService, "intercambiar_code",
                             AsyncMock(side_effect=ConnectionError("MP caído (simulado)")))
        self._con_auth()
        try:
            r1 = client.get("/api/mp/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/mp/callback", params={"code": "c", "state": state}, follow_redirects=False)
        finally:
            self._sin_auth()
        assert r2.status_code in (302, 307)
        assert "mp_error=1" in r2.headers["location"]
        guardar_mock.assert_not_called()

    def test_callback_falla_guardar_conexion_redirige_con_error_en_vez_de_500(self, monkeypatch):
        monkeypatch.setattr(woc, "MP_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "MP_OAUTH_CLIENT_ID", "cid-de-prueba")
        monkeypatch.setattr(woc, "guardar_conexion", AsyncMock(side_effect=RuntimeError("Postgres caído (simulado)")))
        monkeypatch.setattr(woc.MercadoPagoService, "intercambiar_code", AsyncMock(return_value={
            "access_token": "tok", "refresh_token": "ref", "expires_in": 100, "user_id": 1,
        }))
        self._con_auth()
        try:
            r1 = client.get("/api/mp/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/mp/callback", params={"code": "c", "state": state}, follow_redirects=False)
        finally:
            self._sin_auth()
        assert r2.status_code in (302, 307)
        assert "mp_error=1" in r2.headers["location"]

    def test_estado_conectado(self, monkeypatch):
        # Onboarding Fase 1, lote 2, tajada D2 (9-sep-26): ya no pasa por
        # svc.sheets -- services.oauth_connections.leer_conexion directo.
        monkeypatch.setattr(woc, "leer_conexion", AsyncMock(return_value={"servicio": "mp"}))
        r = client.get("/api/mp/estado")
        assert r.status_code == 200
        assert r.json() == {"conectado": True}

    def test_estado_no_conectado(self, monkeypatch):
        monkeypatch.setattr(woc, "leer_conexion", AsyncMock(return_value=None))
        r = client.get("/api/mp/estado")
        assert r.status_code == 200
        assert r.json() == {"conectado": False}


class TestGmailConnect:
    """/api/gmail/conectar, /api/gmail/callback, /api/gmail/estado -- jul-31,
    mismo patrón que TestMercadoPagoConnect pero contra los endpoints de
    Google (reusa GOOGLE_OAUTH_CLIENT_ID/SECRET, el mismo client del login,
    no uno nuevo)."""

    def _con_auth(self, email="dani@example.com"):
        wm.app.dependency_overrides[require_auth] = lambda: email

    def _sin_auth(self):
        wm.app.dependency_overrides[require_auth] = lambda: None

    def test_conectar_401_sin_auth(self, monkeypatch):
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        r = client.get("/api/gmail/conectar")
        assert r.status_code == 401

    def test_conectar_503_sin_configurar(self, monkeypatch):
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", False)
        self._con_auth()
        try:
            r = client.get("/api/gmail/conectar")
        finally:
            self._sin_auth()
        assert r.status_code == 503

    def test_conectar_devuelve_url_con_scope_readonly_y_prompt_consent(self, monkeypatch):
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "GOOGLE_OAUTH_CLIENT_ID", "cid-de-prueba")
        self._con_auth()
        try:
            r = client.get("/api/gmail/conectar")
        finally:
            self._sin_auth()
        assert r.status_code == 200
        url = r.json()["url"]
        assert "accounts.google.com/o/oauth2/v2/auth" in url
        assert "client_id=cid-de-prueba" in url
        assert "gmail.readonly" in url
        assert "access_type=offline" in url
        assert "prompt=consent" in url
        assert "state=" in url

    def test_callback_401_sin_auth(self, monkeypatch):
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        r = client.get("/api/gmail/callback", params={"code": "x", "state": "y"})
        assert r.status_code == 401

    def test_callback_state_invalido_redirige_con_error_sin_llamar_a_google(self, monkeypatch):
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        intercambiar_mock = AsyncMock()
        monkeypatch.setattr(woc.GmailOAuthService, "intercambiar_code", intercambiar_mock)
        self._con_auth()
        try:
            r = client.get("/api/gmail/callback", params={"code": "x", "state": "state-que-no-coincide"},
                            follow_redirects=False)
        finally:
            self._sin_auth()
        assert r.status_code in (302, 307)
        assert "gmail_error=1" in r.headers["location"]
        intercambiar_mock.assert_not_called()

    def test_callback_ok_guarda_la_conexion_y_redirige(self, monkeypatch):
        # Onboarding Fase 1, lote 2, tajada D-mirror (9-sep-26): el callback
        # ya no depende de svc.sheets -- guardar_conexion() se llama directo
        # (services.oauth_connections), el espejo a Sheets se retiró.
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "GOOGLE_OAUTH_CLIENT_ID", "cid-de-prueba")
        guardar_mock = AsyncMock()
        monkeypatch.setattr(woc, "guardar_conexion", guardar_mock)
        intercambiar_mock = AsyncMock(return_value={
            "access_token": "tok-gmail", "refresh_token": "ref-gmail", "expires_in": 3599,
        })
        monkeypatch.setattr(woc.GmailOAuthService, "intercambiar_code", intercambiar_mock)

        self._con_auth()
        try:
            r1 = client.get("/api/gmail/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/gmail/callback", params={"code": "el-code", "state": state},
                             follow_redirects=False)
        finally:
            self._sin_auth()

        assert r2.status_code in (302, 307)
        assert "gmail_conectado=1" in r2.headers["location"]
        guardar_mock.assert_called_once()
        args = guardar_mock.call_args[0]
        assert args[0] == "gmail"
        assert args[1] == "tok-gmail"
        assert args[2] == "ref-gmail"
        assert args[5] == "dani@example.com"
        expira = datetime.fromisoformat(args[3])
        assert expira.utcoffset().total_seconds() == 0

    def test_callback_falla_intercambiar_code_redirige_con_error_en_vez_de_500(self, monkeypatch):
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        monkeypatch.setattr(woc, "GOOGLE_OAUTH_CLIENT_ID", "cid-de-prueba")
        guardar_mock = AsyncMock()
        monkeypatch.setattr(woc, "guardar_conexion", guardar_mock)
        monkeypatch.setattr(woc.GmailOAuthService, "intercambiar_code",
                             AsyncMock(side_effect=ConnectionError("Google caído (simulado)")))
        self._con_auth()
        try:
            r1 = client.get("/api/gmail/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/gmail/callback", params={"code": "c", "state": state}, follow_redirects=False)
        finally:
            self._sin_auth()
        assert r2.status_code in (302, 307)
        assert "gmail_error=1" in r2.headers["location"]
        guardar_mock.assert_not_called()

    def test_callback_sin_refresh_token_redirige_con_error(self, monkeypatch):
        # Puede pasar si el usuario ya había aceptado antes sin prompt=consent
        # -- sin refresh_token no hay forma de mantener la conexión viva.
        monkeypatch.setattr(woc, "GMAIL_OAUTH_ENABLED", True)
        guardar_mock = AsyncMock()
        monkeypatch.setattr(woc, "guardar_conexion", guardar_mock)
        intercambiar_mock = AsyncMock(return_value={"access_token": "tok-gmail", "expires_in": 3599})
        monkeypatch.setattr(woc.GmailOAuthService, "intercambiar_code", intercambiar_mock)

        self._con_auth()
        try:
            r1 = client.get("/api/gmail/conectar")
            state = r1.json()["url"].split("state=")[1]
            r2 = client.get("/api/gmail/callback", params={"code": "el-code", "state": state},
                             follow_redirects=False)
        finally:
            self._sin_auth()

        assert "gmail_error=1" in r2.headers["location"]
        guardar_mock.assert_not_called()

    def test_estado_conectado(self, monkeypatch):
        # Onboarding Fase 1, lote 2, tajada D3 (9-sep-26): ya no pasa por
        # svc.sheets -- services.oauth_connections.leer_conexion directo.
        monkeypatch.setattr(woc, "leer_conexion", AsyncMock(return_value={"servicio": "gmail"}))
        r = client.get("/api/gmail/estado")
        assert r.status_code == 200
        assert r.json() == {"conectado": True}

    def test_estado_no_conectado(self, monkeypatch):
        monkeypatch.setattr(woc, "leer_conexion", AsyncMock(return_value=None))
        r = client.get("/api/gmail/estado")
        assert r.status_code == 200
        assert r.json() == {"conectado": False}


class TestImportarPdfResumen:
    """/api/pdf/resumen (ago-3, unificado ago-14) -- sube CUALQUIER resumen
    de tarjeta (Santander, Visa/Mastercard del BNA, o Mercado Pago); el
    backend auto-detecta el banco por contenido, así que ya no hay un
    endpoint separado por banco (pedido de Martin: "un único ingreso para
    cualquier tipo de resumen"). `extraer_texto_pdf` se monkeypatchea --
    cada parser ya tiene su contrato probado en su test dedicado."""

    TEXTO_SANTANDER = (
        "Santander Río\nRESUMEN DE CUENTA\nVISA\n"
        "Cuenta: IVA: CONSUMIDOR FINAL\nPEREZ JUANA\n"
        "CIERRE 02 Jul 26VENCIMIENTO 13 Jul 26\n"
        "Fecha Comprobante Referencia $ U$S\n"
        "SALDO ANTERIOR 100.000,00 0,00\n"
        "26 Junio 03 SU PAGO EN PESOS 100.000,00-\n"
        "________________________________________________________________________________________________________________\n"
        "26 Mayo 28 662356 K TIENDA ROPA 10.000,00\n"
        "Tarjeta 4821 Total Consumos de PEREZ JUANA 10.000,00 * 0,00 *\n"
    )
    TEXTO_VISA_BNA = (
        "PAGINA:\nTITULAR DE CUENTA:\nVISA SIGNATURE\n"
        "FERREYRA PEREZ\nFERREYRA PEREZ\nCALLE FALSA 123\n"
        "       06.06.26     001111*    FARMACIA                                                       2.000,00\n"
        "       Tarjeta 7101 Total Consumos de PEREZ FERREYRA                                          2.000,00              0,00  _\n"
    )

    @pytest.fixture(autouse=True)
    def _pdf_import_infra(self, monkeypatch):
        # D1 (9-sep-26): _procesar_pdf_directo ahora construye un
        # PdfImportContext real (Postgres) en vez de recibir svc.sheets por
        # DI -- sin este parche, cada test dispara conexiones Postgres
        # reales (timeouts de ~30s, fallos no determinísticos). fake_sheets
        # ya implementa la interfaz completa (viene de sustituir SheetsService
        # en todos los demás tests de este archivo). nombre_persona (para
        # el aviso de titular_coincide, antes _config_de(auth)["nombre"])
        # es una identidad aparte (fincheck.card_signatures), default "" acá;
        # los tests de titular_coincide lo overridean puntualmente.
        import services.pdf_estado_cuenta as pec
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(pec, "PdfImportContext", lambda *a, **k: fake_sheets)
        monkeypatch.setattr(ledger_pg_module._store, "nombre_persona", AsyncMock(return_value=""))

    def _subir(self, monkeypatch, texto=None, nombre_archivo="resumen.pdf", categoria="Ropa"):
        import services.pdf_estado_cuenta as pec
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: texto if texto is not None else self.TEXTO_SANTANDER)
        monkeypatch.setattr(fake_sheets, "registrar_movimiento_detectado", AsyncMock())
        monkeypatch.setattr(fake_sheets, "existe_movimiento_por_monto_fecha", AsyncMock(return_value=False))
        monkeypatch.setattr(fake_sheets, "existe_en_gastos_bot", AsyncMock(return_value=False))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={"categoria": categoria}))
        return client.post("/api/pdf/resumen", files={"archivo": (nombre_archivo, b"%PDF-1.4\ncontenido-pdf-falso", "application/pdf")})

    def test_extension_invalida_422(self, monkeypatch):
        r = self._subir(monkeypatch, nombre_archivo="resumen.txt")
        assert r.status_code == 422

    def test_pdf_no_reconocido_pide_consentimiento_sin_analizarlo(self, monkeypatch):
        # ago-21: un banco no soportado (ej. BBVA) ya no tira 422 directo --
        # se le pregunta al usuario antes de mandar el PDF a revisión.
        r = self._subir(monkeypatch, texto="un PDF cualquiera sin marca de tarjeta")
        assert r.status_code == 200
        assert r.json() == {"reconocido": False, "requiere_consentimiento": True}

    def test_pdf_no_reconocido_con_consentimiento_se_manda_a_revision(self, monkeypatch):
        import services.pdf_estado_cuenta as pec
        enviar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "un PDF cualquiera sin marca de tarjeta")
        monkeypatch.setattr(pec, "enviar_pdf_para_revision", enviar_mock)
        r = client.post(
            "/api/pdf/resumen",
            files={"archivo": ("resumen.pdf", b"%PDF-1.4\ncontenido-pdf-falso", "application/pdf")},
            data={"consentimiento": "true"},
        )
        assert r.status_code == 200
        assert r.json() == {"reconocido": False, "enviado_para_revision": True}
        enviar_mock.assert_called_once()

    def test_pdf_no_reconocido_falla_el_envio_a_revision_no_da_200(self, monkeypatch):
        # 24-sep-26, hallazgo de auditoría: si Telegram falla, esto NO puede
        # devolver 200 con enviado_para_revision=False -- en el camino async
        # (worker) un 200/dict sin excepción se interpreta como éxito y
        # borra el PDF sin dejar forma de reintentar. Acá (camino sync, sin
        # cola configurada) el equivalente correcto es un error explícito.
        import services.pdf_estado_cuenta as pec
        enviar_mock = AsyncMock(return_value=False)
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: "un PDF cualquiera sin marca de tarjeta")
        monkeypatch.setattr(pec, "enviar_pdf_para_revision", enviar_mock)
        r = client.post(
            "/api/pdf/resumen",
            files={"archivo": ("resumen.pdf", b"%PDF-1.4\ncontenido-pdf-falso", "application/pdf")},
            data={"consentimiento": "true"},
        )
        assert r.status_code == 502
        enviar_mock.assert_called_once()

    def test_pdf_reconocido_ignora_el_flag_de_consentimiento(self, monkeypatch):
        # Un banco SÍ soportado no pasa por el circuito de consentimiento
        # aunque el frontend mande el flag (no debería, pero no hay que
        # confiar en el cliente): se procesa normal.
        import services.pdf_estado_cuenta as pec
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: self.TEXTO_SANTANDER)
        monkeypatch.setattr(fake_sheets, "registrar_movimiento_detectado", AsyncMock())
        monkeypatch.setattr(fake_sheets, "existe_movimiento_por_monto_fecha", AsyncMock(return_value=False))
        monkeypatch.setattr(fake_sheets, "existe_en_gastos_bot", AsyncMock(return_value=False))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={"categoria": "Ropa"}))
        r = client.post(
            "/api/pdf/resumen",
            files={"archivo": ("resumen.pdf", b"%PDF-1.4\ncontenido-pdf-falso", "application/pdf")},
            data={"consentimiento": "true"},
        )
        assert r.status_code == 200
        assert r.json()["tipo"] == "VISA"

    def test_contenido_sin_marca_pdf_422(self, monkeypatch):
        # Regresión (auditoría ago-26): la extensión ".pdf" del nombre no
        # alcanza, el contenido tiene que traer la marca real de PDF.
        r = client.post("/api/pdf/resumen",
                         files={"archivo": ("resumen.pdf", b"esto no es un pdf", "application/pdf")})
        assert r.status_code == 422

    def test_marca_pdf_corrida_unos_bytes_no_es_422(self, monkeypatch):
        """Bug real (24-ago-26, reportado por Martin): exigir "%PDF-" justo
        en el byte 0 rechazaba PDFs reales subidos desde el celular -- la
        especificación de PDF tolera un preámbulo antes de la marca (hasta
        1024 bytes), algunos flujos de descarga/compartir de celular lo
        agregan sin que el archivo deje de ser un PDF válido."""
        import services.pdf_estado_cuenta as pec
        monkeypatch.setattr(pec, "extraer_texto_pdf", lambda contenido: self.TEXTO_SANTANDER)
        monkeypatch.setattr(fake_sheets, "registrar_movimiento_detectado", AsyncMock())
        monkeypatch.setattr(fake_sheets, "existe_movimiento_por_monto_fecha", AsyncMock(return_value=False))
        monkeypatch.setattr(fake_sheets, "existe_en_gastos_bot", AsyncMock(return_value=False))
        monkeypatch.setattr(ws.claude, "clasificar_gasto", AsyncMock(return_value={"categoria": "Ropa"}))
        contenido = b"\x00\x00\x00%PDF-1.4\ncontenido-pdf-falso"
        r = client.post("/api/pdf/resumen", files={"archivo": ("resumen.pdf", contenido, "application/pdf")})
        assert r.status_code == 200

    def test_cuota_de_sheets_agotada_da_429_no_422(self, monkeypatch):
        """Bug real (24-ago-26): un catch-all genérico atrapaba también un
        APIError de cuota agotada (Sheets 429, ej. un resumen con muchos
        consumos que dispara muchas lecturas) y lo disfrazaba de "PDF
        inválido" (422) -- un mensaje que no tenía nada que ver con el
        problema real, y un status que no invita a reintentar. Tiene que
        pasar al manejador global (sheets_api_error_handler), que da 429
        con un mensaje honesto."""
        from gspread.exceptions import APIError
        import services.pdf_estado_cuenta as pec

        class _FakeResponse:
            def json(self):
                return {"error": {"code": 429, "message": "Quota exceeded"}}

        async def _falla_con_429(*a, **kw):
            raise APIError(_FakeResponse())

        monkeypatch.setattr(pec, "procesar_pdf_resumen", _falla_con_429)
        r = client.post("/api/pdf/resumen",
                         files={"archivo": ("resumen.pdf", b"%PDF-1.4\ncontenido-pdf-falso", "application/pdf")})
        assert r.status_code == 429
        assert "ocupado" in r.json()["detail"].lower()

    def test_marca_pdf_mas_alla_de_1024_bytes_sigue_siendo_422(self, monkeypatch):
        contenido = b"0" * 1024 + b"%PDF-1.4\ncontenido-pdf-falso"
        r = client.post("/api/pdf/resumen", files={"archivo": ("resumen.pdf", contenido, "application/pdf")})
        assert r.status_code == 422

    def test_archivo_que_supera_el_limite_413(self, monkeypatch):
        # Regresión (auditoría ago-26): sin límite, un archivo enorme podía
        # comerse toda la memoria del proceso antes de siquiera validarlo.
        contenido = b"%PDF-1.4\n" + b"0" * (wpi.PDF_MAX_BYTES + 1)
        r = client.post("/api/pdf/resumen",
                         files={"archivo": ("resumen.pdf", contenido, "application/pdf")})
        assert r.status_code == 413

    def test_importa_consumos_de_santander_y_devuelve_resumen(self, monkeypatch):
        r = self._subir(monkeypatch)
        assert r.status_code == 200
        body = r.json()
        assert body["tipo"] == "VISA"
        assert body["titular"] == "PEREZ JUANA"
        assert body["ultimos4"] == "4821"
        assert body["consumos"] == 1
        fake_sheets.registrar_movimiento_detectado.assert_called_once_with(
            "SANTANDER_VISA", "pdf-santander-4821-662356", "gasto", "TIENDA ROPA [Ropa]", 10000.0,
            fecha_real="28/05/2026", categoria_sugerida="Ropa", reconciliation_transaction_id=None)

    def test_importa_visa_bna_sin_sesion_postgres_queda_pendiente_de_clasificar(self, monkeypatch):
        # Mismo endpoint, PDF de otro banco -- confirma el auto-detect,
        # no solo el primer formato de la cadena. Este test client no tiene
        # sesión real (sin user_id de Postgres) -- ago-26, sin eso no se
        # puede resolver fincheck.card_signatures, así que la tarjeta 7101
        # (aunque sea la del titular) queda pendiente de clasificar en vez
        # de itemizarse a ciegas (ver services/pdf_estado_cuenta.py::
        # procesar_pdf_bna_visa). El flujo CON sesión real está cubierto
        # en tests/test_pdf_estado_cuenta.py con card_signatures ya tageado.
        r = self._subir(monkeypatch, texto=self.TEXTO_VISA_BNA, categoria="Hogar")
        assert r.status_code == 200
        body = r.json()
        assert body["tipo"] == "VISA"
        assert body["titular"] == "FERREYRA PEREZ"
        assert body["consumos"] == 0
        assert body["pendientes_clasificar"] == [
            {"banco": "VISA", "identificador": "7101", "nombre_pdf": "PEREZ FERREYRA", "monto_texto": "2.000,00"},
        ]
        fake_sheets.registrar_movimiento_detectado.assert_not_called()

    def test_titular_coincidente_con_la_cuenta(self, monkeypatch):
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module._store, "nombre_persona", AsyncMock(return_value="Juana"))
        r = self._subir(monkeypatch)
        assert r.json()["titular_coincide"] is True

    def test_titular_no_coincide_avisa_sin_bloquear(self, monkeypatch):
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module._store, "nombre_persona", AsyncMock(return_value="Daniela"))
        r = self._subir(monkeypatch)
        assert r.status_code == 200
        assert r.json()["titular_coincide"] is False
        # No bloquea: los consumos igual quedan pendientes para que la
        # persona decida en Registros si sigue o no.
        fake_sheets.registrar_movimiento_detectado.assert_called_once()

    def test_con_cola_responde_202_sin_procesar_en_la_request(self, monkeypatch):
        jobs = MagicMock()
        jobs.crear = AsyncMock(return_value={"status": "queued"})
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        procesar = AsyncMock()
        monkeypatch.setattr(wpi, "_procesar_pdf_directo", procesar)

        r = client.post(
            "/api/pdf/resumen",
            files={"archivo": ("resumen.pdf", b"%PDF-1.4\ncontenido", "application/pdf")},
        )

        assert r.status_code == 202
        assert r.json()["status"] == "queued"
        assert len(r.json()["job_id"]) == 32
        jobs.crear.assert_awaited_once()
        assert jobs.crear.await_args.kwargs["job_id"] == hashlib.sha256(
            wpi.PDF_IMPORT_JOB_VERSION + b"\0" + jobs.crear.await_args.kwargs["user_id"].encode("utf-8")
            + b"\0" + b"\x00" + b"%PDF-1.4\ncontenido"
        ).hexdigest()[:32]
        procesar.assert_not_awaited()

    def test_reintentar_con_consentimiento_usa_otro_job_id(self, monkeypatch):
        """Bug real, 3-sep-26: subir el mismo PDF sin consentimiento y
        despues aceptar (consentimiento=True) generaba el MISMO job_id
        (el hash no incluia el flag) -- el segundo POST devolvia el
        resultado viejo cacheado ("requiere_consentimiento") en vez de
        mandar el PDF a revision por Telegram. El job_id de cada intento
        tiene que ser distinto."""
        jobs = MagicMock()
        jobs.crear = AsyncMock(return_value={"status": "queued"})
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        monkeypatch.setattr(wpi, "_procesar_pdf_directo", AsyncMock())
        contenido = b"%PDF-1.4\ncontenido"

        r1 = client.post("/api/pdf/resumen", files={"archivo": ("r.pdf", contenido, "application/pdf")})
        r2 = client.post(
            "/api/pdf/resumen", data={"consentimiento": "true"},
            files={"archivo": ("r.pdf", contenido, "application/pdf")},
        )

        job_id_sin_consentimiento = r1.json()["job_id"]
        job_id_con_consentimiento = r2.json()["job_id"]
        assert job_id_sin_consentimiento != job_id_con_consentimiento

    def test_estado_job_exige_owner_y_devuelve_resultado(self, monkeypatch):
        jobs = MagicMock()
        jobs.obtener = AsyncMock(return_value={
            "status": "succeeded", "result": {"tipo": "MP"},
            "error": None, "attempts": 1,
        })
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        job_id = "a" * 32

        r = client.get(f"/api/pdf/resumen/jobs/{job_id}")

        assert r.status_code == 200
        assert r.json()["result"] == {"tipo": "MP"}
        jobs.obtener.assert_awaited_once_with(
            job_id, user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14")

    def test_lista_jobs_del_usuario_para_recuperar_desde_otra_pestana(self, monkeypatch):
        jobs = MagicMock()
        jobs.listar = AsyncMock(return_value=[{
            "id": "f" * 32, "status": "failed", "filename": "visa.pdf",
            "result": None, "error": "parser", "attempts": 1,
            "updated_at": "2026-08-29T23:00:00+00:00",
        }])
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)

        r = client.get("/api/pdf/resumen/jobs")

        assert r.status_code == 200
        assert r.json()["jobs"][0]["job_id"] == "f" * 32
        jobs.listar.assert_awaited_once_with(user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14")

    def test_reintenta_job_fallido_del_mismo_usuario(self, monkeypatch):
        jobs = MagicMock()
        jobs.reintentar = AsyncMock(return_value={"status": "queued"})
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        job_id = "d" * 32

        r = client.post(f"/api/pdf/resumen/jobs/{job_id}/reintentar")

        assert r.status_code == 200
        assert r.json() == {"job_id": job_id, "status": "queued"}
        jobs.reintentar.assert_awaited_once_with(
            job_id, user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14")

    def test_marca_visto_del_lado_del_servidor(self, monkeypatch):
        """Bug real, 31-ago-26: localStorage no es confiable en Safari
        standalone/PWA (iPhone) -- el "ya lo vi" tiene que poder confirmarse
        contra el servidor, no solo del lado del cliente."""
        jobs = MagicMock()
        jobs.marcar_visto = AsyncMock(return_value=True)
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        job_id = "e" * 32

        r = client.post(f"/api/pdf/resumen/jobs/{job_id}/visto")

        assert r.status_code == 200
        assert r.json() == {"job_id": job_id, "ack": True}
        jobs.marcar_visto.assert_awaited_once_with(
            job_id, user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14")

    def test_marca_visto_404_si_no_existe_o_es_de_otro_usuario(self, monkeypatch):
        jobs = MagicMock()
        jobs.marcar_visto = AsyncMock(return_value=False)
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)

        r = client.post(f"/api/pdf/resumen/jobs/{'e' * 32}/visto")

        assert r.status_code == 404

    def test_worker_autenticado_completa_y_borra_payload(self, monkeypatch):
        jobs = MagicMock()
        jobs.reclamar = AsyncMock(return_value=({
            "actor_email": "martin@example.com", "filename": "resumen.pdf",
            "consentimiento": False, "user_id": "uid-martin",
        }, "lease-1", b"%PDF-1.4"))
        jobs.completar = AsyncMock(return_value=True)
        jobs.fallar = AsyncMock(return_value=True)
        monkeypatch.setattr(wpi, "PDF_IMPORT_TASK_SECRET", "secreto-test")
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        procesar = AsyncMock(return_value={"tipo": "VISA", "consumos": 2})
        monkeypatch.setattr(wpi, "_procesar_pdf_directo", procesar)

        r = client.post(
            "/api/internal/pdf-import", json={"job_id": "b" * 32},
            headers={"X-Task-Secret": "secreto-test"},
        )

        assert r.status_code == 200
        jobs.completar.assert_awaited_once_with(
            "b" * 32, "lease-1", {"tipo": "VISA", "consumos": 2})
        jobs.fallar.assert_not_awaited()

    def test_worker_clasifica_error_y_no_filtra_mensaje_crudo(self, monkeypatch):
        jobs = MagicMock()
        jobs.reclamar = AsyncMock(return_value=({
            "actor_email": "martin@example.com", "filename": "resumen.pdf",
            "consentimiento": False, "user_id": "uid-martin",
        }, "lease-1", b"%PDF-1.4"))
        jobs.completar = AsyncMock(return_value=True)
        jobs.fallar = AsyncMock(return_value=True)
        monkeypatch.setattr(wpi, "PDF_IMPORT_TASK_SECRET", "secreto-test")
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        detalle_sensible = "conexión a postgresql://usuario:clave@host/db en /etc/config/token.json"
        procesar = AsyncMock(side_effect=ValueError(detalle_sensible))
        monkeypatch.setattr(wpi, "_procesar_pdf_directo", procesar)

        r = client.post(
            "/api/internal/pdf-import", json={"job_id": "c" * 32},
            headers={"X-Task-Secret": "secreto-test"},
        )

        assert r.status_code == 200
        assert r.json() == {"ok": False}
        jobs.fallar.assert_awaited_once()
        args, kwargs = jobs.fallar.await_args
        mensaje_guardado = args[2]
        assert kwargs["error_code"] == "parser_error"
        assert mensaje_guardado == wpi._PDF_ERROR_MENSAJES["parser_error"]
        # nunca se persiste el texto crudo de la excepción (ni fragmentos)
        assert detalle_sensible not in mensaje_guardado
        assert "postgresql://" not in mensaje_guardado
        assert "clave" not in mensaje_guardado
        assert "token.json" not in mensaje_guardado

    def test_worker_clasifica_error_de_base_de_datos(self, monkeypatch):
        import psycopg
        jobs = MagicMock()
        jobs.reclamar = AsyncMock(return_value=({
            "actor_email": "martin@example.com", "filename": "resumen.pdf",
            "consentimiento": False, "user_id": "uid-martin",
        }, "lease-1", b"%PDF-1.4"))
        jobs.completar = AsyncMock(return_value=True)
        jobs.fallar = AsyncMock(return_value=True)
        monkeypatch.setattr(wpi, "PDF_IMPORT_TASK_SECRET", "secreto-test")
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        procesar = AsyncMock(side_effect=psycopg.OperationalError("connection refused at 10.0.0.5"))
        monkeypatch.setattr(wpi, "_procesar_pdf_directo", procesar)

        r = client.post(
            "/api/internal/pdf-import", json={"job_id": "d" * 32},
            headers={"X-Task-Secret": "secreto-test"},
        )

        assert r.status_code == 200
        args, kwargs = jobs.fallar.await_args
        assert kwargs["error_code"] == "database_error"
        assert args[2] == wpi._PDF_ERROR_MENSAJES["database_error"]
        assert "10.0.0.5" not in args[2]
        assert "connection refused" not in args[2]

    def test_worker_falla_el_job_si_no_pudo_enviar_a_revision(self, monkeypatch):
        # 24-sep-26, hallazgo de auditoría: antes _procesar_pdf_directo
        # devolvía {"enviado_para_revision": False} como resultado NORMAL,
        # el worker llamaba jobs.completar() (éxito) y borraba el PDF sin
        # dejar ningún job "failed" para reintentar. Ahora tiene que fallar
        # el job de verdad, preservando el payload.
        jobs = MagicMock()
        jobs.reclamar = AsyncMock(return_value=({
            "actor_email": "martin@example.com", "filename": "resumen.pdf",
            "consentimiento": True, "user_id": "uid-martin",
        }, "lease-1", b"%PDF-1.4"))
        jobs.completar = AsyncMock(return_value=True)
        jobs.fallar = AsyncMock(return_value=True)
        monkeypatch.setattr(wpi, "PDF_IMPORT_TASK_SECRET", "secreto-test")
        monkeypatch.setattr(wpi, "_pdf_jobs_store", lambda: jobs)
        procesar = AsyncMock(side_effect=wpi.EnvioRevisionFallido("no se pudo mandar a telegram"))
        monkeypatch.setattr(wpi, "_procesar_pdf_directo", procesar)

        r = client.post(
            "/api/internal/pdf-import", json={"job_id": "f" * 32},
            headers={"X-Task-Secret": "secreto-test"},
        )

        assert r.status_code == 200
        assert r.json() == {"ok": False}
        jobs.completar.assert_not_awaited()
        jobs.fallar.assert_awaited_once()
        args, kwargs = jobs.fallar.await_args
        assert kwargs["error_code"] == "revision_send_failed"
        assert args[2] == wpi._PDF_ERROR_MENSAJES["revision_send_failed"]

    def test_worker_rechaza_header_incorrecto(self, monkeypatch):
        monkeypatch.setattr(wpi, "PDF_IMPORT_TASK_SECRET", "secreto-test")
        r = client.post(
            "/api/internal/pdf-import", json={"job_id": "b" * 32},
            headers={"X-Task-Secret": "otro"},
        )
        assert r.status_code == 403


class TestTarjetasClasificar:
    """POST /api/tarjetas/clasificar (ago-26) -- resuelve un identificador
    de tarjeta de pendientes_clasificar (ver TestImportarPdfResumen).
    Depende de require_ledger_user_id + SharedLedgerStore, mismo store
    Postgres que "Compartido" -- se fake-ea igual que TestMiSplitwise."""

    def _store(self):
        store = MagicMock()
        # None = no había ninguna fila en card_pending para este identificador
        # (ya estaba tageada, o nunca quedó pendiente) -- los tests de acá
        # abajo no ejercitan el lump-sum retroactivo, ver TestTarjetasClasificarLumpSumRetroactivo.
        store.tagear_card_signature = AsyncMock(return_value=None)
        store.crear_persona_bilateral = AsyncMock(return_value=("uid-nuevo", "group-nuevo"))
        return store

    def test_es_mia_linkea_al_propio_usuario(self, monkeypatch, _fake_ledger_user_id):
        store = self._store()
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)

        r = client.post("/api/tarjetas/clasificar", json={"banco": "VISA", "identificador": "7101"})

        assert r.status_code == 200
        assert r.json() == {"ok": True, "persona_user_id": "test-user-id"}
        store.tagear_card_signature.assert_called_once_with("test-user-id", "VISA", "7101", "test-user-id")
        store.crear_persona_bilateral.assert_not_called()

    def test_es_de_alguien_ya_conocido(self, monkeypatch, _fake_ledger_user_id):
        store = self._store()
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)

        r = client.post("/api/tarjetas/clasificar", json={
            "banco": "VISA", "identificador": "7102", "persona_user_id": "uid-bea",
        })

        assert r.status_code == 200
        assert r.json() == {"ok": True, "persona_user_id": "uid-bea"}
        store.tagear_card_signature.assert_called_once_with("test-user-id", "VISA", "7102", "uid-bea")
        store.crear_persona_bilateral.assert_not_called()

    def test_es_de_alguien_nuevo_crea_persona_bilateral(self, monkeypatch, _fake_ledger_user_id):
        store = self._store()
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)

        r = client.post("/api/tarjetas/clasificar", json={
            "banco": "MC", "identificador": "3", "persona_nombre_nueva": "Papá",
        })

        assert r.status_code == 200
        assert r.json() == {"ok": True, "persona_user_id": "uid-nuevo"}
        store.crear_persona_bilateral.assert_called_once_with("test-user-id", "Papá")
        store.tagear_card_signature.assert_called_once_with("test-user-id", "MC", "3", "uid-nuevo")

    def test_ambos_persona_user_id_y_nombre_nueva_es_422(self, monkeypatch, _fake_ledger_user_id):
        store = self._store()
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)

        r = client.post("/api/tarjetas/clasificar", json={
            "banco": "VISA", "identificador": "7102",
            "persona_user_id": "uid-bea", "persona_nombre_nueva": "Bea",
        })

        assert r.status_code == 422
        store.tagear_card_signature.assert_not_called()


class TestTarjetasClasificarLumpSumRetroactivo:
    """Bug real (26-ago-26): tagear una tarjeta que había quedado
    PENDIENTE al importar el PDF nunca escribía su lump-sum en GASTOS TC
    (ese lump-sum solo se genera durante el import, cuando la tarjeta
    todavía no tenía dueño) -- "Tarjeta compartida" en /pagos seguía
    mostrando $0 para el adicional recién tageado. tagear_card_signature
    ahora devuelve la fila de card_pending borrada; el endpoint la usa
    para escribir el lump-sum retroactivo."""

    def _store(self, pendiente):
        store = MagicMock()
        store.tagear_card_signature = AsyncMock(return_value=pendiente)
        store.crear_persona_bilateral = AsyncMock(return_value=("uid-nuevo", "group-nuevo"))
        store.nombre_persona = AsyncMock(return_value="Bea")
        return store

    def test_tageo_retroactivo_a_otra_persona_escribe_el_lump_sum(self, monkeypatch, _fake_ledger_user_id):
        store = self._store({"nombre_pdf": "FERREYRA BEA", "monto_texto": "28.111,00", "mes_str": "ago-26"})
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)
        guardar_pg = AsyncMock(return_value="00000000-0000-0000-0000-000000000077")
        monkeypatch.setattr("services.pdf_estado_cuenta.guardar_gasto_tc_postgres", guardar_pg)

        r = client.post("/api/tarjetas/clasificar", json={
            "banco": "VISA", "identificador": "7102", "persona_user_id": "uid-bea",
        })

        assert r.status_code == 200
        store.nombre_persona.assert_called_once_with("test-user-id", "uid-bea")
        guardar_pg.assert_awaited_once_with(
            ANY, actor_email=None, external_ref="lump-VISA-ago-26-uid-bea",
            mes="ago-26", tarjeta="VISA", descripcion="Bea (VISA)",
            monto_texto="28.111,00", categoria="Bea (VISA)",
            compartido_con_user_id="uid-bea",
            external_ref_legado="lump-VISA-ago-26-Bea",
        )
        identidad = guardar_pg.await_args.args[0]
        assert identidad.mes_a_serial("ago-26") == _mes_a_serial("ago-26")
        assert identidad.limpiar_numero("1.234,56") == _limpiar_numero("1.234,56")

    def test_tageo_retroactivo_como_es_mia_no_escribe_lump_sum(self, monkeypatch, _fake_ledger_user_id):
        """"Es mía" no manda persona_user_id -- el gap conocido (los
        consumos itemizados del titular tampoco se guardaron en su
        momento) no se resuelve acá, pero tampoco debe inventar un
        lump-sum de la propia plata del titular."""
        store = self._store({"nombre_pdf": "VALENZUELA FERREYRA", "monto_texto": "55.870,00", "mes_str": "ago-26"})
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)
        guardar_pg = AsyncMock()
        monkeypatch.setattr("services.pdf_estado_cuenta.guardar_gasto_tc_postgres", guardar_pg)

        r = client.post("/api/tarjetas/clasificar", json={"banco": "VISA", "identificador": "7105"})

        assert r.status_code == 200
        guardar_pg.assert_not_called()
        store.nombre_persona.assert_not_called()

    def test_sin_fila_pendiente_no_escribe_lump_sum(self, monkeypatch, _fake_ledger_user_id):
        """Reasignar una tarjeta YA tageada (CardSignatureRow) no borra
        nada de card_pending -- tagear_card_signature devuelve None, no
        hay lump-sum retroactivo que escribir (ver limitación conocida en
        feature_card_signatures_identificacion_tarjetas: el lump-sum
        VIEJO, a nombre de la persona anterior, queda como estaba)."""
        store = self._store(None)
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)
        guardar_pg = AsyncMock()
        monkeypatch.setattr("services.pdf_estado_cuenta.guardar_gasto_tc_postgres", guardar_pg)

        r = client.post("/api/tarjetas/clasificar", json={
            "banco": "VISA", "identificador": "7102", "persona_user_id": "uid-bea",
        })

        assert r.status_code == 200
        guardar_pg.assert_not_called()


class TestTarjetasPendientes:
    """GET /api/tarjetas/pendientes (26-ago-26) -- bug real reportado por
    Martin: pendientes_clasificar sólo vivía en memoria del frontend (la
    respuesta de un upload puntual), desaparecía al salir de Registros.
    Este endpoint lee fincheck.card_pending, la fuente persistente."""

    def test_devuelve_lo_que_lista_el_store(self, monkeypatch, _fake_ledger_user_id):
        store = MagicMock()
        store.listar_card_pendientes = AsyncMock(return_value=[
            {"banco": "VISA", "identificador": "7102", "nombre_pdf": "FERREYRA BEA", "monto_texto": "28.111,00"},
        ])
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)

        r = client.get("/api/tarjetas/pendientes")

        assert r.status_code == 200
        assert r.json() == {"pendientes": [
            {"banco": "VISA", "identificador": "7102", "nombre_pdf": "FERREYRA BEA", "monto_texto": "28.111,00"},
        ]}
        store.listar_card_pendientes.assert_called_once_with("test-user-id")


class TestTarjetasSignatures:
    """GET /api/tarjetas/signatures (26-ago-26) -- pedido de Martin: poder
    corregir una tarjeta ya clasificada, no solo cargarla una vez."""

    def test_devuelve_lo_que_lista_el_store(self, monkeypatch, _fake_ledger_user_id):
        store = MagicMock()
        store.listar_card_signatures = AsyncMock(return_value=[
            {"banco": "VISA", "identificador": "7102", "persona_user_id": "uid-bea", "persona_nombre": "Bea"},
        ])
        monkeypatch.setattr(wt, "_ledger_svc", lambda: store)

        r = client.get("/api/tarjetas/signatures")

        assert r.status_code == 200
        assert r.json() == {"signatures": [
            {"banco": "VISA", "identificador": "7102", "persona_user_id": "uid-bea", "persona_nombre": "Bea"},
        ]}
        store.listar_card_signatures.assert_called_once_with("test-user-id")


class TestMovimientosPendientes:
    """/api/movimientos-pendientes -- pestaña 'Registros' (jul-30, Fase C):
    equivalente en la webapp de los botones Cargar/Ignorar del bot, para un
    usuario sin chat de Telegram propio (ej. Dani)."""

    def test_listar(self, monkeypatch):
        # Onboarding Fase 1, lote 2, tajada A2 (9-sep-26): ya no pasa por
        # svc.sheets -- DetectedMovementsStore directo, ver main.py.
        store = AsyncMock()
        store.pendientes = AsyncMock(return_value=[
            {"fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000"},
        ])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))
        r = client.get("/api/movimientos-pendientes")
        assert r.status_code == 200
        assert r.json()[0]["detalle"] == "Kiosco"

    def test_listar_pendientes_ledger(self, monkeypatch):
        filas = [{
            "id": "mov-1", "detalle": "Cena", "monto": "10000",
        }]
        store = AsyncMock()
        store.cargado_sin_ledger = AsyncMock(return_value=filas)
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))
        r = client.get("/api/movimientos-pendientes-ledger")
        assert r.status_code == 200
        assert r.json() == filas
        store.cargado_sin_ledger.assert_awaited_once()

    def test_los_3_lectores_funcionan_para_un_usuario_fuera_de_usuarios_webapp(self, monkeypatch):
        """Criterio de aceptación de la tajada A2 (onboarding Fase 1, lote 2,
        9-sep-26), mismo patrón que TestParaHoy (tajada A1): un usuario
        Postgres-only fuera de USUARIOS_WEBAPP tiene que poder listar
        pendientes/historial/pendientes-ledger sin el 409 de _config_de."""
        import services.shared_ledger_db as shared_ledger_db
        from config import USUARIOS_WEBAPP

        email_nuevo = "nueva-sin-sheet@ejemplo.com"
        user_id_nuevo = "11111111-1111-1111-1111-111111111111"
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (user_id_nuevo, "Nueva") if email == email_nuevo else None)
        store = AsyncMock()
        store.pendientes = AsyncMock(return_value=[])
        store.historial = AsyncMock(return_value=[])
        store.cargado_sin_ledger = AsyncMock(return_value=[])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))

        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
        try:
            r1 = client.get("/api/movimientos-pendientes")
            r2 = client.get("/api/movimientos-historial")
            r3 = client.get("/api/movimientos-pendientes-ledger")
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert (r1.status_code, r2.status_code, r3.status_code) == (200, 200, 200)
        assert email_nuevo not in USUARIOS_WEBAPP

    def test_aceptar_rechazar_reabrir_funcionan_para_usuario_fuera_de_usuarios_webapp(self, monkeypatch):
        """B3: las tres mutaciones usan identidad y stores Postgres, sin
        construir Servicios ni exigir spreadsheet_id/USUARIOS_WEBAPP."""
        import services.shared_ledger_db as shared_ledger_db
        from config import USUARIOS_WEBAPP

        email_nuevo = "nueva-sin-sheet@ejemplo.com"
        user_id_nuevo = "11111111-1111-1111-1111-111111111111"
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (user_id_nuevo, "Nueva") if email == email_nuevo else None)
        store = AsyncMock()
        store.leer = AsyncMock(side_effect=[
            {"fuente": "MP", "id": "a", "tipo": "gasto", "detalle": "Kiosco",
             "monto": "5000", "estado": "PENDIENTE"},
            {"id": "r", "estado": "PENDIENTE"},
            {"id": "o", "estado": "IGNORADO"},
        ])
        store.actualizar_estado = AsyncMock(return_value=True)
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
        try:
            aceptar = client.post("/api/movimientos-pendientes/a/aceptar", json={
                "es_compra_cuotas": False, "mes": "sep-26", "categoria": "Supermercado",
            })
            rechazar = client.post("/api/movimientos-pendientes/r/rechazar")
            reabrir = client.post("/api/movimientos-pendientes/o/reabrir")
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert (aceptar.status_code, rechazar.status_code, reabrir.status_code) == (200, 200, 200)
        assert email_nuevo not in USUARIOS_WEBAPP
        assert [call.args[:3] for call in store.actualizar_estado.await_args_list] == [
            (user_id_nuevo, "a", "CARGADO"),
            (user_id_nuevo, "r", "IGNORADO"),
            (user_id_nuevo, "o", "PENDIENTE"),
        ]

    def test_aceptar_no_encontrado_404(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value=None))
        r = client.post("/api/movimientos-pendientes/no-existe/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 404

    def test_aceptar_ya_resuelto_409(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "CARGADO",
        }))
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 409

    def test_aceptar_fallback_pdf_archiva_transaccion_mail_vinculada(self, monkeypatch):
        transaction_id = "00000000-0000-0000-0000-000000000321"
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA_VISA", "id": "pdf-bna-visa-7101-001111*",
            "tipo": "gasto", "detalle": "Farmacia", "monto": "2000",
            "estado": "PENDIENTE", "reconciliation_transaction_id": transaction_id,
        }))
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source": "mails_bna",
                "source_ref": "detected:mail-original", "deleted_at": None,
                "shared_type": None, "shared_value": None,
                "shared_with_user_id": None,
            }))
        archivar = AsyncMock(return_value=True)
        monkeypatch.setattr(
            _FakePersonalDataStore, "marcar_papelera_transaccion_por_id", archivar)
        monkeypatch.setattr(
            fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        r = client.post(
            "/api/movimientos-pendientes/pdf-bna-visa-7101-001111*/aceptar",
            json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Farmacia"},
        )

        assert r.status_code == 200
        # require_auth está overrideado a None en todo el archivo (línea 51)
        # -> user_id_personal resuelve a config.BOT_OWNER_USER_ID, no a un
        # "test-user-id" literal (eso es de otras clases de este archivo que
        # sí overridean require_auth con un email).
        archivar.assert_awaited_once_with(
            config.BOT_OWNER_USER_ID, transaction_id, reemplazada_por=ANY)
        fake_sheets.actualizar_estado_movimiento.assert_awaited_once_with(
            "pdf-bna-visa-7101-001111*", "CARGADO")

    def test_aceptar_fallback_pdf_archivado_del_mail_falla_da_409_no_500(self, monkeypatch):
        # Caso límite sin cubrir del fallback mail->PDF: la transacción PDF
        # ya se escribió (ON CONFLICT idempotente -- un reintento no la
        # duplica) cuando falla archivar la transacción de mail vinculada.
        # _archivar_transaccion_mail_reconciliada tira RuntimeError a
        # propósito en vez de degradar en silencio (perder esa transacción
        # sin archivar deja el duplicado que todo esto existe para evitar);
        # el handler global de RuntimeError (webapp/backend/main.py) debe
        # convertirlo en 409 con detalle legible, no en un 500 pelado.
        transaction_id = "00000000-0000-0000-0000-000000000321"
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA_VISA", "id": "pdf-bna-visa-7101-001111*",
            "tipo": "gasto", "detalle": "Farmacia", "monto": "2000",
            "estado": "PENDIENTE", "reconciliation_transaction_id": transaction_id,
        }))
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source": "mails_bna",
                "source_ref": "detected:mail-original", "deleted_at": None,
                "shared_type": None, "shared_value": None,
                "shared_with_user_id": None,
            }))
        monkeypatch.setattr(
            _FakePersonalDataStore, "marcar_papelera_transaccion_por_id",
            AsyncMock(return_value=False))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        r = client.post(
            "/api/movimientos-pendientes/pdf-bna-visa-7101-001111*/aceptar",
            json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Farmacia"},
        )

        assert r.status_code == 409
        assert "no pude archivar la transaccion de mail vinculada" in r.json()["detail"].lower()
        # La transacción PDF ya quedó escrita -- un reintento no debe
        # duplicarla (mismo upsert idempotente de siempre).
        assert _FakePersonalDataStore.upserts[-1]["external_ref"] == "pdf-bna-visa-7101-001111*"

    def test_preparar_fallback_compartido_migra_ledger_idempotente(self, monkeypatch):
        transaction_id = "00000000-0000-0000-0000-000000000321"
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source_ref": "detected:mail-original",
                "deleted_at": None, "shared_type": "percentage",
                "shared_value": 50, "shared_with_user_id": SHARED_USER_ID,
            }))
        ledger = AsyncMock()
        ledger.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger.migrar_source_ref = AsyncMock(side_effect=[False, True])
        import services.shared_ledger_db as shared_ledger_db
        monkeypatch.setattr(
            shared_ledger_db, "SharedLedgerStore", MagicMock(return_value=ledger))

        origen = asyncio.run(wm._preparar_reconciliacion_mail_pdf(
            "test-user-id", "pdf-bna-visa-7101-001111*",
            {"reconciliation_transaction_id": transaction_id},
        ))

        assert origen["id"] == transaction_id
        assert ledger.migrar_source_ref.await_args_list[0].args == (
            "group-1", "movimiento:mail-original",
            "movimiento:pdf-bna-visa-7101-001111*", "test-user-id")
        assert ledger.migrar_source_ref.await_args_list[1].args == (
            "group-1", "gasto_manual:pdf:pdf-bna-visa-7101-001111*",
            "movimiento:pdf-bna-visa-7101-001111*", "test-user-id")

    # Auditoría de cobertura 17-oct-26: las 4 ramas de error de abajo (sin
    # contar "sin correlación", ya cubierta en otro lado) no tenían ningún
    # test -- incluida la que evita re-conciliar una transacción ya
    # archivada, la más sensible de las cuatro.

    def test_preparar_fallback_transaccion_de_mail_ya_no_existe_409(self, monkeypatch):
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value=None))

        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(wm._preparar_reconciliacion_mail_pdf(
                "test-user-id", "pdf-bna-visa-7101-001111*",
                {"reconciliation_transaction_id": "00000000-0000-0000-0000-000000000321"},
            ))

        assert exc_info.value.status_code == 409
        assert "ya no existe" in exc_info.value.detail.lower()

    def test_preparar_fallback_transaccion_de_mail_ya_conciliada_409(self, monkeypatch):
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": "00000000-0000-0000-0000-000000000321",
                "source_ref": "detected:mail-original", "deleted_at": "2026-10-16T00:00:00",
                "shared_with_user_id": None,
            }))

        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(wm._preparar_reconciliacion_mail_pdf(
                "test-user-id", "pdf-bna-visa-7101-001111*",
                {"reconciliation_transaction_id": "00000000-0000-0000-0000-000000000321"},
            ))

        assert exc_info.value.status_code == 409
        assert "ya fue conciliada" in exc_info.value.detail.lower()

    def test_preparar_fallback_reintento_tras_archivar_sigue_si_la_transaccion_es_nuestra(self, monkeypatch):
        # Auditoría 15-nov-26: si push_cambio fallaba DESPUÉS de archivar el
        # mail, el reintento quedaba trabado para siempre en este 409.
        transaction_id = "00000000-0000-0000-0000-000000000321"
        id_mov = "pdf-bna-visa-7101-001111*"
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source_ref": "detected:mail-original",
                "deleted_at": "2026-10-16T00:00:00", "shared_with_user_id": None,
            }))
        existentes = AsyncMock(return_value={id_mov})
        monkeypatch.setattr(
            _FakePersonalDataStore, "external_refs_transacciones_existentes", existentes,
            raising=False)

        origen = asyncio.run(wm._preparar_reconciliacion_mail_pdf(
            "test-user-id", id_mov, {"reconciliation_transaction_id": transaction_id},
            "gastos_tc",
        ))

        assert origen["_ya_archivada"] is True
        existentes.assert_awaited_once_with("test-user-id", "gastos_tc", [id_mov])

    def test_preparar_fallback_compartido_shared_with_user_id_llega_como_uuid(self, monkeypatch):
        """Bug real de produccion (26-oct-26): psycopg devuelve una columna
        uuid como uuid.UUID, no str -- group_y_personas llamaba .strip()
        asumiendo str y tiraba AttributeError al aceptar un PDF con
        reconciliacion mail->PDF de un gasto compartido."""
        transaction_id = "00000000-0000-0000-0000-000000000321"
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source_ref": "detected:mail-original",
                "deleted_at": None, "shared_type": "percentage",
                "shared_value": 50, "shared_with_user_id": UUID(SHARED_USER_ID),
            }))
        ledger = AsyncMock()
        ledger.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger.migrar_source_ref = AsyncMock(return_value=True)
        import services.shared_ledger_db as shared_ledger_db
        monkeypatch.setattr(
            shared_ledger_db, "SharedLedgerStore", MagicMock(return_value=ledger))

        origen = asyncio.run(wm._preparar_reconciliacion_mail_pdf(
            "test-user-id", "pdf-bna-visa-7101-001111*",
            {"reconciliation_transaction_id": transaction_id},
        ))

        assert origen["id"] == transaction_id
        assert ledger.group_y_personas.await_args.args == ("test-user-id", SHARED_USER_ID)

    def test_preparar_fallback_compartido_sin_grupo_resuelto_409(self, monkeypatch):
        transaction_id = "00000000-0000-0000-0000-000000000321"
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source_ref": "detected:mail-original",
                "deleted_at": None, "shared_type": "percentage",
                "shared_value": 50, "shared_with_user_id": SHARED_USER_ID,
            }))
        ledger = AsyncMock()
        ledger.group_y_personas = AsyncMock(return_value=(None, {}, {}))
        import services.shared_ledger_db as shared_ledger_db
        monkeypatch.setattr(
            shared_ledger_db, "SharedLedgerStore", MagicMock(return_value=ledger))

        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(wm._preparar_reconciliacion_mail_pdf(
                "test-user-id", "pdf-bna-visa-7101-001111*",
                {"reconciliation_transaction_id": transaction_id},
            ))

        assert exc_info.value.status_code == 409
        assert "no pude resolver el grupo" in exc_info.value.detail.lower()
        ledger.migrar_source_ref.assert_not_awaited()

    def test_preparar_fallback_compartido_migracion_falla_dos_veces_409(self, monkeypatch):
        transaction_id = "00000000-0000-0000-0000-000000000321"
        monkeypatch.setattr(
            _FakePersonalDataStore, "obtener_transaccion", AsyncMock(return_value={
                "id": transaction_id, "source_ref": "detected:mail-original",
                "deleted_at": None, "shared_type": "percentage",
                "shared_value": 50, "shared_with_user_id": SHARED_USER_ID,
            }))
        ledger = AsyncMock()
        ledger.group_y_personas = AsyncMock(return_value=("group-1", {}, {}))
        ledger.migrar_source_ref = AsyncMock(side_effect=[False, False])
        import services.shared_ledger_db as shared_ledger_db
        monkeypatch.setattr(
            shared_ledger_db, "SharedLedgerStore", MagicMock(return_value=ledger))

        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(wm._preparar_reconciliacion_mail_pdf(
                "test-user-id", "pdf-bna-visa-7101-001111*",
                {"reconciliation_transaction_id": transaction_id},
            ))

        assert exc_info.value.status_code == 409
        assert "no pude confirmar la migracion" in exc_info.value.detail.lower()
        assert ledger.migrar_source_ref.await_count == 2

    def test_aceptar_categoria_vacia_422(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "   "})
        assert r.status_code == 422

    def test_aceptar_sin_es_compra_cuotas_422(self, monkeypatch):
        """9-sep-26 (decisión explícita de cuotas al aceptar): el campo es
        obligatorio, sin default -- un cliente viejo que todavía no manda
        este campo (pestaña sin recargar tras el deploy) tiene que fallar
        con 422, no caer a "no es cuotas" en silencio."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 422

    def test_aceptar_es_compra_cuotas_true_sin_numeros_queda_pendiente(self, monkeypatch):
        """10-sep-26 (migración 0053, pedido de Martin: "el toggle debería
        ser solo Sí/No"): antes esto daba 422 -- ahora es_compra_cuotas=true
        sin números es válido, queda "confirmado que es cuota, números
        pendientes de la fuente real" (mail/PDF la completa después)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        reemplazar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(_FakePersonalDataStore, "reemplazar_plan_cuotas", reemplazar_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        reemplazar_mock.assert_awaited_once()
        kwargs = reemplazar_mock.call_args.kwargs
        assert kwargs["es_compra_cuotas"] is True
        assert kwargs["installment_number"] is None
        assert kwargs["installment_count"] is None

    def test_aceptar_es_compra_cuotas_true_un_solo_numero_422(self, monkeypatch):
        """Uno solo de los dos sigue siendo un estado contradictorio --
        distinto de "ambos ausentes" (válido, ver test de arriba)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "cuota_actual": 1,
                               "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 422
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "cuotas_total": 6,
                               "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 422

    def test_aceptar_es_compra_cuotas_false_con_numeros_422(self, monkeypatch):
        """Body contradictorio: si no es cuotas, cuota_actual/cuotas_total
        tienen que venir vacíos, no solo ignorarse en silencio."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "cuota_actual": 1, "cuotas_total": 6,
                               "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 422

    def test_aceptar_es_compra_cuotas_rango_invalido_422(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        # cuota_actual > cuotas_total
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "cuota_actual": 10, "cuotas_total": 6,
                               "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 422
        # cuotas_total < 2 (compra única no es "cuotas")
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "cuota_actual": 1, "cuotas_total": 1,
                               "mes": "jul-26", "categoria": "Supermercado"})
        assert r.status_code == 422

    def test_aceptar_es_compra_cuotas_true_ignora_sugerencia_del_parser(self, monkeypatch):
        """La sugerencia del parser (mov["cuotas"]/mov["cuota_actual"]) ya
        NO es la autoridad -- CINE FAN BLACK (el caso real que motivó este
        cambio) llegaba con un 10/18 falso; acá el usuario corrige a 1/6 y
        eso es lo único que se persiste."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Cine Fan Black",
            "monto": "12000", "estado": "PENDIENTE", "cuotas": "18", "cuota_actual": "10",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        reemplazar_mock = AsyncMock(return_value=6)
        monkeypatch.setattr(_FakePersonalDataStore, "reemplazar_plan_cuotas", reemplazar_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "cuota_actual": 1, "cuotas_total": 6,
                               "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        reemplazar_mock.assert_awaited_once()
        kwargs = reemplazar_mock.call_args.kwargs
        assert kwargs["es_compra_cuotas"] is True
        assert kwargs["installment_number"] == 1
        assert kwargs["installment_count"] == 6

    def test_aceptar_es_compra_cuotas_false_no_crea_plan(self, monkeypatch):
        """Aunque el parser haya sugerido cuotas, si el usuario dice que NO
        lo es, reemplazar_plan_cuotas se llama igual (para borrar un plan
        de un reintento anterior si existiera) pero con es_compra_cuotas
        en False -- no crea ninguna fila nueva."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Cine Fan Black",
            "monto": "12000", "estado": "PENDIENTE", "cuotas": "18", "cuota_actual": "10",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        reemplazar_mock = AsyncMock(return_value=0)
        monkeypatch.setattr(_FakePersonalDataStore, "reemplazar_plan_cuotas", reemplazar_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        reemplazar_mock.assert_awaited_once()
        kwargs = reemplazar_mock.call_args.kwargs
        assert kwargs["es_compra_cuotas"] is False
        assert kwargs["installment_number"] is None
        assert kwargs["installment_count"] is None

    def test_aceptar_categoria_nunca_vista_no_rechaza_se_da_de_alta(self, monkeypatch):
        # Bug real (existía desde Fase D, jul-30): a diferencia de /api/gastos
        # (categoría de un desplegable fijo), Registros.jsx ofrece acá
        # "+ Otra categoría..." para armar categorías propias nuevas -- una
        # categoría que NUNCA se vio antes (ni en CATEGORIAS_BASE ni ya
        # registrada como propia) quedaba atrapada en un 422 antes de llegar
        # a la línea que la persiste como propia, así que esa funcionalidad
        # nunca funcionaba en el primer intento.
        monkeypatch.setattr(fake_sheets, "leer_categorias_propias", AsyncMock(return_value=[]))
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        crear_categoria = AsyncMock()
        monkeypatch.setattr(wm, "crear_categoria_propia", crear_categoria)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Mascotas"})

        assert r.status_code == 200
        crear_categoria.assert_awaited_once_with(
            "Mascotas", "martin@example.com")

    def test_aceptar_ok_carga_gasto_y_marca_cargado(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        assert r.json() == {"fila": "00000000-0000-0000-0000-000000000005",
                            "descripcion": "Kiosco", "categoria": "Supermercado", "monto": 5000}
        actualizar_mock.assert_called_once_with("1", "CARGADO")
        push_mock.assert_called_once()
        # id_mov (ago-14): permite que deshacer este gasto devuelva el
        # movimiento original a PENDIENTE (ver services/cambios.py::
        # revertir_estado_movimiento_asociado) en vez de dejarlo CARGADO
        # para siempre sin ningún GASTOS BOT que lo respalde.
        assert push_mock.call_args[0][1] == {
            "tipo": "gasto_bot", "hoja": "GASTOS BOT", "descripcion": "Kiosco", "monto": 5000,
            "id_mov": "1", "transaction_id": "00000000-0000-0000-0000-000000000005",
            "actor_email": "martin@example.com",
        }
        assert _FakePersonalDataStore.upserts[-1]["payment_rail"] == "credit_card"
        assert _FakePersonalDataStore.upserts[-1]["card_id"] == "card:MP:MP"

    def test_aceptar_loguea_tiempos_por_etapa(self, monkeypatch, caplog):
        """Lote 4 (14-sep-26): instrumentación de solo lectura -- no debe
        cambiar el resultado del endpoint, solo agregar un log con el
        desglose por etapa (para medir en producción antes de tocar el
        orden real de las escrituras)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        with caplog.at_level("INFO", logger="uvicorn.error.fincheck"):
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        lineas = [reg.message for reg in caplog.records if "aceptar_movimiento_tiempos" in reg.message]
        assert len(lineas) == 1
        assert "id_mov=1" in lineas[0]
        assert "total_ms=" in lineas[0]
        for etapa in ("leer_movimiento", "categoria_propia", "upsert_transaccion",
                      "undo_gasto", "ledger", "estado_y_diccionario"):
            assert f"{etapa}_ms=" in lineas[0]

    def test_aceptar_falla_upsert_plan_cuotas_no_llega_a_marcar_estado(self, monkeypatch):
        """Migración 0060 (16-sep-26, auditoría cruzada, bug real
        corregido): el plan de cuotas ahora corre DENTRO de la misma
        transacción SQL que el upsert principal (ver
        services/personal_data_db.py::upsert_transaccion_con_resultado,
        reemplazo_plan_cuotas) -- en Postgres real, si el plan falla, TODA
        la transacción se revierte (la fila de transactions tampoco queda
        persistida), así que un reintento ve insertado=True de nuevo en
        vez de quedar atascado con insertado=False y sin cuotas para
        siempre. El fake en memoria de este archivo no modela rollback
        real (no revierte `upserts`/`rows`), pero el contrato HTTP que
        importa acá sigue siendo el mismo: si el plan falla, la excepción
        sube ANTES de registrar el undo o marcar el movimiento resuelto."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Compra en cuotas",
            "monto": "12000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(_FakePersonalDataStore, "reemplazar_plan_cuotas",
                             AsyncMock(side_effect=RuntimeError("Postgres caído (simulado)")))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": True, "cuota_actual": 1, "cuotas_total": 3,
                               "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 409
        actualizar_mock.assert_not_called()
        push_mock.assert_not_called()

    def test_aceptar_consumo_bna_preserva_mails_bna(self, monkeypatch):
        """`tipo` real para un consumo BNA es el nombre de la tarjeta
        ("VISA"/"MASTER"), NUNCA el string "gasto" -- confirmado contra
        MOVIMIENTOS DETECTADOS real (21-ago-26). El fixture anterior usaba
        "gasto" (valor que nunca aparece en producción para un consumo de
        banco), lo que enmascaró un bug real: la condición de ruteo
        comparaba contra ese string exacto y nunca daba verdadero para
        ningún consumo real, así que TODO caía a GASTOS BOT en vez de
        MAILS_BNA. Ver el fix en aceptar_movimiento (usa `es_transferencia`
        en vez de comparar tipo=="gasto")."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA", "id": "mail-1", "tipo": "MASTER", "detalle": "Cabify",
            "monto": "4500", "estado": "PENDIENTE", "tarjeta": "MASTER",
            "ultimos4": "1234", "cuotas": "3", "fecha_real": "15/07/2026",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        r = client.post("/api/movimientos-pendientes/mail-1/aceptar",
                        json={"es_compra_cuotas": False, "mes": "ago-26", "categoria": "Transportes"})

        assert r.status_code == 200
        assert push_mock.call_args[0][1]["hoja"] == "MAILS_BNA"
        assert push_mock.call_args[0][1]["tipo"] == "mail_bna"
        assert push_mock.call_args[0][1]["actor_email"] == "martin@example.com"

    def test_aceptar_consumo_santander_va_a_mails_santander(self, monkeypatch):
        """Fase 2 (ago-18): antes CUALQUIER banco que no fuera 'BNA' caía
        siempre a GASTOS BOT, perdiendo tarjeta/últimos4/cuotas -- Santander
        (el banco real de Dani) ahora tiene su propia hoja de staging, mismo
        camino que ya tenía BNA."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "SANTANDER", "id": "mail-2", "tipo": "VISA", "detalle": "Megatone",
            "monto": "10000", "estado": "PENDIENTE", "tarjeta": "VISA",
            "ultimos4": "4321", "cuotas": "3", "fecha_real": "15/07/2026",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        r = client.post("/api/movimientos-pendientes/mail-2/aceptar",
                        json={"es_compra_cuotas": False, "mes": "ago-26", "categoria": "Hogar"})

        assert r.status_code == 200
        assert push_mock.call_args[0][1]["hoja"] == "MAILS_SANTANDER"
        assert push_mock.call_args[0][1]["tipo"] == "mail_bna"

    def test_aceptar_mail_santander_con_label_libre_resuelve_card_id(self, monkeypatch):
        """Bug real (auditoría 3-dic-26): el mail de Santander trae
        "Santander Visa Crédito"; ni un alias ni la red matchean ese texto
        tal cual y 13 consumos quedaron sin card_id. Se reintenta con la
        red canónica que contiene."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "SANTANDER", "id": "mail-3", "tipo": "gasto", "detalle": "Megatone",
            "monto": "10000", "estado": "PENDIENTE", "tarjeta": "Santander Visa Crédito",
            "fecha_real": "15/07/2026",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        pedidos = []

        async def resolver(self, _user_id, alias, bank=None):
            pedidos.append(alias)
            return "card-visa" if alias == "VISA" else None

        monkeypatch.setattr(_FakePersonalDataStore, "resolver_card_alias", resolver)

        r = client.post("/api/movimientos-pendientes/mail-3/aceptar",
                        json={"es_compra_cuotas": False, "mes": "ago-26", "categoria": "Hogar"})

        assert r.status_code == 200
        assert pedidos == ["Santander Visa Crédito", "VISA"]
        assert _FakePersonalDataStore.upserts[-1]["card_id"] == "card-visa"

    def test_aceptar_consumo_del_pdf_va_a_gastos_tc(self, monkeypatch):
        """Fase 1 (23-ago-26): un consumo detectado por el import de PDF
        (services/pdf_estado_cuenta.py, fuente 'BNA_VISA'/'BNA_MASTERCARD'/
        'MP_PDF'/'SANTANDER_VISA'/'SANTANDER_AMEX') va a GASTOS TC, no a
        GASTOS BOT ni a MAILS_BNA -- antes caía al else genérico y
        CATEGORÍAS/pagos.py (que leen GASTOS TC/CARGAS MANUALES, no GASTOS
        BOT) quedaban sin el consumo. El Nro Op sale del sufijo del id_mov
        (mismo id que arma pdf_estado_cuenta.py); la descripción pierde el
        sufijo '[Categoría]' que le agrega _detalle_consumo -- GASTOS TC ya
        tiene su propia columna F de categoría."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA_VISA", "id": "pdf-bna-visa-7101-016644*", "tipo": "gasto",
            "detalle": "EDENORDIGITAL [Servicios casa]", "monto": "71836", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        r = client.post("/api/movimientos-pendientes/pdf-bna-visa-7101-016644*/aceptar",
                         json={"es_compra_cuotas": False, "mes": "sep-26", "categoria": "Servicios casa"})

        assert r.status_code == 200
        assert r.json()["descripcion"] == "EDENORDIGITAL"
        assert push_mock.call_args[0][1] == {
            "tipo": "gasto_bot", "hoja": "GASTOS TC", "descripcion": "EDENORDIGITAL",
            "monto": 71836.0, "id_mov": "pdf-bna-visa-7101-016644*",
            "transaction_id": "00000000-0000-0000-0000-000000000005",
            "actor_email": "martin@example.com",
        }
        # Bug real (13-oct-26, hallazgo de auditoria): el movimiento no trae
        # mov["tarjeta"] (pdf_estado_cuenta.py no lo pasa cuando no matchea
        # contra mail) y mov["tipo"] es siempre el literal "gasto" -- antes
        # ese "gasto" (truthy) tapaba a tarjeta_pdf ("VISA", resuelto de la
        # fuente BNA_VISA) en la cadena de `or`, y la transaccion quedaba sin
        # card_id. Confirmado real contra produccion: 24 de 141 filas de
        # gastos_tc con card_id NULL, todas de este mismo camino.
        assert _FakePersonalDataStore.upserts[-1]["card_id"] is not None

    def test_aceptar_consumo_en_cuotas_del_pdf_usa_formato_barra_n(self, monkeypatch):
        """Bug real (24-ago-26): _detalle_consumo (services/pdf_estado_
        cuenta.py) le agrega '(N/M)' a un consumo en cuotas para mostrarlo
        en Registros, pero la convención histórica de GASTOS TC/CUOTAS es
        '/M' (ej. 'MEGATONE /24') -- CUOTAS!C hace XLOOKUP contra la
        descripción de GASTOS TC, así que dejarlo en '(N/M)' rompía ese
        cruce para cualquier plan cargado por acá."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA_VISA", "id": "pdf-bna-visa-7101-003333*", "tipo": "gasto",
            "detalle": "COMPU SHOP (3/12) [Hogar]", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        r = client.post("/api/movimientos-pendientes/pdf-bna-visa-7101-003333*/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Hogar"})

        assert r.status_code == 200
        assert _FakePersonalDataStore.upserts[-1]["description"] == "COMPU SHOP /12"

    def test_reintento_tras_advertencia_no_duplica_deshacer(self, monkeypatch):
        """Simula el segundo click después de un "Emova subte": el upsert a
        Postgres es idempotente (mismo id_mov -> mismo external_ref) y no
        insertó una fila nueva (ResultadoUpsertTransaccion.insertado=False).

        Migración 0060 (16-sep-26, auditoría cruzada, bug real corregido):
        ANTES esto significaba "no volver a llamar a push_cambio", pero
        insertado=False solo dice "la fila de transactions ya existía" --
        no dice si el undo se había registrado con éxito. Si el primer
        intento falló DESPUÉS del upsert pero ANTES de push_cambio, ese
        gasto quedaba contabilizado y permanentemente fuera de /deshacer,
        porque ningún reintento futuro volvía a intentarlo. Ahora
        push_cambio SIEMPRE se llama, con una idempotency_key estable
        (Postgres decide si ya existe, no el caller) -- no duplica la
        entrada si el primer intento sí había tenido éxito."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(_FakePersonalDataStore, "insertado_por_defecto", False)
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        # el estado SIEMPRE se reintenta -- es el propósito del reintento
        actualizar_mock.assert_called_once_with("1", "CARGADO")
        push_mock.assert_awaited_once()
        assert push_mock.call_args.kwargs["idempotency_key"] == "aceptar_movimiento:1:gasto"

    def test_reintento_tras_falla_de_push_cambio_repara_el_undo_faltante(self, monkeypatch):
        """Escenario real que motivó el fix: el primer intento guarda el
        gasto pero push_cambio falla (Postgres caído un instante) -- el
        gasto queda PENDIENTE. Un reintento (insertado=False, mismo id_mov)
        tiene que volver a intentar push_cambio -- antes no lo hacía porque
        estaba gateado por `resultado.insertado`."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock(side_effect=ConnectionError("Postgres caído (simulado)"))
        monkeypatch.setattr(wm, "push_cambio", push_mock)

        primero = client.post("/api/movimientos-pendientes/1/aceptar",
                               json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})
        assert primero.status_code == 500

        monkeypatch.setattr(_FakePersonalDataStore, "insertado_por_defecto", False)
        push_mock.side_effect = None
        push_mock.return_value = None

        segundo = client.post("/api/movimientos-pendientes/1/aceptar",
                               json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert segundo.status_code == 200
        assert push_mock.await_count == 2
        claves = {c.kwargs["idempotency_key"] for c in push_mock.await_args_list}
        assert claves == {"aceptar_movimiento:1:gasto"}

    def test_aceptar_si_falla_marcar_estado_avisa_en_la_respuesta(self, monkeypatch):
        # Bug real (ago-26, "Emova subte"): antes esta excepción se
        # tragaba en silencio -- GASTOS BOT ya había quedado cargado y el
        # cliente recibía un 200 sin ninguna señal de que el movimiento
        # seguía PENDIENTE, así que un reintento (el mismo cartel
        # reapareciendo) volvía a duplicar el gasto.
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento",
                             AsyncMock(side_effect=RuntimeError("Sheets caído")))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        cuerpo = r.json()
        assert cuerpo["fila"] == "00000000-0000-0000-0000-000000000005"
        assert "advertencia" in cuerpo and "no lo vuelvas a cargar" in cuerpo["advertencia"].lower()

    def test_aceptar_falla_push_cambio_del_gasto_no_llega_al_ledger_ni_al_estado(self, monkeypatch):
        """H4 (refactor de aceptar_movimiento, 8-sep-26): pin del
        comportamiento ACTUAL -- a diferencia de actualizar_estado_
        movimiento (que SÍ tiene su propio try/except, ver el test de
        arriba), el push_cambio del gasto (registro de /deshacer) no está
        capturado -- si falla, la excepción sube sin traducirse (acá un
        ConnectionError -> handler global genérico, 500) y ni el ledger
        compartido ni el marcado de estado llegan a ejecutarse, aunque
        Postgres ya haya confirmado."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio",
                             AsyncMock(side_effect=ConnectionError("Postgres caído (simulado)")))
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock()
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 500
        ledger_mock.assert_not_called()
        actualizar_mock.assert_not_called()

    def test_aceptar_transferencia_recibida_resta_del_gasto(self, monkeypatch):
        # Convención del proyecto (handlers/mp_callbacks.py:355-356): recibida
        # resta (negativo), enviada suma (positivo) -- bug real (ago-10): este
        # endpoint nunca aplicaba el signo, cargaba cualquier transferencia
        # recibida como gasto positivo. Cubre los dos literales de "tipo" que
        # usan los distintos watchers: "recibida" (webapp) y
        # "transferencia_recibida" (mp_watcher.py/gmail_watcher.py, Martin).
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "transferencia_recibida",
            "detalle": "lucia@x.com", "monto": "8800", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Servicios digitales"})

        assert r.status_code == 200
        assert r.json()["monto"] == -8800
        assert _FakePersonalDataStore.upserts[-1]["monto_con_signo"] == -8800
        assert _FakePersonalDataStore.upserts[-1]["payment_rail"] == "bank_transfer"
        assert _FakePersonalDataStore.upserts[-1]["card_id"] is None

    def test_aceptar_compartido_crea_entrada_del_ledger_agrupada(self, monkeypatch):
        # Fase 5 del ledger (jul-31, migrado a Postgres 25-ago-26): compartir
        # desde Registros escribe GASTOS BOT con las columnas compartido Y
        # crea el gasto en el ledger de Postgres, agrupados para que
        # /deshacer revierta juntos.
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={"id": "exp-x", "recurrente": False, "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado", "compartido_con": SHARED_USER_ID})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200
        kwargs = _FakePersonalDataStore.upserts[-1]
        assert kwargs["shared_type"] == "percentage"
        assert kwargs["shared_value"] == 2500
        assert kwargs["shared_with_user_id"] == SHARED_USER_ID
        ledger_mock.assert_awaited_once()
        lk = ledger_mock.call_args.kwargs
        assert lk["user_id"] == "test-user-id"
        assert lk["compartido_con"] == SHARED_USER_ID
        assert lk["valor_compartido"] == 2500
        assert lk["recurrencia_tipo"] == "unico"
        assert lk["cantidad"] is None
        assert lk["source_ref"] == "movimiento:1"
        # ago-4, bug real (ahora contra "fecha", no "periodo" -- ver test de
        # fecha_real más abajo para el caso con fecha real distinta del mes
        # de carga): sin fecha_real, cae al primer día de body.mes (jul-26).
        assert lk["fecha"] == date(2026, 7, 1)
        # Los dos push_cambio (gasto_bot + ledger_mov_pg) comparten grupo
        assert push_mock.call_count == 2
        grupos = [c.kwargs.get("grupo") for c in push_mock.call_args_list]
        assert grupos[0] is not None and grupos[0] == grupos[1]

    def test_aceptar_consumo_de_tarjeta_compartido_va_al_mes_de_cierre(self, monkeypatch):
        """30-nov-26 (pedido de Martin): mismo corte que Mis Finanzas. Comprado
        el 24-oct, después del cierre del 22-oct: Compartido nov-26, con la
        fecha real intacta."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA", "id": "1", "tipo": "gasto", "detalle": "Cena", "monto": "5000",
            "estado": "PENDIENTE", "fecha_real": "24/10/2026", "tarjeta": "VISA",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        import services.gmail_watcher as gw
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        cierre = AsyncMock(return_value="nov-26")
        monkeypatch.setattr(gw, "periodo_compartido_tarjeta", cierre)
        ledger_mock = AsyncMock(return_value={"id": "exp-x", "recurrente": False, "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"
        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "dic-26", "categoria": "Supermercado",
                                   "compartido_con": SHARED_USER_ID})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200, r.text
        lk = ledger_mock.call_args.kwargs
        assert lk["fecha"] == date(2026, 10, 24)
        assert lk["periodo"] == "nov-26"
        assert cierre.await_args.args[1:] == ("test-user-id", "VISA", date(2026, 10, 24))

    def test_aceptar_cuotas_de_tarjeta_arrancan_en_el_mes_de_cierre(self, monkeypatch):
        """30-nov-26: MOD*BNA Viajes, 18 cuotas con la Master comprado el
        29-nov (después del cierre del 19-nov): la serie arranca dic-26, no
        en el mes del resumen elegido al aceptar (ene-27)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA", "id": "1", "tipo": "gasto", "detalle": "Viaje", "monto": "41452",
            "estado": "PENDIENTE", "fecha_real": "29/11/2026", "tarjeta": "MASTER",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        import services.gmail_watcher as gw
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(gw, "periodo_compartido_tarjeta", AsyncMock(return_value="dic-26"))
        ledger_mock = AsyncMock(return_value={"id": "rec-x", "recurrente": True, "creado_ahora": True,
                                              "primera_expense_id": "exp-1"})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"
        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "ene-27", "categoria": "Viajes",
                                   "compartido_con": SHARED_USER_ID, "recurrencia_tipo": "fija",
                                   "recurrencia_cantidad": 18})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200, r.text
        lk = ledger_mock.call_args.kwargs
        assert lk["recurrencia_tipo"] == "fija" and lk["cantidad"] == 18
        assert lk["periodo"] == "dic-26"

    def test_aceptar_compartido_conecta_recurrencias_fija_y_mensual_al_motor(self, monkeypatch):
        """Fija y mensual reutilizan compartir_movimiento_pendiente; el
        primer mes es el que se acepta, incluso si el movimiento trae otra
        fecha real."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Compra grande",
            "monto": "12000", "estado": "PENDIENTE", "fecha_real": "15/06/2026",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={
            "id": "rec-1", "recurrente": True, "creado_ahora": True, "primera_expense_id": "exp-1",
        })
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            fija = client.post("/api/movimientos-pendientes/1/aceptar", json={"es_compra_cuotas": False, 
                "mes": "ago-26", "categoria": "Hogar", "compartido_con": SHARED_USER_ID,
                "recurrencia_tipo": "fija", "recurrencia_cantidad": 3,
            })
            assert fija.status_code == 200
            fija_kwargs = ledger_mock.call_args.kwargs
            assert fija_kwargs["recurrencia_tipo"] == "fija"
            assert fija_kwargs["cantidad"] == 3
            # Una recurrencia SIEMPRE arranca en "mes de carga" (ago-26),
            # nunca en fecha_real (jun-26) -- ver comentario en main.py.
            assert fija_kwargs["fecha"] == date(2026, 8, 1)
            assert fija_kwargs["source_ref"] == "movimiento:1"

            ledger_mock.reset_mock()
            mensual = client.post("/api/movimientos-pendientes/1/aceptar", json={"es_compra_cuotas": False, 
                "mes": "sep-26", "categoria": "Hogar", "compartido_con": SHARED_USER_ID,
                "recurrencia_tipo": "mensual",
            })
            assert mensual.status_code == 200
            mensual_kwargs = ledger_mock.call_args.kwargs
            assert mensual_kwargs["recurrencia_tipo"] == "mensual"
            assert mensual_kwargs["cantidad"] is None
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

    def test_aceptar_recurrencia_fija_requiere_cantidad(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Compra",
            "monto": "12000", "estado": "PENDIENTE",
        }))

        r = client.post("/api/movimientos-pendientes/1/aceptar", json={"es_compra_cuotas": False, 
            "mes": "ago-26", "categoria": "Hogar", "compartido_con": SHARED_USER_ID,
            "recurrencia_tipo": "fija",
        })

        assert r.status_code == 422

    def test_aceptar_compartido_con_porcentaje_o_monto_fijo_personalizado(self, monkeypatch):
        # Bug real (ago-10): antes este endpoint forzaba 50% fijo sin dejar
        # elegir -- un gasto que no fue mitad y mitad quedaba mal cargado
        # sin forma de corregirlo en el momento de aceptar. Paridad con
        # POST /api/gastos (CargarGasto.jsx), que ya permitía % o $.
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Cena", "monto": "10000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", AsyncMock(return_value={
            "id": "exp-x", "recurrente": False, "creado_ahora": True,
        }))
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar", json={"es_compra_cuotas": False, 
                "mes": "jul-26", "categoria": "Comidas salidas", "compartido_con": SHARED_USER_ID,
                "compartido_tipo": "%", "compartido_valor": 30,
            })
            assert r.status_code == 200
            assert _FakePersonalDataStore.upserts[-1]["shared_value"] == 3000

            r = client.post("/api/movimientos-pendientes/1/aceptar", json={"es_compra_cuotas": False, 
                "mes": "jul-26", "categoria": "Comidas salidas", "compartido_con": SHARED_USER_ID,
                "compartido_tipo": "$", "compartido_valor": 4200,
            })
            assert r.status_code == 200
            assert _FakePersonalDataStore.upserts[-1]["shared_value"] == 4200
            assert _FakePersonalDataStore.upserts[-1]["shared_type"] == "amount"
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

    def test_aceptar_compartido_con_fecha_real_usa_el_mes_calendario_no_el_de_carga(self, monkeypatch):
        """Caso real de Martin (ago-4): un consumo BNA generado en agosto
        que resume recién en septiembre -- "Mes de carga" (sep-26) es
        correcto para GASTOS BOT/el resumen proyectado, pero la deuda
        compartida con Dani tiene que quedar en agosto (cuándo se generó),
        no en septiembre. Con fecha_real guardada al detectar el mail, el
        ledger ya no depende de que los dos períodos coincidan."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA", "id": "1", "tipo": "gasto", "detalle": "EMOVA SUBTE", "monto": "3517",
            "estado": "PENDIENTE", "fecha_real": "25/08/2026",
        }))
        # ago-14: un consumo BNA (fuente="BNA", tipo="gasto") ahora rutea a
        # MAILS_BNA, no a GASTOS BOT -- ver webapp/backend/main.py::
        # aceptar_movimiento, es_consumo_bna.
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={"id": "exp-x", "recurrente": False, "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "sep-26", "categoria": "Hogar", "compartido_con": SHARED_USER_ID})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200
        assert ledger_mock.call_args.kwargs["fecha"] == date(2026, 8, 25)

    def test_aceptar_compartido_reintento_no_duplica_deshacer_del_ledger(self, monkeypatch):
        """Bug encontrado en la auditoría de idempotencia (ago-26, sigue
        aplicando tras la migración a Postgres): compartir_movimiento_
        pendiente devuelve un dict válido tanto si escribió como si el
        source_ref ya existía -- un reintento no debe empujar una segunda
        entrada de /deshacer del LEDGER para un gasto que en realidad no
        se volvió a crear (mov_ledger["creado_ahora"] sigue gateando ese
        push, sin cambios).

        Migración 0060 (16-sep-26): el push_cambio del GASTO (gasto_bot)
        ahora SÍ se llama siempre (ver test_reintento_tras_advertencia_
        no_duplica_deshacer) -- es idempotente por clave, no por
        `insertado`. Acá solo importa que el del LEDGER no se duplique."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(_FakePersonalDataStore, "insertado_por_defecto", False)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        push_mock = AsyncMock()
        monkeypatch.setattr(wm, "push_cambio", push_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", AsyncMock(return_value={
            "id": "exp-1", "recurrente": False, "creado_ahora": False,
        }))
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado", "compartido_con": SHARED_USER_ID})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200
        # gasto_bot se llama (idempotente por clave); ledger_mov_pg NO
        # (creado_ahora=False -- no se volvió a crear del lado del ledger).
        push_mock.assert_awaited_once()
        assert push_mock.call_args.args[1]["tipo"] == "gasto_bot"
        assert push_mock.call_args.kwargs["idempotency_key"] == "aceptar_movimiento:1:gasto"

    @pytest.mark.parametrize("error_ledger", [
        RuntimeError("Postgres caído (simulado)"),
        HTTPException(
            status_code=409,
            detail="Ese periodo ya esta cerrado, no se puede modificar"),
    ], ids=["error-postgres", "periodo-cerrado"])
    def test_aceptar_compartido_falla_el_ledger_no_marca_cargado_sin_mas(
        self, monkeypatch, error_ledger,
    ):
        """Regresión (auditoría ago-26, sigue aplicando tras la migración a
        Postgres): GASTOS BOT ya se escribió cuando compartir_movimiento_
        pendiente falla -- el endpoint NO puede marcar CARGADO como si la
        deuda compartida se hubiera creado (se pierde en silencio) ni
        volver a PENDIENTE (reintentar aceptar duplicaría GASTOS BOT). Debe
        quedar CARGADO_SIN_LEDGER. A diferencia del sistema viejo, acá no
        hay mov reconstruible para encolar en LEDGER_SINCRONIZACIONES (la
        escritura es una sola transacción atómica, todo o nada) --
        registrar_fallo_ledger ya maneja ese caso sin hacer nada. Incluye el
        caso de período cerrado (15-sep-26, auditoría cruzada): el `except
        Exception` de la aceptación inicial atrapa cualquier fallo del
        ledger, HTTPException incluida -- ver la distinción con el reintento
        en test_reintentar_ledger_fallido_conserva_el_pendiente."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        sync_mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "guardar_sincronizacion_ledger", sync_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente",
                             AsyncMock(side_effect=error_ledger))
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado", "compartido_con": SHARED_USER_ID})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200
        assert r.json()["ledger_pendiente"] is True
        actualizar_mock.assert_called_once()
        args, kwargs = actualizar_mock.call_args
        assert args == ("1", "CARGADO_SIN_LEDGER")
        assert kwargs["ledger_pendiente"] == {
            "compartido_con": SHARED_USER_ID,
            "compartido_tipo": "%",
            "compartido_valor": 2500,
            "descripcion": "Kiosco",
            "categoria": "Supermercado",
            "monto": 5000,
            "fecha_ledger": "2026-07-01",
            "periodo_ledger": None,
            "recurrencia_tipo": "unico",
            "cantidad": None,
            "source_ref": "movimiento:1",
        }
        sync_mock.assert_not_awaited()  # sin .mov reconstruible, no hay nada que encolar

    def test_aceptar_compartido_falla_push_cambio_del_ledger_no_marca_cargado(self, monkeypatch):
        """Corregido (14-sep-26, decisión de Martin sobre el hallazgo de
        auditoría cruzada) -- antes (H4, 8-sep-26) el push_cambio del LADO
        DEL LEDGER (el que arma la entrada de /deshacer para el
        ledger_mov_pg) quedaba FUERA de cualquier try/except: si el ledger
        se creaba bien pero ESE push_cambio fallaba, la excepción subía sin
        capturar y el movimiento quedaba en PENDIENTE para siempre, aunque
        tanto GASTOS BOT como el ledger compartido ya se hubieran escrito
        de verdad. Ahora ese fallo se reporta como advertencia -- el
        movimiento SÍ se marca CARGADO (best-effort, sin reconciliación en
        background)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        # Primer push_cambio (gasto_bot) ok, segundo (ledger_mov_pg) falla.
        push_mock = AsyncMock(side_effect=[None, ConnectionError("Postgres caído (simulado)")])
        monkeypatch.setattr(wm, "push_cambio", push_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={"id": "exp-x", "recurrente": False, "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm._user_id_opcional)
        wm.app.dependency_overrides[wm._user_id_opcional] = lambda: "test-user-id"

        try:
            r = client.post("/api/movimientos-pendientes/1/aceptar",
                             json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado", "compartido_con": SHARED_USER_ID})
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm._user_id_opcional] = anterior
            else:
                wm.app.dependency_overrides.pop(wm._user_id_opcional, None)

        assert r.status_code == 200
        ledger_mock.assert_awaited_once()  # el ledger SÍ se creó -- solo el undo del ledger falló
        actualizar_mock.assert_called_once_with("1", "CARGADO")
        assert r.json()["advertencia"] == "El gasto y la deuda compartida se guardaron, pero la deuda no quedó en /deshacer."

    def test_reintentar_ledger_repite_solo_el_paso_compartido_y_limpia_pendiente(self, monkeypatch):
        pendiente = {
            "compartido_con": SHARED_USER_ID, "compartido_tipo": "%",
            "compartido_valor": 2500, "descripcion": "Kiosco",
            "categoria": "Supermercado", "monto": 5000,
            "fecha_ledger": "2026-07-01", "recurrencia_tipo": "unico",
            "cantidad": None, "source_ref": "movimiento:1",
        }
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "id": "1", "estado": "CARGADO_SIN_LEDGER", "ledger_pendiente": pendiente,
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        ledger_mock = AsyncMock(return_value={"id": "exp-1", "creado_ahora": True})
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente", ledger_mock)
        anterior = wm.app.dependency_overrides.get(wm.require_ledger_user_id)
        wm.app.dependency_overrides[wm.require_ledger_user_id] = lambda: "test-user-id"
        try:
            r = client.post("/api/movimientos-pendientes/1/reintentar-ledger")
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm.require_ledger_user_id] = anterior
            else:
                wm.app.dependency_overrides.pop(wm.require_ledger_user_id, None)

        assert r.status_code == 200
        assert r.json() == {"ok": True, "ledger_id": "exp-1"}
        ledger_mock.assert_awaited_once()
        assert ledger_mock.call_args.kwargs["source_ref"] == "movimiento:1"
        assert ledger_mock.call_args.kwargs["fecha"] == date(2026, 7, 1)
        actualizar_mock.assert_awaited_once_with("1", "CARGADO")

    @pytest.mark.parametrize(("error_ledger", "status_esperado"), [
        (RuntimeError("Postgres caído"), 502),
        (
            HTTPException(
                status_code=409,
                detail="Ese periodo ya esta cerrado, no se puede modificar"),
            409,
        ),
    ], ids=["error-postgres", "periodo-cerrado"])
    def test_reintentar_ledger_fallido_conserva_el_pendiente(
        self, monkeypatch, error_ledger, status_esperado,
    ):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "id": "1", "estado": "CARGADO_SIN_LEDGER", "ledger_pendiente": {
                "compartido_con": SHARED_USER_ID, "compartido_valor": 2500,
                "descripcion": "Kiosco", "categoria": "Supermercado", "monto": 5000,
                "fecha_ledger": "2026-07-01", "recurrencia_tipo": "unico",
                "source_ref": "movimiento:1",
            },
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        import webapp.backend.shared_ledger_pg as ledger_pg_module
        monkeypatch.setattr(ledger_pg_module, "compartir_movimiento_pendiente",
                            AsyncMock(side_effect=error_ledger))
        anterior = wm.app.dependency_overrides.get(wm.require_ledger_user_id)
        wm.app.dependency_overrides[wm.require_ledger_user_id] = lambda: "test-user-id"
        try:
            r = client.post("/api/movimientos-pendientes/1/reintentar-ledger")
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm.require_ledger_user_id] = anterior
            else:
                wm.app.dependency_overrides.pop(wm.require_ledger_user_id, None)

        assert r.status_code == status_esperado
        if status_esperado == 409:
            assert r.json()["detail"] == "Ese periodo ya esta cerrado, no se puede modificar"
        actualizar_mock.assert_not_awaited()

    def test_reintentar_ledger_sin_payload_devuelve_404(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "id": "1", "estado": "CARGADO_SIN_LEDGER", "ledger_pendiente": None,
        }))
        anterior = wm.app.dependency_overrides.get(wm.require_ledger_user_id)
        wm.app.dependency_overrides[wm.require_ledger_user_id] = lambda: "test-user-id"
        try:
            r = client.post("/api/movimientos-pendientes/1/reintentar-ledger")
        finally:
            if anterior is not None:
                wm.app.dependency_overrides[wm.require_ledger_user_id] = anterior
            else:
                wm.app.dependency_overrides.pop(wm.require_ledger_user_id, None)
        assert r.status_code == 404

    def test_reaceptar_con_estado_no_pendiente_no_duplica_gastos_bot(self, monkeypatch):
        """CARGADO_SIN_LEDGER tiene que bloquear un segundo aceptar igual
        que CARGADO/IGNORADO -- si no, reintentar desde la UI duplicaría
        GASTOS BOT (que ya quedó escrito en el primer intento)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000",
            "estado": "CARGADO_SIN_LEDGER",
        }))

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado", "compartido_con": SHARED_USER_ID})

        assert r.status_code == 409

    def test_aceptar_con_categoria_de_martin_no_la_guarda_como_propia(self, monkeypatch):
        # "Supermercado" ya está en CATEGORIAS_BASE -- no hace falta persistirla
        # de nuevo en CATEGORIAS_PROPIAS (evita hojas con basura redundante).
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        agregar_cat_mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "agregar_categoria_propia", agregar_cat_mock)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 200
        agregar_cat_mock.assert_not_called()

    def test_aceptar_con_categoria_nueva_la_guarda_como_propia_y_ensena_la_palabra(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_categorias_propias", AsyncMock(return_value=["Mascotas"]))
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Veterinaria", "monto": "8000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        agregar_cat_mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "agregar_categoria_propia", agregar_cat_mock)
        monkeypatch.setattr(_FakePersonalDataStore, "listar_reglas_categoria", AsyncMock(return_value=[]))
        agregar_palabra_mock = AsyncMock()
        monkeypatch.setattr(wm, "agregar_palabra_diccionario", agregar_palabra_mock)
        crear_categoria = AsyncMock()
        monkeypatch.setattr(wm, "crear_categoria_propia", crear_categoria)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Mascotas"})

        assert r.status_code == 200
        agregar_cat_mock.assert_not_called()
        agregar_palabra_mock.assert_called_once_with(
            "veterinaria", "Mascotas", "martin@example.com")
        crear_categoria.assert_awaited_once_with(
            "Mascotas", "martin@example.com")

    def test_aceptar_con_palabra_ya_aprendida_en_otra_categoria_la_corrige(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_categorias_propias", AsyncMock(return_value=["Mascotas"]))
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Veterinaria", "monto": "8000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        monkeypatch.setattr(_FakePersonalDataStore, "listar_reglas_categoria", AsyncMock(return_value=[{
            "pattern": "veterinaria", "category": "Otros",
        }]))
        actualizar_cat_mock = AsyncMock()
        monkeypatch.setattr(wm, "actualizar_categoria_diccionario", actualizar_cat_mock)
        agregar_palabra_mock = AsyncMock()
        monkeypatch.setattr(wm, "agregar_palabra_diccionario", agregar_palabra_mock)
        monkeypatch.setattr(wm, "crear_categoria_propia", AsyncMock())

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Mascotas"})

        assert r.status_code == 200
        actualizar_cat_mock.assert_called_once_with(
            "veterinaria", "Mascotas", "martin@example.com")
        agregar_palabra_mock.assert_not_called()

    def test_aceptar_suma_un_uso_a_la_regla_que_acerto(self, monkeypatch):
        # 19-nov-26: times_used estaba congelado desde el 7-oct (solo lo
        # sumaba el watcher viejo de MP). Una regla que matchea y coincide con
        # la categoría elegida cuenta un uso; si no coincide, no.
        monkeypatch.setattr(fake_sheets, "leer_categorias_propias", AsyncMock(return_value=["Mascotas"]))
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Veterinaria Lola", "monto": "8000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        monkeypatch.setattr(_FakePersonalDataStore, "listar_reglas_categoria", AsyncMock(return_value=[{
            "pattern": "veterinaria", "category": "Mascotas",
        }]))
        monkeypatch.setattr(wm, "agregar_palabra_diccionario", AsyncMock())
        monkeypatch.setattr(wm, "crear_categoria_propia", AsyncMock())
        contador = AsyncMock()
        monkeypatch.setattr(wm, "sync_contadores_diccionario", contador)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Mascotas"})
        assert r.status_code == 200
        contador.assert_awaited_once_with({"veterinaria": 1}, "martin@example.com")

        contador.reset_mock()
        monkeypatch.setattr(wm, "actualizar_categoria_diccionario", AsyncMock())
        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Hogar"})
        assert r.status_code == 200
        contador.assert_not_awaited()

    def test_aceptar_falla_aprender_diccionario_ya_quedo_cargado(self, monkeypatch):
        """H4 (refactor de aceptar_movimiento, 8-sep-26): pin del
        comportamiento ACTUAL -- desde el 19-nov-26 el aprendizaje del
        diccionario corre EN PARALELO con marcar el movimiento CARGADO
        (asyncio.gather con return_exceptions), sin try/except propio. Si
        falla (ConnectionError -> handler global, 500), el cliente recibe
        un error aunque el movimiento ya haya quedado resuelto: la falla
        se propaga recién cuando la marca de estado también terminó, así
        que nunca la corta."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        monkeypatch.setattr(
            _FakePersonalDataStore, "listar_reglas_categoria",
            AsyncMock(side_effect=ConnectionError("Postgres caído (simulado)")))

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 500
        actualizar_mock.assert_called_once_with("1", "CARGADO")
        assert "El gasto se cargó" in r.json()["detail"]

    def test_aceptar_con_contador_del_diccionario_caido_igual_carga(self, monkeypatch):
        """El contador de usos (times_used) es best-effort: si sumar el uso
        de la regla falla, el movimiento se acepta igual (200)."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Farmacity", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        contador = AsyncMock(side_effect=ConnectionError("contador caído (simulado)"))
        monkeypatch.setattr(wm, "sync_contadores_diccionario", contador)

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Farmacia"})

        assert r.status_code == 200
        contador.assert_awaited_once()

    def test_aceptar_falla_estado_y_diccionario_no_pierde_aviso(self, monkeypatch):
        """Auditoría 19-28 nov-26: si fallan a la vez la marca de estado y
        el diccionario, el error del diccionario tapaba el aviso de que el
        movimiento puede seguir pendiente."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento",
                            AsyncMock(side_effect=ConnectionError("estado caído (simulado)")))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        monkeypatch.setattr(
            _FakePersonalDataStore, "listar_reglas_categoria",
            AsyncMock(side_effect=ConnectionError("Postgres caído (simulado)")))

        r = client.post("/api/movimientos-pendientes/1/aceptar",
                         json={"es_compra_cuotas": False, "mes": "jul-26", "categoria": "Supermercado"})

        assert r.status_code == 500
        detalle = r.json()["detail"]
        assert "diccionario" in detalle
        assert "seguir apareciendo como pendiente" in detalle

    def test_rechazar_ok(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        r = client.post("/api/movimientos-pendientes/1/rechazar")
        assert r.status_code == 200
        assert r.json() == {"ok": True}

    def test_rechazar_no_encontrado_404(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value=None))
        r = client.post("/api/movimientos-pendientes/no-existe/rechazar")
        assert r.status_code == 404

    def test_rechazar_ya_cargado_409(self, monkeypatch):
        """Guard ago-14: rechazar no debe pisar un movimiento que ya está
        CARGADO -- mismo bug que motivó el guard de aceptar_movimiento
        (línea ~1329), encontrado al auditar por qué un gasto real podía
        terminar mostrado como "Rechazado" en el historial."""
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "MP", "id": "1", "tipo": "gasto", "detalle": "Kiosco", "monto": "5000", "estado": "CARGADO",
        }))
        actualizar_mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        r = client.post("/api/movimientos-pendientes/1/rechazar")
        assert r.status_code == 409
        actualizar_mock.assert_not_called()

    def test_historial_lista_lo_que_devuelva_postgres(self, monkeypatch):
        # Onboarding Fase 1, lote 2, tajada A2 (9-sep-26): ya no pasa por
        # svc.sheets -- DetectedMovementsStore directo, ver main.py.
        store = AsyncMock()
        store.historial = AsyncMock(return_value=[
            {"fuente": "MP", "id": "1", "estado": "IGNORADO", "detalle": "Kiosco", "monto": "5000"},
        ])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))
        r = client.get("/api/movimientos-historial")
        assert r.status_code == 200
        assert r.json()[0]["estado"] == "IGNORADO"
        store.historial.assert_awaited_once_with(ANY, limite=100)

    def test_reabrir_ignorado_vuelve_a_pendiente(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "id": "1", "estado": "IGNORADO", "detalle": "Kiosco", "monto": "5000",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)

        r = client.post("/api/movimientos-pendientes/1/reabrir")

        assert r.status_code == 200
        assert r.json() == {"ok": True, "pago_quitado": False}
        actualizar_mock.assert_called_once_with("1", "PENDIENTE")

    def test_reabrir_no_encontrado_404(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value=None))
        r = client.post("/api/movimientos-pendientes/no-existe/reabrir")
        assert r.status_code == 404

    def test_reabrir_cargado_409_no_deja_duplicar(self, monkeypatch):
        # A propósito: reabrir un CARGADO sin borrar la fila que ya generó
        # en GASTOS BOT/MAILS_BNA sería un camino directo a duplicar el
        # gasto si se vuelve a aceptar -- la vía correcta es /deshacer.
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "id": "1", "estado": "CARGADO", "detalle": "Kiosco", "monto": "5000",
        }))
        actualizar_mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)

        r = client.post("/api/movimientos-pendientes/1/reabrir")

        assert r.status_code == 409
        actualizar_mock.assert_not_called()

    def _vincular_setup(self, monkeypatch, *, estado="PENDIENTE", pagado=None, vinculado=True):
        """Vincular con un gasto fijo (10-dic-26): pago en Mis Pagos +
        estado VINCULADO, en vez de IGNORADO ("Rechazado")."""
        monkeypatch.setattr(wm, "_leer_movimiento_postgres", AsyncMock(return_value={
            "id": "m1", "estado": estado, "detalle": "CONS DE PROP FICCION 1000",
            "monto": "308514", "fecha_real": "10/12/2026",
        }))
        monkeypatch.setattr(wm, "_conceptos_carga_manual_activos", AsyncMock(return_value=[
            {"concept": "expensas", "label": "Expensas", "bucket": "fijo"}]))
        monkeypatch.setattr(wm, "_estados_cargas_manuales_postgres", AsyncMock(
            return_value={"expensas": {"monto": 308514}}))
        monkeypatch.setattr(wm, "_pagado_por_concepto", AsyncMock(
            return_value={} if pagado is None else pagado))
        registrar = AsyncMock(return_value={"id": "p1", "insertado": True})
        monkeypatch.setattr(wm.mis_pagos, "registrar_pago_postgres", registrar)
        store = AsyncMock()
        store.vincular = AsyncMock(return_value=vinculado)
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))
        return registrar, store

    def test_vincular_registra_el_pago_y_deja_vinculado(self, monkeypatch):
        registrar, store = self._vincular_setup(monkeypatch)

        r = client.post("/api/movimientos-pendientes/m1/vincular", json={"concepto": "expensas", "mes": "dic-26"})

        assert r.status_code == 200
        assert r.json() == {"ok": True, "pago_registrado": True, "label": "Expensas", "mes": "dic-26"}
        args = registrar.await_args
        assert args.args[2:5] == ("dic-26", "expensas", 308514.0)
        assert args.args[5] == date(2026, 12, 10)
        assert args.kwargs["idempotency_key"] == "vinculo:m1"
        store.vincular.assert_awaited_once_with(ANY, "m1", "expensas", "dic-26")

    def test_vincular_ya_pagado_no_registra_otro_pago(self, monkeypatch):
        registrar, store = self._vincular_setup(monkeypatch, pagado={"expensas": 308514.0})

        r = client.post("/api/movimientos-pendientes/m1/vincular", json={"concepto": "expensas", "mes": "dic-26"})

        assert r.status_code == 200
        assert r.json()["pago_registrado"] is False
        registrar.assert_not_awaited()
        store.vincular.assert_awaited_once()

    def test_vincular_sin_poder_leer_pagos_no_hace_nada(self, monkeypatch):
        registrar, store = self._vincular_setup(monkeypatch)
        monkeypatch.setattr(wm, "_pagado_por_concepto", AsyncMock(return_value=None))

        r = client.post("/api/movimientos-pendientes/m1/vincular", json={"concepto": "expensas", "mes": "dic-26"})

        assert r.status_code == 503
        registrar.assert_not_awaited()
        store.vincular.assert_not_awaited()

    def test_vincular_no_pendiente_409(self, monkeypatch):
        registrar, store = self._vincular_setup(monkeypatch, estado="CARGADO")

        r = client.post("/api/movimientos-pendientes/m1/vincular", json={"concepto": "expensas", "mes": "dic-26"})

        assert r.status_code == 409
        registrar.assert_not_awaited()

    def _vincular_pierde_carrera(self, monkeypatch, estado_final):
        registrar, _store = self._vincular_setup(monkeypatch, vinculado=False)
        monkeypatch.setattr(wm, "_leer_movimiento_postgres", AsyncMock(side_effect=[
            {"id": "m1", "estado": "PENDIENTE", "detalle": "Expensas", "monto": "308514",
             "fecha_real": "10/12/2026"},
            {"id": "m1", "estado": estado_final},
        ]))
        pagos = AsyncMock()
        pagos.marcar_papelera_por_source_ref = AsyncMock(return_value=True)
        import services.family_payments_db as fpdb
        monkeypatch.setattr(fpdb, "FamilyPaymentsStore", MagicMock(return_value=pagos))
        r = client.post("/api/movimientos-pendientes/m1/vincular", json={"concepto": "expensas", "mes": "dic-26"})
        assert r.status_code == 409
        registrar.assert_awaited_once()
        return pagos

    def test_vincular_que_pierde_la_carrera_no_deja_el_pago_suelto(self, monkeypatch):
        """11-dic-26: aceptado/rechazado desde otro dispositivo entre la
        lectura y el cambio de estado -- el pago recién registrado va a la
        papelera."""
        pagos = self._vincular_pierde_carrera(monkeypatch, "CARGADO")
        pagos.marcar_papelera_por_source_ref.assert_awaited_once_with(ANY, "propio:vinculo:m1")

    def test_vincular_que_falla_al_cambiar_el_estado_no_deja_el_pago_suelto(self, monkeypatch):
        """Auditoría 12-dic-26 (Codex): una excepción de vincular() (no un
        False) también manda a la papelera el pago recién registrado."""
        registrar, store = self._vincular_setup(monkeypatch)
        store.vincular = AsyncMock(side_effect=ConnectionError("conexión perdida"))
        pagos = AsyncMock()
        import services.family_payments_db as fpdb
        monkeypatch.setattr(fpdb, "FamilyPaymentsStore", MagicMock(return_value=pagos))

        r = TestClient(wm.app, raise_server_exceptions=False).post(
            "/api/movimientos-pendientes/m1/vincular", json={"concepto": "expensas", "mes": "dic-26"})

        assert r.status_code == 500
        registrar.assert_awaited_once()
        pagos.marcar_papelera_por_source_ref.assert_awaited_once_with(ANY, "propio:vinculo:m1")

    def test_vincular_que_pierde_contra_otro_vincular_conserva_el_pago(self, monkeypatch):
        pagos = self._vincular_pierde_carrera(monkeypatch, "VINCULADO")
        pagos.marcar_papelera_por_source_ref.assert_not_awaited()

    def test_reabrir_vinculado_deshace_su_pago(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "id": "m1", "estado": "VINCULADO", "detalle": "Expensas", "monto": "308514",
        }))
        actualizar_mock = AsyncMock(return_value=True)
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", actualizar_mock)
        pagos = AsyncMock()
        pagos.marcar_papelera_por_source_ref = AsyncMock(return_value=True)
        import services.family_payments_db as fpdb
        monkeypatch.setattr(fpdb, "FamilyPaymentsStore", MagicMock(return_value=pagos))

        r = client.post("/api/movimientos-pendientes/m1/reabrir")

        assert r.status_code == 200
        assert r.json() == {"ok": True, "pago_quitado": True}
        pagos.marcar_papelera_por_source_ref.assert_awaited_once_with(ANY, "propio:vinculo:m1")
        actualizar_mock.assert_called_once_with("m1", "PENDIENTE")

    def test_historial_agrega_el_nombre_del_concepto_vinculado(self, monkeypatch):
        store = AsyncMock()
        store.historial = AsyncMock(return_value=[
            {"id": "m1", "estado": "VINCULADO", "detalle": "Expensas", "monto": "1",
             "vinculo": {"concepto": "expensas", "mes": "dic-26"}},
        ])
        monkeypatch.setattr(wm, "DetectedMovementsStore", MagicMock(return_value=store))
        monkeypatch.setattr(wm, "_conceptos_carga_manual_activos", AsyncMock(return_value=[
            {"concept": "expensas", "label": "Expensas edificio", "bucket": "fijo"}]))

        r = client.get("/api/movimientos-historial")

        assert r.json()[0]["vinculo"] == {"concepto": "expensas", "mes": "dic-26", "label": "Expensas edificio"}


class TestCargasManualesPorInstancia:
    def test_estado_sueldo_404_si_la_cuenta_no_tiene_sueldo_configurado(self, monkeypatch):
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))

        with pytest.raises(HTTPException) as exc:
            asyncio.run(wcg._estado_sueldo("ago-26"))
        assert exc.value.status_code == 404


class TestCargaManualGenerica:
    def _configurar(self, monkeypatch, *, valor="", confirmado=False):
        store = AsyncMock()
        filas = {} if valor == "" and not confirmado else {
            "expensas": {"concept": "expensas", "period": "ago-26",
                         "amount": valor, "confirmed": confirmado},
        }
        store.leer_estados = AsyncMock(return_value=filas)
        monkeypatch.setattr(wcg, "ManualChargesStore", MagicMock(return_value=store))
        # Catálogo self-service (fincheck.manual_charge_concepts) --
        # reemplaza svc.sheets.filas_cargas_manuales como fuente de qué
        # concepto existe, ver _conceptos_carga_manual_activos.
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[
            {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
            {"concept": "expensas", "label": "Expensas", "bucket": "fijo"},
        ])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))
        return store

    def test_estado_expone_catalogo_configurado_y_valor_del_concepto(self, monkeypatch):
        store = self._configurar(monkeypatch, valor=125000)
        leer_celda = AsyncMock()
        monkeypatch.setattr(fake_sheets, "leer_celda", leer_celda)

        r = client.get("/api/cargas/manual", params={"concepto": "expensas", "mes": "ago-26"})

        assert r.status_code == 200
        assert r.json() == {
            "concepto": "expensas", "conceptos": ["sueldo", "expensas"], "mes": "ago-26",
            "monto": 125000, "confirmado": False, "pendiente": False,
        }
        store.leer_estados.assert_awaited_once_with(
            user_id="41bfbfa0-6f02-5c97-82b9-39c7f5a1de14",
            concepts=["expensas"], period="ago-26")
        leer_celda.assert_not_awaited()

    def test_sueldo_legado_usa_el_mismo_reader_postgres(self, monkeypatch):
        store = AsyncMock()
        store.leer_estados = AsyncMock(return_value={
            "sueldo": {"amount": 0, "confirmed": True},
        })
        monkeypatch.setattr(wcg, "ManualChargesStore", MagicMock(return_value=store))
        conceptos_store = AsyncMock()
        conceptos_store.listar_activos = AsyncMock(return_value=[
            {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
        ])
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=conceptos_store))

        r = client.get("/api/cargas/sueldo", params={"mes": "ago-26"})

        assert r.status_code == 200
        assert r.json() == {
            "concepto": "sueldo", "conceptos": ["sueldo"], "mes": "ago-26",
            "monto": 0, "confirmado": True, "pendiente": False,
        }

    def test_aceptar_transferencia_usa_descripcion_corregida(self, monkeypatch):
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA", "id": "t1", "tipo": "transferencia_recibida",
            "detalle": "Transferencia de Ana", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())
        monkeypatch.setattr(wm, "crear_categoria_propia", AsyncMock())

        r = client.post("/api/movimientos-pendientes/t1/aceptar", json={"es_compra_cuotas": False, 
            "mes": "ago-26", "categoria": "Ingresos", "descripcion": "Alquiler agosto",
        })

        assert r.status_code == 200
        assert r.json()["descripcion"] == "Alquiler agosto"
        assert _FakePersonalDataStore.upserts[-1]["description"] == "Alquiler agosto"
        assert _FakePersonalDataStore.upserts[-1]["monto_con_signo"] == -5000

    def test_aceptar_transferencia_tipo_sin_prefijo_tambien_usa_descripcion_corregida(self, monkeypatch):
        # Bug real (ago-17): mp_watcher/gmail_watcher_webapp guardan tipo
        # "recibida"/"enviada" a secas (sin "transferencia_") -- "transferencia"
        # in tipo nunca matcheaba, la descripción corregida se ignoraba en
        # silencio para estos dos watchers.
        monkeypatch.setattr(fake_sheets, "leer_movimiento", AsyncMock(return_value={
            "fuente": "BNA", "id": "t2", "tipo": "recibida",
            "detalle": "MERCADOLIBRE S.R.L.", "monto": "5000", "estado": "PENDIENTE",
        }))
        monkeypatch.setattr(fake_sheets, "actualizar_estado_movimiento", AsyncMock(return_value=True))
        monkeypatch.setattr(wm, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wm, "push_cambio", AsyncMock())

        r = client.post("/api/movimientos-pendientes/t2/aceptar", json={"es_compra_cuotas": False, 
            "mes": "ago-26", "categoria": "Hogar", "descripcion": "Reembolso compra devuelta",
        })

        assert r.status_code == 200
        assert r.json()["descripcion"] == "Reembolso compra devuelta"
        assert _FakePersonalDataStore.upserts[-1]["description"] == "Reembolso compra devuelta"

    def test_listar_mails_unifica_bna_y_santander(self, monkeypatch):
        """GET /api/mails (Fase 2, ago-18) -- une MAILS_BNA y MAILS_SANTANDER
        (esta última puede no existir, ver WorksheetNotFound), etiquetando
        cada fila con su banco real."""
        filas_bna = [
            ["Fecha", "Tipo", "Comercio", "Monto", "Ult4", "Cuotas", "Mes", "Categoria"],
            ["01/08/2026 10:00:00", "VISA", "Farmacia", "2500", "1234", "1", "2026-08-01", "Farmacia"],
        ]

        def leer(hoja, *_args, **_kwargs):
            if hoja == "MAILS_BNA":
                return filas_bna
            raise wm.WorksheetNotFound(hoja)
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", leer)

        r = client.get("/api/mails?mes=ago-26")

        assert r.status_code == 200
        filas = r.json()
        assert len(filas) == 1
        assert filas[0]["descripcion"] == "Farmacia"
        assert filas[0]["banco"] == "BNA"
        assert filas[0]["hoja"] == "MAILS_BNA"

    def test_modificar_campo_mail(self, monkeypatch):
        modificar = AsyncMock()
        monkeypatch.setattr(fake_sheets, "modificar_campo_gasto", modificar)
        r = client.patch(f"/api/mails/BNA/{TX_ID}", json={"campo": "descripcion", "valor": "Medicamentos"})
        assert r.status_code == 200
        modificar.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1] == (TX_ID, {"description": "Medicamentos"})

    def test_modificar_campo_mail_banco_no_reconocido_404(self):
        r = client.patch("/api/mails/VISA/2", json={"campo": "descripcion", "valor": "x"})
        assert r.status_code == 404

    def test_modificar_compartido_mail(self, monkeypatch):
        """PATCH /api/mails/{banco}/{fila}/compartido -- antes solo se podía
        corregir desde el bot (/modificar), la webapp no lo exponía."""
        monkeypatch.setattr(fake_sheets, "leer_monto_gasto", AsyncMock(return_value=2500))
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "actualizar_compartido_mail_bna", mock)

        _FakePersonalDataStore.amount = 2500
        r = client.patch(f"/api/mails/BNA/{TX_ID}/compartido", json={
            "compartido": True, "compartido_con": SHARED_USER_ID})

        assert r.status_code == 200
        assert r.json() == {"ok": True, "fila": TX_ID, "compartido_tipo": "%", "compartido_valor": 1250, "compartido_con": SHARED_USER_ID}
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.updates[-1][1]["shared_value"] == 1250

    def test_eliminar_mail_manda_a_papelera(self, monkeypatch):
        """DELETE /api/mails/{banco}/{fila} -- nuevo, no existía (solo se
        podía borrar desde /deshacer en el bot)."""
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "marcar_papelera", mock)

        r = client.delete(f"/api/mails/BNA/{TX_ID}")

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, False)

    def test_restaurar_mail(self, monkeypatch):
        mock = AsyncMock()
        monkeypatch.setattr(fake_sheets, "restaurar_de_papelera", mock)

        r = client.post(f"/api/mails/SANTANDER/{TX_ID}/restaurar")

        assert r.status_code == 200
        mock.assert_not_awaited()
        assert _FakePersonalDataStore.papelera[-1] == (TX_ID, True)

    def test_listar_papelera_junta_las_tres_hojas(self, monkeypatch):
        """GET /api/papelera -- une lo eliminado de GASTOS BOT/TC/MAILS_BNA,
        sin filtro de mes."""
        def leer(hoja, rango, **kwargs):
            if hoja == wm.HOJA_GASTOS_APP:
                return [
                    ["header"] * 13,
                    ["ago-26", "Efectivo", "", "Netflix", "5000", "Entretenimiento", "", "No", "0", "", "papelera", "18/08/2026 10:00:00", "18/08/2026 10:00:00"],
                    ["ago-26", "Efectivo", "", "Spotify", "3000", "Servicios digitales", "", "No", "0", "", "activo", "", ""],
                ]
            if hoja == wm.HOJA_GASTOS_TC:
                return [["header"] * 11]
            if hoja == "MAILS_BNA":
                raise wm.WorksheetNotFound(hoja)
            return []
        monkeypatch.setattr(fake_sheets, "leer_valores_cacheados", leer)

        r = client.get("/api/papelera")

        assert r.status_code == 200
        filas = r.json()
        assert len(filas) == 1
        assert filas[0]["descripcion"] == "Netflix"
        assert re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}", filas[0]["eliminado_en"])
        assert filas[0]["reemplazado_por_resumen"] is False

    def test_listar_papelera_mail_trae_banco_hora_ar_y_reemplazo(self, monkeypatch):
        """24-nov-26: el mail en papelera venía sin banco (Restaurar llamaba
        a /api/mails/null/... -> 404), con la fecha en ISO UTC y sin decir
        que el PDF lo había reemplazado."""
        from datetime import timezone

        async def listar(self, _user_id, *, sources, occurred_on=None, eliminadas=False):
            assert eliminadas is True
            return [{
                "id": TX_ID, "source": "mails_bna", "source_ref": "detected:x",
                "occurred_on": date(2026, 11, 1), "description": "NETFLIX.COM",
                "amount": 19999, "direction": "expense", "category": "Servicios digitales",
                "deleted_at": datetime(2026, 11, 22, 21, 2, 32, tzinfo=timezone.utc),
                "reemplazado_por_resumen": True,
            }]
        monkeypatch.setattr(_FakePersonalDataStore, "listar_transacciones", listar)

        r = client.get("/api/papelera")

        assert r.status_code == 200
        fila = r.json()[0]
        assert fila["hoja"] == "MAILS_BNA"
        assert fila["banco"] == "BNA"
        assert fila["eliminado_en"] == "22/11/2026 18:02"
        assert fila["reemplazado_por_resumen"] is True
        assert client.post(f"/api/mails/{fila['banco']}/{fila['fila']}/restaurar").status_code == 200

    def test_resumen_anual_reusa_ajustes_del_bot(self, monkeypatch):
        monkeypatch.setattr(fake_dashboard, "_leer_resumen_web", MagicMock(return_value={
            "meses": ["ene-26", "feb-26"],
            "kpis": {
                "ene-26": {"ingresos": 1000, "saldo": 200, "dolar_blue": 1000, "inflacion_mensual": 0},
                "feb-26": {"ingresos": 1200, "saldo": 300, "dolar_blue": 1200, "inflacion_mensual": 0},
            },
        }))
        monkeypatch.setattr(fake_sheets, "leer_indicador_bcra", AsyncMock(side_effect=[
            {"ene-26": 0, "feb-26": 0}, {"ene-26": 1000, "feb-26": 1200},
        ]))
        r = client.get("/api/resumen-anual")
        assert r.status_code == 200
        assert r.json()["mes_base"] == "feb-26"
        assert r.json()["anios"][0]["ingresos"]["nominal"] == 2200
        assert r.json()["anios"][0]["ingresos"]["usd"] == 2
    def test_suma_sobre_valor_existente_con_un_solo_motor(self, monkeypatch):
        self._configurar(monkeypatch, valor="10000")
        monkeypatch.setattr(wcg, "_bot_data_fresco", AsyncMock(return_value={}))
        push = AsyncMock()
        monkeypatch.setattr(wcg, "push_cambio", push)
        guardar = AsyncMock(return_value=10000.0)
        monkeypatch.setattr(wcg, "guardar_carga_manual", guardar)

        r = client.post("/api/cargas/manual", json={
            "concepto": "expensas", "mes": "ago-26", "monto": "5.000", "accion": "sumar",
        })

        assert r.status_code == 200
        assert r.json() == {"ok": True, "concepto": "expensas", "mes": "ago-26", "monto": 15000}
        # La suma la hace Postgres en la misma sentencia (carrera de "Sumar").
        guardar.assert_awaited_once_with(
            "expensas", "ago-26", 5000,
            "martin@example.com", confirmed=True, sumar=True)
        assert push.await_args.args[1]["valor_anterior"] == 10000.0
        assert push.await_args.args[1]["actor_email"] == "martin@example.com"

    def test_falla_del_undo_no_da_500_si_el_monto_ya_se_guardo(self, monkeypatch):
        # Auditoría 21-nov-26: antes daba 500 y un reintento con "sumar" duplicaba.
        self._configurar(monkeypatch, valor="10000")
        monkeypatch.setattr(wcg, "_bot_data_fresco", AsyncMock(return_value={}))
        monkeypatch.setattr(wcg, "push_cambio", AsyncMock(side_effect=ConnectionError("caído")))
        guardar = AsyncMock(return_value=10000.0)
        monkeypatch.setattr(wcg, "guardar_carga_manual", guardar)

        r = client.post("/api/cargas/manual", json={
            "concepto": "expensas", "mes": "ago-26", "monto": "5.000", "accion": "sumar",
        })

        assert r.status_code == 200
        assert r.json()["monto"] == 15000
        assert "No lo vuelvas a cargar" in r.json()["advertencia"]
        guardar.assert_awaited_once()

    def test_falla_postgres_se_propaga(self, monkeypatch):
        self._configurar(monkeypatch)
        guardar = AsyncMock(side_effect=RuntimeError("postgres caído"))
        monkeypatch.setattr(wcg, "guardar_carga_manual", guardar)

        with pytest.raises(RuntimeError, match="postgres caído"):
            asyncio.run(wcg._guardar_carga_manual("expensas", "ago-26", "5000", None, None))

    def test_reintegro_dani_no_configurado_devuelve_404_sin_escribir(self, monkeypatch):
        self._configurar(monkeypatch)
        guardar = AsyncMock()
        monkeypatch.setattr(wcg, "guardar_carga_manual", guardar)
        push = AsyncMock()
        monkeypatch.setattr(wcg, "push_cambio", push)

        r = client.post("/api/cargas/manual", json={
            "concepto": "reintegro dani", "mes": "ago-26", "monto": "5000",
        })

        assert r.status_code == 404
        assert r.json()["detail"] == "Concepto de carga manual no configurado para esta cuenta."
        guardar.assert_not_awaited()
        push.assert_not_awaited()

    def test_exige_decision_si_ya_hay_valor(self, monkeypatch):
        self._configurar(monkeypatch, valor="10000")

        r = client.post("/api/cargas/manual", json={
            "concepto": "expensas", "mes": "ago-26", "monto": "5000",
        })

        assert r.status_code == 409
        assert r.json()["detail"] == {
            "error": "carga_manual_existente", "concepto": "expensas", "monto": 10000,
        }

    @pytest.mark.parametrize("payload", [
        {"concepto": "inventado", "mes": "ago-26", "monto": "1"},
        {"concepto": "expensas", "mes": "xyz-26", "monto": "1"},
        {"concepto": "expensas", "mes": "ago-26", "monto": "-1"},
    ])
    def test_rechaza_concepto_mes_o_monto_invalidos(self, monkeypatch, payload):
        self._configurar(monkeypatch)
        r = client.post("/api/cargas/manual", json=payload)
        assert r.status_code in (404, 422)

    @pytest.mark.parametrize("endpoint,payload", [
        ("/api/cargas/manual", {
            "concepto": "expensas", "mes": "sept-26", "monto": "1",
        }),
        ("/api/cargas/sueldo", {"mes": "sept-26", "monto": "1"}),
    ])
    def test_rechaza_mes_no_canonico_en_el_limite_http(self, endpoint, payload):
        r = client.post(endpoint, json=payload)
        assert r.status_code == 422


class TestConceptosCargaManual:
    """/api/cargas/conceptos -- catálogo self-service de conceptos de
    "Cargar manual" (ver plan "Conceptos de Cargar manual editables por
    usuario", 3-sep-26, y services/manual_charge_concepts_db.py)."""

    def _store(self, monkeypatch, **overrides):
        store = AsyncMock()
        store.listar_activos = AsyncMock(return_value=[
            {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
        ])
        for nombre, valor in overrides.items():
            setattr(store, nombre, valor)
        monkeypatch.setattr(wcg, "ManualChargeConceptsStore", MagicMock(return_value=store))
        return store

    def test_listar_devuelve_los_activos(self, monkeypatch):
        self._store(monkeypatch)

        r = client.get("/api/cargas/conceptos")

        assert r.status_code == 200
        assert r.json() == [{"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"}]

    def test_los_endpoints_de_lectura_funcionan_para_un_usuario_fuera_de_usuarios_webapp(self, monkeypatch):
        """Onboarding Fase 1, lote 2, tajada C1 (9-sep-26): estos endpoints
        (más /api/cargas/manual y /api/cargas/sueldo GET) declaraban
        Depends(servicios) de forma accidental -- ninguno usaba `svc`, ya
        eran 100% Postgres. Mismo criterio que B1 (GET /api/mis-pagos)."""
        import services.shared_ledger_db as shared_ledger_db
        from config import USUARIOS_WEBAPP

        email_nuevo = "nueva-sin-sheet@ejemplo.com"
        user_id_nuevo = "11111111-1111-1111-1111-111111111111"
        shared_ledger_db._identity_cache.clear()
        monkeypatch.setattr(
            shared_ledger_db, "_query_identidad_por_email",
            lambda email: (user_id_nuevo, "Nueva") if email == email_nuevo else None)
        store = self._store(monkeypatch)
        estados_store = AsyncMock()
        estados_store.leer_estados = AsyncMock(return_value={})
        monkeypatch.setattr(wcg, "ManualChargesStore", MagicMock(return_value=estados_store))

        override_anterior = wm.app.dependency_overrides.get(require_auth)
        wm.app.dependency_overrides[require_auth] = lambda: email_nuevo
        try:
            conceptos = client.get("/api/cargas/conceptos")
            manual = client.get("/api/cargas/manual", params={"concepto": "sueldo", "mes": "sep-26"})
            sueldo = client.get("/api/cargas/sueldo", params={"mes": "sep-26"})
        finally:
            wm.app.dependency_overrides[require_auth] = override_anterior

        assert (conceptos.status_code, manual.status_code, sueldo.status_code) == (200, 200, 200)
        assert email_nuevo not in USUARIOS_WEBAPP

    def test_crear_concepto_nuevo(self, monkeypatch):
        store = self._store(monkeypatch, crear=AsyncMock())

        r = client.post("/api/cargas/conceptos", json={
            "concepto": "Reintegro Mati", "label": "Reintegro Mati", "bucket": "ingreso",
        })

        assert r.status_code == 200
        assert r.json() == {"ok": True, "concepto": "reintegro mati"}
        store.crear.assert_awaited_once_with(
            "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14", "Reintegro Mati", "Reintegro Mati", "ingreso",
            due_day=None, ajustar_habil=False)

    def test_crear_concepto_con_due_day_y_ajustar_habil(self, monkeypatch):
        store = self._store(monkeypatch, crear=AsyncMock())

        r = client.post("/api/cargas/conceptos", json={
            "concepto": "Garage", "label": "Garage", "bucket": "fijo",
            "due_day": 15, "ajustar_habil": True,
        })

        assert r.status_code == 200
        store.crear.assert_awaited_once_with(
            "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14", "Garage", "Garage", "fijo",
            due_day=15, ajustar_habil=True)

    def test_crear_due_day_fuera_de_rango_422(self, monkeypatch):
        self._store(monkeypatch, crear=AsyncMock())

        r = client.post("/api/cargas/conceptos", json={
            "concepto": "Garage", "label": "Garage", "bucket": "fijo", "due_day": 32,
        })

        assert r.status_code == 422

    def test_crear_concepto_duplicado_409(self, monkeypatch):
        from services.manual_charge_concepts_db import ConceptoDuplicadoError

        self._store(monkeypatch, crear=AsyncMock(
            side_effect=ConceptoDuplicadoError("Ya existe un concepto activo 'sueldo'.")))

        r = client.post("/api/cargas/conceptos", json={
            "concepto": "sueldo", "label": "Sueldo", "bucket": "ingreso",
        })

        assert r.status_code == 409

    def test_crear_bucket_invalido_422(self, monkeypatch):
        self._store(monkeypatch, crear=AsyncMock())

        r = client.post("/api/cargas/conceptos", json={
            "concepto": "algo", "label": "Algo", "bucket": "familia",
        })

        assert r.status_code == 422

    def test_editar_label_ok(self, monkeypatch):
        store = self._store(monkeypatch, renombrar=AsyncMock(return_value=True))

        r = client.patch("/api/cargas/conceptos/sueldo", json={"label": "Sueldo neto"})

        assert r.status_code == 200
        store.renombrar.assert_awaited_once_with(
            "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14", "sueldo", label="Sueldo neto", bucket=None)

    def test_editar_concepto_inexistente_404(self, monkeypatch):
        self._store(monkeypatch, renombrar=AsyncMock(return_value=False))

        r = client.patch("/api/cargas/conceptos/no-existe", json={"label": "Algo"})

        assert r.status_code == 404

    def test_editar_due_day_explicito_se_pasa_al_store(self, monkeypatch):
        store = self._store(monkeypatch, renombrar=AsyncMock(return_value=True))

        r = client.patch("/api/cargas/conceptos/garage", json={"due_day": 15, "ajustar_habil": True})

        assert r.status_code == 200
        store.renombrar.assert_awaited_once_with(
            "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14", "garage", label=None, bucket=None,
            due_day=15, ajustar_habil=True)

    def test_editar_due_day_null_explicito_limpia_el_vencimiento(self, monkeypatch):
        # A diferencia de omitir el campo (test_editar_label_ok, que no le
        # agrega due_day/ajustar_habil al llamado): due_day: null en el body
        # SÍ debe llegar al store para sacarle el vencimiento al concepto.
        store = self._store(monkeypatch, renombrar=AsyncMock(return_value=True))

        r = client.patch("/api/cargas/conceptos/garage", json={"due_day": None})

        assert r.status_code == 200
        store.renombrar.assert_awaited_once_with(
            "41bfbfa0-6f02-5c97-82b9-39c7f5a1de14", "garage", label=None, bucket=None, due_day=None)

    def test_editar_due_day_fuera_de_rango_422(self, monkeypatch):
        self._store(monkeypatch, renombrar=AsyncMock(return_value=True))

        r = client.patch("/api/cargas/conceptos/garage", json={"due_day": 0})

        assert r.status_code == 422

    def test_archivar_ok(self, monkeypatch):
        store = self._store(monkeypatch, archivar=AsyncMock(return_value=True))

        r = client.delete("/api/cargas/conceptos/depto")

        assert r.status_code == 200
        store.archivar.assert_awaited_once_with("41bfbfa0-6f02-5c97-82b9-39c7f5a1de14", "depto")

    def test_archivar_ya_archivado_404(self, monkeypatch):
        self._store(monkeypatch, archivar=AsyncMock(return_value=False))

        r = client.delete("/api/cargas/conceptos/depto")

        assert r.status_code == 404
