"""Acceso PostgreSQL a fincheck.manual_charge_concepts -- catálogo de
conceptos de "Cargar manual" self-service por usuario (ver plan "Conceptos
de Cargar manual editables por usuario", 3-sep-26, y db/migrations/
0042_manual_charge_concepts.sql). Mismo patrón que services/
manual_charges_db.py: pool async, dict_row, set_request_context antes de
cada operación.

Reemplaza `svc.sheets.filas_cargas_manuales` (config de fila fija por
usuario en USUARIOS_WEBAPP) como fuente de verdad de qué concepto existe y
a qué línea del RESUMEN suma (bucket 'fijo'/'ingreso') -- ver
services/resumen_db.py.

due_day/ajustar_habil (14-sep-26, migración 0057, pedido de Martin) hacen
self-service el día de vencimiento de un concepto fijo -- reemplazan el
diccionario hardcodeado CONCEPTOS_DIA_10 que tenía services/mis_pagos.py
para "UVA"/"Expensas". Ver services/resumen_db.py::vencimientos_del_mes
y services/mis_pagos.py::_vencimiento_desde_lote.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Optional

from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool

BUCKETS_VALIDOS = ("fijo", "ingreso")

# Mismos slugs que services/resumen_db.py::conceptos_carga usa como
# pseudo-concepto de tarjeta (carga manual que sustituye el bruto de una
# tarjeta sin resumen ese mes) -- auditoría 17-oct-26: un concepto
# self-service con uno de estos nombres entraba dos veces al cálculo de
# RESUMEN (una vez como pago de tarjeta, otra como gasto fijo/ingreso).
CONCEPTOS_RESERVADOS = frozenset({
    "visa", "amex", "american express", "master", "mastercard", "mc",
    "mp", "tarjeta mp",
})


def normalizar_concepto(concept: str) -> str:
    normalizado = str(concept or "").strip().lower()
    if not normalizado:
        raise ValueError("concept es obligatorio")
    return normalizado


class ConceptoDuplicadoError(ValueError):
    """Ya existe un concepto activo con el mismo `concept` (slug, case-
    insensitive) -- NO el `label`: dos conceptos SÍ pueden compartir label
    (15-sep-26, fix de identidad de concepto) porque todo el matching de
    montos/pagos usa `concept`, nunca el nombre visible."""


# Sentinel para distinguir "no tocar este campo" de "ponerlo en NULL" en
# renombrar() -- a diferencia de label/bucket (nunca legítimamente NULL,
# None ya significa "sin cambio" ahí), due_day SÍ puede querer limpiarse
# (sacarle el vencimiento a un concepto), así que None es un valor válido.
_SIN_CAMBIO = object()


def _validar_due_day(due_day: Any) -> None:
    if due_day is not None and due_day is not _SIN_CAMBIO and not (1 <= due_day <= 31):
        raise ValueError("due_day debe estar entre 1 y 31")


def _periodo_actual() -> date:
    """Primer día del mes actual -- mismo corte que usa el versionado de
    conceptos (migración 0054) para decidir desde cuándo empieza a regir
    un cambio de label/bucket o un archivado."""
    return date.today().replace(day=1)


class ManualChargeConceptsStore:
    def __init__(self, database_url: str):
        self._pool = AsyncConnectionPool(
            conninfo=database_url, min_size=0, max_size=5, open=False,
            kwargs={"row_factory": dict_row},
        )

    async def _ensure_open(self) -> None:
        if self._pool.closed:
            await self._pool.open()

    async def close(self) -> None:
        if not self._pool.closed:
            await self._pool.close()

    async def listar_activos(self, user_id: str) -> list[dict[str, Any]]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT concept, label, bucket, due_day, ajustar_habil
                       FROM fincheck.manual_charge_concepts
                       WHERE user_id = %s AND archived_at IS NULL
                       ORDER BY lower(label)""",
                    (user_id,),
                )
                return await cur.fetchall()

    async def crear(
        self, user_id: str, concept: str, label: str, bucket: str,
        due_day: Optional[int] = None, ajustar_habil: bool = False,
    ) -> None:
        concept = normalizar_concepto(concept)
        label = str(label or "").strip() or concept
        if bucket not in BUCKETS_VALIDOS:
            raise ValueError(f"bucket debe ser uno de {BUCKETS_VALIDOS}")
        if concept in CONCEPTOS_RESERVADOS:
            raise ValueError(f"'{concept}' es un nombre reservado, no se puede usar como concepto propio.")
        _validar_due_day(due_day)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT 1 FROM fincheck.manual_charge_concepts
                       WHERE user_id = %s AND lower(btrim(concept)) = %s AND archived_at IS NULL""",
                    (user_id, concept),
                )
                if await cur.fetchone():
                    raise ConceptoDuplicadoError(f"Ya existe un concepto activo '{concept}'.")
                await cur.execute(
                    """INSERT INTO fincheck.manual_charge_concepts
                       (user_id, concept, label, bucket, due_day, ajustar_habil)
                       VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
                    (user_id, concept, label, bucket, due_day, ajustar_habil),
                )
                concept_id = (await cur.fetchone())["id"]
                # Versión inicial (13-sep-26, migración 0054) -- abierta
                # desde el período actual, mismo criterio que usa
                # _versionar_cambio para una versión nueva por rename.
                await cur.execute(
                    """INSERT INTO fincheck.manual_charge_concept_versions
                       (concept_id, label, bucket, due_day, ajustar_habil, valid_from, valid_until)
                       VALUES (%s, %s, %s, %s, %s, %s, NULL)""",
                    (concept_id, label, bucket, due_day, ajustar_habil, _periodo_actual()),
                )

    async def renombrar(
        self, user_id: str, concept: str, *, label: Optional[str] = None, bucket: Optional[str] = None,
        due_day: Any = _SIN_CAMBIO, ajustar_habil: Any = _SIN_CAMBIO,
    ) -> bool:
        """Actualiza label/bucket/due_day/ajustar_habil de un concepto activo.
        Devuelve False si no existe. due_day/ajustar_habil usan el sentinel
        _SIN_CAMBIO como default (a diferencia de label/bucket) porque due_day
        SÍ puede setearse legítimamente a None (sacarle el vencimiento)."""
        concept = normalizar_concepto(concept)
        if bucket is not None and bucket not in BUCKETS_VALIDOS:
            raise ValueError(f"bucket debe ser uno de {BUCKETS_VALIDOS}")
        _validar_due_day(due_day)
        if label is None and bucket is None and due_day is _SIN_CAMBIO and ajustar_habil is _SIN_CAMBIO:
            return True
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                sets = ["label = COALESCE(%s, label)", "bucket = COALESCE(%s, bucket)"]
                params: list[Any] = [label.strip() if label else None, bucket]
                if due_day is not _SIN_CAMBIO:
                    sets.append("due_day = %s")
                    params.append(due_day)
                if ajustar_habil is not _SIN_CAMBIO:
                    sets.append("ajustar_habil = %s")
                    params.append(ajustar_habil)
                sets.append("updated_at = now()")
                params += [user_id, concept]
                await cur.execute(
                    f"""UPDATE fincheck.manual_charge_concepts
                       SET {", ".join(sets)}
                       WHERE user_id = %s AND lower(btrim(concept)) = %s AND archived_at IS NULL
                       RETURNING id, label, bucket, due_day, ajustar_habil""",
                    tuple(params),
                )
                fila = await cur.fetchone()
                if not fila:
                    return False
                await self._versionar_cambio(
                    cur, fila["id"], fila["label"], fila["bucket"], fila["due_day"], fila["ajustar_habil"])
                return True

    async def archivar(self, user_id: str, concept: str) -> bool:
        """Devuelve False si el concepto no existía o ya estaba archivado."""
        concept = normalizar_concepto(concept)
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.manual_charge_concepts
                       SET archived_at = now(), updated_at = now()
                       WHERE user_id = %s AND lower(btrim(concept)) = %s AND archived_at IS NULL
                       RETURNING id""",
                    (user_id, concept),
                )
                fila = await cur.fetchone()
                if not fila:
                    return False
                await self._cerrar_version_vigente(cur, fila["id"])
                return True

    @staticmethod
    async def _versionar_cambio(
        cur, concept_id: str, label: str, bucket: str, due_day, ajustar_habil,
    ) -> None:
        """Historiza un cambio de label/bucket/due_day/ajustar_habil (13-sep-26,
        migración 0054, hallazgo de auditoría: un rename reescribía la fila
        entera, así que un resumen de un mes anterior mostraba el label/bucket
        ACTUAL, no el vigente en ese momento). Un rename DENTRO del mismo
        período que ya tenía abierta la versión vigente la actualiza en el
        lugar (evita intervalos de un día); solo abre una versión nueva si la
        vigente nació en un período anterior -- los meses previos a ese corte
        conservan los valores tal como estaban."""
        await cur.execute(
            """SELECT id, valid_from FROM fincheck.manual_charge_concept_versions
               WHERE concept_id = %s AND valid_until IS NULL""",
            (concept_id,),
        )
        version_actual = await cur.fetchone()
        periodo_actual = _periodo_actual()
        if version_actual and version_actual["valid_from"] >= periodo_actual:
            await cur.execute(
                """UPDATE fincheck.manual_charge_concept_versions
                   SET label = %s, bucket = %s, due_day = %s, ajustar_habil = %s WHERE id = %s""",
                (label, bucket, due_day, ajustar_habil, version_actual["id"]),
            )
            return
        if version_actual:
            await cur.execute(
                """UPDATE fincheck.manual_charge_concept_versions
                   SET valid_until = %s WHERE id = %s""",
                (periodo_actual, version_actual["id"]),
            )
        await cur.execute(
            """INSERT INTO fincheck.manual_charge_concept_versions
               (concept_id, label, bucket, due_day, ajustar_habil, valid_from, valid_until)
               VALUES (%s, %s, %s, %s, %s, %s, NULL)""",
            (concept_id, label, bucket, due_day, ajustar_habil, periodo_actual),
        )

    @staticmethod
    async def _cerrar_version_vigente(cur, concept_id: str) -> None:
        """Al archivar (13-sep-26, migración 0054): si la versión vigente
        nació este mismo período, se borra entera -- no tiene ningún mes ya
        calculado que dependa de ella. Si nació antes, se cierra desde este
        período en adelante; los meses anteriores conservan su label/bucket
        sin cambios."""
        await cur.execute(
            """SELECT id, valid_from FROM fincheck.manual_charge_concept_versions
               WHERE concept_id = %s AND valid_until IS NULL""",
            (concept_id,),
        )
        version_actual = await cur.fetchone()
        if not version_actual:
            return
        periodo_actual = _periodo_actual()
        if version_actual["valid_from"] >= periodo_actual:
            await cur.execute(
                "DELETE FROM fincheck.manual_charge_concept_versions WHERE id = %s",
                (version_actual["id"],),
            )
        else:
            await cur.execute(
                """UPDATE fincheck.manual_charge_concept_versions
                   SET valid_until = %s WHERE id = %s""",
                (periodo_actual, version_actual["id"]),
            )

    async def buckets_de(self, user_id: str) -> dict[str, str]:
        """Mapa concept -> bucket de los conceptos activos, para uso interno
        de services/resumen_db.py (sumar cargas por bucket)."""
        activos = await self.listar_activos(user_id)
        return {fila["concept"]: fila["bucket"] for fila in activos}
