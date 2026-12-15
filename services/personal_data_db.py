"""Acceso PostgreSQL a datos personales (transactions/categories) --
Bloque 1 de la migración completa a Postgres (ver artifact "Ruta a
Postgres", 18-ago-26, y Skills/fincheck-supabase-migration/SKILL.md).

Mismo patrón que services/shared_ledger_db.py: pool async, dict_row,
set_request_context antes de cada operación -- el rol de Cloud Run nunca
saltea RLS. Sin lógica financiera acá más allá de resolver categoría por
nombre y hacer upsert de una transacción -- el motor de cálculo real
(finance/*.py) no se toca, esto solo alimenta el espejo.

Postgres es la fuente de verdad productiva. Los helpers legacy de Sheets
quedan solamente para backfills y espejos de respaldo best-effort.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Optional

from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from services.postgres_pool import AsyncConnectionPool


@dataclass
class ResultadoUpsertTransaccion:
    """Resultado explícito de _upsert_transaccion_con_cursor -- el caller
    no tiene que adivinar de un id a solas si la fila se insertó de cero o
    si el upsert pisó una fila existente (columna de sistema `xmax`,
    RETURNING (xmax = 0): 0 en la versión recién insertada, distinto de 0
    en la versión que reemplazó un conflicto vía DO UPDATE -- validado
    contra el Postgres real de Supabase el 8-sep-26, ver A2 en la memoria
    de arquitectura)."""
    transaction_id: str
    insertado: bool


def etiqueta_tarjeta_sql(alias: str = "") -> str:
    """Expresión SQL de la etiqueta mostrada de una tarjeta: nickname
    personalizado si lo tiene (pedido de Martin, 2-sep-26 -- distinguir
    "su VISA" de "la VISA de Dani"), si no issuer+network ("BNA VISA").
    `alias` es el alias de tabla de `fincheck.cards` en el query que la usa
    (ej. "c" si hace `JOIN fincheck.cards c`, "" si no tiene alias) -- una
    sola definición reusada en cuotas_db.py/resumen_db.py/este archivo
    para que las tres pantallas nunca queden con un criterio distinto por
    error de copia."""
    prefijo = f"{alias}." if alias else ""
    return (
        f"COALESCE(NULLIF({prefijo}nickname, ''), "
        f"concat_ws(' ', NULLIF({prefijo}issuer, ''), {prefijo}network))"
    )

_ALIASES_RED = {
    "VISA": ["VISA"],
    "MC": ["MC", "MASTER", "MASTERCARD"],
    "MASTER": ["MC", "MASTER", "MASTERCARD"],
    "MASTERCARD": ["MC", "MASTER", "MASTERCARD"],
    "MP": ["MP", "MERCADO PAGO", "MERCADOPAGO"],
}


def _primera_palabra(texto) -> str:
    """Primer nombre de comercio, sin prefijos de pasarela: "MERPAGO*LAMARY"
    -> "lamary", "FEDERACION PAT0004..." -> "federacion"."""
    from finance.utils import norm
    import re
    partes = [p for p in re.split(r"[^a-z0-9]+", norm(str(texto or ""))) if p]
    pasarelas = {"merpago", "modoqri", "payu", "ar", "www", "mod", "dlo", "pvs"}
    for p in partes:
        if p not in pasarelas and len(p) >= 3:
            return p
    return ""


def _compartido_completo(fila: dict[str, Any]) -> dict[str, Any]:
    """shared_type/shared_value/shared_with_user_id forman la identidad
    webapp/backend/main.py, único lugar que los escribe desde la UI: nunca
    uno sin los otros dos) -- pero un rato largo, cuando una fila
    "resuelta" se reusaba para copiar categoría/compartido a otra
    transacción (match de mail en _resolver_contra_mails_bna, o historial
    de cuotas en buscar_categoria_cuota_historica), solo se propagaba
    `shared_value` como `compartido_valor` suelto y el resto se perdía en
    silencio -- bug real (4-sep-26): 5 de 26 duplicados encontrados de
    FEDERACION PATRONAL en adelante tenían compartido con Dani/Daniela en
    la fila de mail, y la fila del PDF quedaba con el mismo VALOR pero sin
    saber CON QUIÉN. Un solo punto que arma la terna completa (o nada, si
    no hay compartido) para que cualquier función que necesite "copiar el
    compartido de una fila a otra" no pueda volver a partirla en pedazos
    por accidente -- usalo en vez de leer shared_value a mano."""
    if not fila.get("shared_type") or fila.get("shared_value") is None:
        return {"compartido_valor": None, "compartido_tipo": None, "compartido_con_user_id": None}
    return {
        "compartido_valor": float(fila["shared_value"]),
        "compartido_tipo": fila["shared_type"],
        # str(): psycopg devuelve uuid.UUID, y el ledger hace .strip() del id.
        # Sin esto Fase 5 nunca podía mudar la deuda de un mail compartido al
        # consumo del PDF (bug real desde al menos 22-nov-26: COTO, Res Villa
        # Ficcion, Teatro Border quedaban solo como mail).
        "compartido_con_user_id": (str(fila["shared_with_user_id"])
                                   if fila.get("shared_with_user_id") else None),
    }


class CategoriaDuplicadaError(ValueError):
    """Ya existe una categoría propia con ese nombre."""


class CategoriaBaseError(ValueError):
    """Las categorías base del sistema no se pueden modificar."""


class PersonalDataStore:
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

    async def resolver_categoria(self, user_id: str, nombre: str) -> Optional[str]:
        """id de fincheck.categories por nombre (propia del usuario primero,
        base como fallback) -- None si no matchea ninguna (el caller
        guarda la transacción igual, sin category_id, mejor que perderla)."""
        if not nombre:
            return None
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id FROM fincheck.categories
                       WHERE (user_id = %s OR user_id IS NULL) AND lower(name) = lower(%s)
                         AND archived_at IS NULL
                       ORDER BY user_id NULLS LAST LIMIT 1""",
                    (user_id, nombre),
                )
                fila = await cur.fetchone()
                return str(fila["id"]) if fila else None

    async def listar_categorias(self, user_id: str) -> list[str]:
        return [fila["name"] for fila in await self.listar_categorias_detalle(user_id)]

    async def listar_categorias_detalle(self, user_id: str) -> list[dict[str, Any]]:
        """Catálogo activo visible para el usuario, con ownership para la UI."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT name, is_base FROM fincheck.categories
                       WHERE (user_id = %s OR user_id IS NULL) AND archived_at IS NULL
                       ORDER BY lower(name), name""",
                    (user_id,),
                )
                return [
                    {"name": str(fila["name"]), "is_base": bool(fila["is_base"])}
                    for fila in await cur.fetchall()
                ]

    async def categoria_archivada(self, user_id: str, nombre: str) -> bool:
        """True si ``nombre`` existe para este usuario pero está archivada --
        distingue ese caso de "no reconocida" para el mensaje de error de
        agregar_palabra (hallazgo real, auditoría UX 16-oct-26: el 422
        genérico no explicaba por qué una categoría con palabras aprendidas
        ya no admitía palabras nuevas)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT 1 FROM fincheck.categories
                       WHERE (user_id = %s OR user_id IS NULL)
                         AND lower(name) = lower(%s) AND archived_at IS NOT NULL""",
                    (user_id, nombre),
                )
                return bool(await cur.fetchone())

    async def listar_transacciones(
        self, user_id: str, *, sources: list[str], occurred_on: Optional[date] = None,
        eliminadas: Optional[bool] = False,
    ) -> list[dict[str, Any]]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                filtros = ["t.user_id = %s", "t.source = ANY(%s)"]
                params: list[Any] = [user_id, sources]
                if occurred_on is not None:
                    filtros.append("date_trunc('month', t.occurred_on) = %s")
                    params.append(occurred_on)
                if eliminadas is True:
                    filtros.append("t.deleted_at IS NOT NULL")
                    # Copia de mail vinculada al consumo del resumen que la
                    # reemplazó (migración 0072): no es algo que se borró, es
                    # el mismo gasto -- la Papelera no la muestra.
                    filtros.append("t.replaced_by_transaction_id IS NULL")
                elif eliminadas is False:
                    filtros.append("t.deleted_at IS NULL")
                # Papelera (24-nov-26): un mail que el PDF reemplazó (ver
                # pdf_estado_cuenta._resolver_contra_mails_bna) llega acá sin
                # motivo guardado. Se deduce con el mismo criterio del match:
                # consumo de Tarjeta activo del mismo mes, monto ±1 y comercio
                # contenido.
                # ponytail: inferido, no persistido -- si se edita el mes/monto
                # de la fila de Tarjeta la marca se pierde; columna de motivo
                # si alguna vez hace falta exactitud.
                reemplazo = ""
                if eliminadas is True:
                    reemplazo = """, (t.source IN ('mails_bna', 'mails_santander') AND EXISTS (
                               SELECT 1 FROM fincheck.transactions p
                               WHERE p.user_id = t.user_id
                                 AND p.source IN ('gastos_tc', 'sheets_gastos_tc')
                                 AND p.deleted_at IS NULL
                                 AND date_trunc('month', p.occurred_on) = date_trunc('month', t.occurred_on)
                                 AND abs(p.amount - t.amount) <= 1
                                 AND (strpos(lower(p.description), lower(t.description)) > 0
                                      OR strpos(lower(t.description), lower(p.description)) > 0)
                           )) AS reemplazado_por_resumen"""
                await cur.execute(
                    f"""SELECT t.id, t.source, t.source_ref, t.occurred_on,
                               t.description, t.amount, t.direction, t.shared_type,
                               t.shared_value, t.shared_with_user_id, t.created_at, t.deleted_at,
                               t.posted_on, t.es_compra_cuotas, d.occurred_on AS fecha_detectada,
                               EXISTS (SELECT 1 FROM fincheck.transaction_installments i WHERE i.transaction_id = t.id) AS tiene_plan_cuotas,
                               c.name AS category, card.network,
                               {etiqueta_tarjeta_sql('card')} AS card_etiqueta{reemplazo}
                        FROM fincheck.transactions t
                        LEFT JOIN fincheck.categories c ON c.id = t.category_id
                        LEFT JOIN fincheck.cards card ON card.id = t.card_id
                        LEFT JOIN fincheck.detected_movements d
                          ON d.user_id = t.user_id AND t.source_ref = 'detected:' || d.external_id
                        WHERE {' AND '.join(filtros)}
                        ORDER BY t.occurred_on DESC, t.created_at DESC, t.id""",
                    tuple(params),
                )
                return [dict(fila) for fila in await cur.fetchall()]

    async def montos_adicionales(
        self, user_id: str, occurred_on: date, nombres: list[str],
        persona_ids: Optional[dict[str, str]] = None,
    ) -> dict[str, dict[str, float]]:
        """Agrupa los lump-sum de adicionales directamente desde transactions.

        Los lumps se identifican por su ``external_ref`` estable y por la
        descripción ``Nombre (RED)``. No dependen de ``category_id`` ni de
        ``card_id``: ambos pueden ser NULL si el nombre del adicional no es
        una categoría financiera o si todavía no existe un alias de tarjeta.
        """
        salida = {nombre: {} for nombre in nombres}
        if not nombres:
            return salida
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT t.description, t.shared_with_user_id, t.source,
                              t.external_ref, t.created_at,
                              COALESCE(card.network,
                                       NULLIF(split_part(t.external_ref, '-', 2), '')) AS network,
                              t.amount AS total
                       FROM fincheck.transactions t
                       LEFT JOIN fincheck.cards card ON card.id = t.card_id
                       WHERE t.user_id = %s
                         AND t.source = ANY(%s)
                         AND t.external_ref LIKE 'lump-%%'
                         AND date_trunc('month', t.occurred_on) = %s
                         AND t.deleted_at IS NULL
                       ORDER BY t.created_at DESC, t.id DESC""",
                    (user_id, ["gastos_tc", "sheets_gastos_tc"], occurred_on),
                )
                # Un mismo lump puede existir dos veces por compatibilidad
                # histórica (fila nativa + espejo Sheets). Deduplicamos ese
                # hecho por external_ref exacto y después sumamos todos los
                # lumps distintos de una misma persona/red.
                elegidos_por_ref = {}
                for fila in await cur.fetchall():
                    red = str(fila["network"] or "").strip().upper()
                    descripcion = str(fila["description"] or "").strip()
                    por_id = {str(v): k for k, v in (persona_ids or {}).items()}
                    nombre = por_id.get(str(fila.get("shared_with_user_id") or ""))
                    if not nombre:
                        nombre = next(
                            (n for n in nombres
                             if descripcion.casefold() == f"{n} ({red})".casefold()),
                            None,
                        )
                    if nombre and red:
                        persona_id = (persona_ids or {}).get(nombre)
                        prioridad = (
                            bool(persona_id) and str(fila.get("shared_with_user_id") or "") == str(persona_id),
                            fila.get("source") == "gastos_tc",
                        )
                        external_ref = str(fila.get("external_ref") or "").strip()
                        # La consulta solo trae refs lump, pero mantener una
                        # clave única defensiva evita fusionar filas corruptas
                        # sin identidad estable.
                        clave_ref = external_ref or f"sin-ref:{id(fila)}"
                        anterior = elegidos_por_ref.get(clave_ref)
                        if anterior is None or prioridad > anterior[0]:
                            elegidos_por_ref[clave_ref] = (
                                prioridad, nombre, red, float(fila["total"]),
                            )
                for _prioridad, nombre, red, monto in elegidos_por_ref.values():
                    salida[nombre][red] = salida[nombre].get(red, 0.0) + monto
        return salida

    async def buscar_mail_resuelto(
        self, user_id: str, occurred_on: date, comercio: str, monto: float,
        *, sources: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Match conservador de un consumo PDF contra mails ya categorizados.

        Postgres histórico no conserva cuotas/últimos cuatro del staging.
        Por eso solo confirma si comercio+monto+mes dejan exactamente un
        candidato; cualquier ambigüedad vuelve ``None``.
        """
        from finance.utils import norm

        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT t.id, t.description, t.amount, t.shared_type,
                              t.shared_value, t.shared_with_user_id, t.es_compra_cuotas,
                              t.source_ref, c.name AS category
                       FROM fincheck.transactions t
                       JOIN fincheck.categories c ON c.id = t.category_id
                       WHERE t.user_id = %s AND t.source = ANY(%s)
                         AND date_trunc('month', t.occurred_on) = %s
                         AND t.amount BETWEEN %s AND %s
                         AND t.deleted_at IS NULL""",
                    (user_id, sources or ["mails_bna", "mails_santander"],
                     occurred_on, abs(float(monto)) - 1, abs(float(monto)) + 1),
                )
                filas = [dict(f) for f in await cur.fetchall()]
        objetivo = norm(comercio).strip()
        candidatos = []
        for fila in filas:
            descripcion = norm(str(fila["description"])).strip()
            if objetivo and (objetivo in descripcion or descripcion in objetivo):
                candidatos.append({
                    "id": str(fila["id"]),
                    "source_ref": fila["source_ref"],
                    "categoria": str(fila["category"]),
                    "es_compra_cuotas": fila["es_compra_cuotas"],
                    **_compartido_completo(fila),
                })
        return candidatos[0] if len(candidatos) == 1 else None

    async def buscar_mails_resueltos(
        self, user_id: str, occurred_on: date, consumos: list[dict[str, Any]],
        *, sources: Optional[list[str]] = None,
    ) -> list[Optional[dict[str, Any]]]:
        """Resuelve varios consumos con una sola lectura mensual.

        Primer criterio, idéntico a ``buscar_mail_resuelto``: monto con
        tolerancia de un peso, comercio contenido y exactamente un candidato.

        Segundo criterio (9-dic-26), solo si el primero no dio exactamente
        uno y el consumo trae ``fecha``: monto ±1 y MISMO día real del mail
        (``detected_movements.occurred_on``). El banco nombra distinto al
        comercio en el mail y en el PDF ("WWW.COTODIGITAL.COM.AR/SU" vs
        "COTO") y los consumos repetidos (subte, almuerzos) daban varios
        candidatos: el PDF los salteaba porque "ya existía" el mail, y el
        consumo quedaba vivo solo como mail (~$800k/mes de Visa sin
        categoría en Finanzas). Varios candidatos del mismo día solo valen
        si son intercambiables (misma categoría y mismo compartido); cada
        mail se usa una sola vez en este criterio, así dos subtes iguales
        del mismo día emparejan con dos mails distintos.
        """
        from finance.utils import norm

        if not consumos:
            return []
        montos = [abs(float(c["monto"])) for c in consumos]
        minimo, maximo = min(montos) - 1, max(montos) + 1
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT t.id, t.description, t.amount, t.shared_type,
                              t.shared_value, t.shared_with_user_id, t.es_compra_cuotas,
                              t.source_ref, c.name AS category, d.occurred_on AS fecha_real,
                              date_trunc('month', t.occurred_on) = %s AS mismo_mes
                       FROM fincheck.transactions t
                       JOIN fincheck.categories c ON c.id = t.category_id
                       LEFT JOIN fincheck.detected_movements d
                         ON d.user_id = t.user_id AND t.source_ref = 'detected:' || d.external_id
                       WHERE t.user_id = %s AND t.source = ANY(%s)
                         AND date_trunc('month', t.occurred_on)
                             BETWEEN %s::date - interval '1 month' AND %s
                         AND t.amount BETWEEN %s AND %s
                         AND t.deleted_at IS NULL
                       ORDER BY t.created_at, t.id""",
                    (occurred_on, user_id, sources or ["mails_bna", "mails_santander"],
                     occurred_on, occurred_on, minimo, maximo),
                )
                filas = [dict(f) for f in await cur.fetchall()]

        def _match(fila):
            return {
                "id": str(fila["id"]),
                "source_ref": fila["source_ref"],
                "categoria": str(fila["category"]),
                "es_compra_cuotas": fila["es_compra_cuotas"],
                **_compartido_completo(fila),
            }

        usados_por_fecha: set[str] = set()
        resultados: list[Optional[dict[str, Any]]] = []
        for consumo, monto in zip(consumos, montos):
            objetivo = norm(str(consumo.get("comercio") or "")).strip()
            candidatos = []
            for fila in filas:
                if (not fila["mismo_mes"] or str(fila["id"]) in usados_por_fecha
                        or abs(float(fila["amount"]) - monto) > 1):
                    continue
                descripcion = norm(str(fila["description"])).strip()
                if objetivo and (objetivo in descripcion or descripcion in objetivo):
                    candidatos.append(fila)
            if len(candidatos) == 1:
                usados_por_fecha.add(str(candidatos[0]["id"]))
                resultados.append(_match(candidatos[0]))
                continue
            fecha = consumo.get("fecha")
            del_dia = [
                f for f in filas
                if fecha and f["fecha_real"] == fecha and str(f["id"]) not in usados_por_fecha
                and abs(float(f["amount"]) - monto) <= 1
            ]
            equivalentes = {
                (str(f["category"]), f["shared_with_user_id"], f["shared_value"], f["es_compra_cuotas"])
                for f in del_dia
            }
            if del_dia and len(equivalentes) == 1:
                usados_por_fecha.add(str(del_dia[0]["id"]))
                resultados.append(_match(del_dia[0]))
            else:
                resultados.append(None)

        # Tercer criterio (9-dic-26), recién cuando los exactos ya tomaron
        # sus mails: el día del mail y el del resumen a veces difieren en
        # uno o dos (Federación Patronal: mail 20-sep / PDF 18.09, mail
        # 20-oct / PDF 19.10). Se exige el mismo primer nombre de comercio y
        # un único candidato a esa distancia, probando primero a 1 día. Solo
        # para renglones únicos en el resumen (comercio+monto): con consumos
        # repetidos (subte) un mail de otro día es otro viaje, no este.
        claves = [(_primera_palabra(c.get("comercio")), round(m)) for c, m in zip(consumos, montos)]
        repetidas = {k for k in claves if claves.count(k) > 1}
        for distancia in (1, 2):
            for indice, (consumo, monto) in enumerate(zip(consumos, montos)):
                fecha = consumo.get("fecha")
                if resultados[indice] is not None or not fecha or claves[indice] in repetidas:
                    continue
                palabra = _primera_palabra(consumo.get("comercio"))
                vecinos = [
                    f for f in filas
                    if palabra and f["fecha_real"]
                    and abs((f["fecha_real"] - fecha).days) == distancia
                    and str(f["id"]) not in usados_por_fecha
                    and abs(float(f["amount"]) - monto) <= 1
                    and _primera_palabra(f["description"]) == palabra
                ]
                if len(vecinos) == 1:
                    usados_por_fecha.add(str(vecinos[0]["id"]))
                    resultados[indice] = _match(vecinos[0])
        return resultados

    async def existe_gasto_por_monto_comercio(
        self, user_id: str, monto: float, comercio: str,
        *, periodo: Optional[date] = None, sources: Optional[list[str]] = None,
    ) -> bool:
        """`periodo` (13-oct-26, hallazgo de auditoría): antes matcheaba por
        monto+comercio en TODO el historial, sin acotar por fecha -- para un
        gasto recurrente de monto fijo (ej. una suscripción) bastaba una
        carga manual vieja para que CUALQUIER mes futuro se asumiera "ya
        cargado" y el consumo real de ese mes nunca se mostrara como
        pendiente. Con `periodo`, acota al mes de ese consumo (mismo
        criterio que `buscar_gasto_bot_unico_por_periodo`). Sin `periodo`
        (callers legacy que no lo pasan) conserva el comportamiento viejo."""
        from finance.utils import norm
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                if periodo is not None:
                    await cur.execute(
                        """SELECT description FROM fincheck.transactions
                           WHERE user_id = %s AND source = ANY(%s) AND amount = %s
                             AND date_trunc('month', occurred_on) = date_trunc('month', %s::date)
                             AND deleted_at IS NULL""",
                        (user_id, sources or ["gastos_bot", "sheets_gastos_bot"], abs(float(monto)), periodo),
                    )
                else:
                    await cur.execute(
                        """SELECT description FROM fincheck.transactions
                           WHERE user_id = %s AND source = ANY(%s) AND amount = %s
                             AND deleted_at IS NULL""",
                        (user_id, sources or ["gastos_bot", "sheets_gastos_bot"], abs(float(monto))),
                    )
                objetivo = norm(comercio).strip()
                return bool(objetivo) and any(
                    objetivo in norm(f["description"]).strip()
                    or norm(f["description"]).strip() in objetivo
                    for f in await cur.fetchall())

    async def buscar_gasto_bot_unico_por_periodo(
        self, user_id: str, monto: float, comercio: str, periodo: date,
        *, sources: Optional[list[str]] = None,
    ) -> Optional[dict[str, Any]]:
        """Match único y conservador para reconciliar cuotas de Mercado Pago
        contra el PDF real (10-sep-26, migración 0053, pedido de Martin --
        ver services/pdf_estado_cuenta.py::_reconciliar_cuotas_mp).

        Por MES, no por fecha exacta (hallazgo real de Codex en la revisión
        de código -- la versión anterior, `buscar_gasto_bot_unico_por_
        fecha`, comparaba contra el día real de compra del PDF, pero
        `_upsert_transaccion_movimiento` (webapp/backend/main.py) siempre
        persiste `occurred_on` como el día 1 del mes elegido al aceptar --
        `_mes_a_serial` no tiene noción del día real. Con fecha exacta esto
        NUNCA encontraba nada en el camino normal -- deployado roto sin que
        ningún test lo detectara, porque los tests mockeaban este método en
        vez de ejercitar el contrato real). `periodo` puede ser cualquier
        día del mes que corresponde, se trunca a mes acá mismo.

        A diferencia de existe_gasto_por_monto_comercio (pensado solo para
        decidir "saltear sin escribir nada", donde un match de más es
        inofensivo), acá el resultado se usa para MUTAR el plan de cuotas de
        una transacción concreta -- por eso exige candidato único; cualquier
        ambigüedad (0 o 2+ candidatos) devuelve None y el caller no escribe
        nada."""
        from finance.utils import norm

        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id, description, es_compra_cuotas FROM fincheck.transactions
                       WHERE user_id = %s AND source = ANY(%s) AND amount = %s
                         AND date_trunc('month', occurred_on) = date_trunc('month', %s::date)
                         AND deleted_at IS NULL""",
                    (user_id, sources or ["gastos_bot", "sheets_gastos_bot"],
                     abs(float(monto)), periodo),
                )
                filas = await cur.fetchall()
        objetivo = norm(comercio).strip()
        candidatos = [
            f for f in filas
            if objetivo and (
                objetivo in norm(f["description"]).strip()
                or norm(f["description"]).strip() in objetivo
            )
        ]
        if len(candidatos) != 1:
            return None
        fila = candidatos[0]
        return {"id": str(fila["id"]), "es_compra_cuotas": fila["es_compra_cuotas"]}

    async def existen_gastos_por_monto_comercio(
        self, user_id: str, consumos: list[dict[str, Any]],
        *, sources: Optional[list[str]] = None,
    ) -> list[bool]:
        """Versión por lote usada por el importador de resúmenes.

        Conserva exactamente el matching de ``existe_gasto_por_monto_comercio``
        pero abre una sola conexión y trae sólo los montos involucrados. Un
        resumen real hacía una conexión Postgres por consumo y tardaba cerca
        de tres minutos aun cuando no había nada nuevo que escribir.

        `occurred_on` por consumo (13-oct-26, hallazgo de auditoría, mismo
        motivo que `existe_gasto_por_monto_comercio`): acota el match al mes
        de CADA consumo en vez de todo el historial. Un consumo sin
        `occurred_on` no se acota (conserva el comportamiento viejo para ese
        ítem puntual, no para el lote entero)."""
        from finance.utils import norm

        if not consumos:
            return []
        montos = [abs(float(c["monto"])) for c in consumos]
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT amount, description, date_trunc('month', occurred_on)::date AS mes
                       FROM fincheck.transactions
                       WHERE user_id = %s AND source = ANY(%s)
                         AND amount = ANY(%s) AND deleted_at IS NULL""",
                    (user_id, sources or ["gastos_bot", "sheets_gastos_bot"], montos),
                )
                filas = [dict(f) for f in await cur.fetchall()]

        # Dos índices: uno acotado por (monto, mes) para consumos con fecha,
        # otro sólo por monto (comportamiento viejo) para los que no la traen.
        por_monto_y_mes: dict[tuple[float, date], list[str]] = {}
        por_monto: dict[float, list[str]] = {}
        for fila in filas:
            monto_fila = abs(float(fila["amount"]))
            descripcion = norm(str(fila["description"])).strip()
            por_monto.setdefault(monto_fila, []).append(descripcion)
            por_monto_y_mes.setdefault((monto_fila, fila["mes"]), []).append(descripcion)

        salida = []
        for consumo, monto in zip(consumos, montos):
            objetivo = norm(str(consumo.get("comercio") or "")).strip()
            occurred_on = consumo.get("occurred_on")
            mes = date(occurred_on.year, occurred_on.month, 1) if occurred_on else None
            candidatas = por_monto_y_mes.get((monto, mes), []) if mes else por_monto.get(monto, [])
            salida.append(bool(objetivo) and any(
                objetivo in descripcion or descripcion in objetivo
                for descripcion in candidatas if descripcion
            ))
        return salida

    async def buscar_categoria_cuota_historica(
        self, user_id: str, tarjeta: str, nro_op: str, *,
        comercio: str = "", monto: Optional[float] = None,
        cuotas: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """Reutiliza una categoría de GASTOS TC sólo con evidencia única.

        La identidad preferida sigue siendo ``external_ref+nro_op``. El
        histórico migrado desde Sheets no tenía ``external_ref`` y usa
        ``source='sheets_gastos_tc'``; para esas filas se admite un fallback
        conservador por red+comercio+monto+total de cuotas.
        """
        from finance.utils import norm

        operacion = str(nro_op or "").strip()
        red = str(tarjeta or "").strip().upper()
        if not operacion or not red:
            return None
        aliases = _ALIASES_RED.get(red, [red])
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT c.name AS category, t.shared_type, t.shared_value, t.shared_with_user_id
                       FROM fincheck.transactions t
                       JOIN fincheck.categories c ON c.id = t.category_id
                       JOIN fincheck.cards card ON card.id = t.card_id
                       WHERE t.user_id = %s
                         AND t.source = 'gastos_tc'
                         AND t.external_ref IS NOT NULL
                         AND right(t.external_ref, length(%s)) = %s
                         AND upper(card.network) = ANY(%s)
                         AND t.deleted_at IS NULL
                       ORDER BY t.occurred_on DESC, t.created_at DESC""",
                    (user_id, operacion, operacion, aliases),
                )
                filas = await cur.fetchall()
                filas_legacy = []
                if not filas and comercio and monto is not None and cuotas and cuotas > 1:
                    await cur.execute(
                        """SELECT c.name AS category, t.shared_type, t.shared_value, t.shared_with_user_id,
                                  t.description
                           FROM fincheck.transactions t
                           JOIN fincheck.categories c ON c.id = t.category_id
                           JOIN fincheck.cards card ON card.id = t.card_id
                           WHERE t.user_id = %s
                             AND t.source IN ('sheets_gastos_tc', 'sheets_cuotas_compra')
                             AND abs(t.amount) = abs(%s)
                             AND upper(card.network) = ANY(%s)
                             AND t.deleted_at IS NULL
                           ORDER BY t.occurred_on DESC, t.created_at DESC""",
                        (user_id, float(monto), aliases),
                    )
                    filas_legacy = await cur.fetchall()

        if filas:
            return self._categoria_compartido_inequivocos(filas)
        if not filas_legacy or not cuotas:
            return None

        patron_cuota = re.compile(rf"\s*/\s*0*{int(cuotas)}(?:\s+\d+)?\s*$", re.IGNORECASE)
        objetivo = norm(comercio).strip()
        filas_compatibles = []
        for fila in filas_legacy:
            descripcion = str(fila.get("description") or "")
            if not patron_cuota.search(descripcion):
                continue
            base = patron_cuota.sub("", descripcion)
            if norm(base).strip() == objetivo:
                filas_compatibles.append(fila)
        return self._categoria_compartido_inequivocos(filas_compatibles)

    async def existe_instalment_cubierto(
        self, user_id: str, tarjeta: str, comercio: str, monto: float,
        due_period: date, cuotas: int, ya_cubiertas: int = 0,
    ) -> bool:
        """True si YA existe, para cualquier `source` (incluido lo migrado
        de Sheets como 'sheets_cuotas_compra', invisible para
        buscar_categoria_cuota_historica), un installment activo que cubre
        exactamente este período/comercio/monto/red.

        Chequeo de contenido, no de identidad de import -- a diferencia de
        migrar_external_ref (que renombra una fila cuando se conoce el
        external_ref legado exacto), esto evita crear una fila nueva de
        entrada cuando la cuota ya está trackeada bajo cualquier esquema de
        identidad, incluido uno que ``resumen_nro`` inestable entre lecturas
        del mismo PDF nunca podría adivinar (bug real, 31-ago-26: la misma
        cuota de Mastercard terminó en 3 filas porque cada intento de PDF
        extrajo un resumen_nro distinto).

        `ya_cubiertas` (hallazgo auditoría 20-oct-26): dos compras REALES y
        distintas pueden compartir comercio+monto+cuotas+red+período (ej. el
        mismo producto comprado dos veces el mismo mes) -- sin esto, la
        segunda se confunde con la primera y se pierde en silencio. El
        caller que resuelve un lote de PDF pasa cuántas veces ya le asignó
        este mismo patrón a otro consumo de este lote; solo cuenta como
        cubierto si hay MÁS filas en la base que cobertura ya reclamada."""
        if not comercio or monto is None or not cuotas or cuotas <= 1 or due_period is None:
            return False
        red = str(tarjeta or "").strip().upper()
        if not red:
            return False
        aliases = _ALIASES_RED.get(red, [red])
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                filas = await self._buscar_instalments_cubiertos_con_cursor(
                    cur, user_id=user_id, monto=monto, due_period=due_period,
                    cuotas=cuotas, aliases=aliases,
                )
        return self._filas_cubren_comercio(filas, comercio, cuotas, ya_cubiertas)

    async def es_cuota_congelada(
        self, user_id: str, tarjeta: str, comercio: str, cuotas: int,
        cuota_actual: int, due_period: date,
    ) -> bool:
        """True si la MISMA cuota (n/N) de este comercio ya se cobró en uno de
        los dos meses anteriores: el contador no avanza, así que no es un plan
        de cuotas sino un cargo mensual que el banco imprime como cuota fija
        (CINE FAN BLACK "10/18" todos los meses, 10-dic-26). Ver
        pdf_estado_cuenta._resolver_contra_cuotas_existentes."""
        if not comercio or not cuotas or cuotas <= 1 or not cuota_actual or due_period is None:
            return False
        red = str(tarjeta or "").strip().upper()
        if not red:
            return False
        aliases = _ALIASES_RED.get(red, [red])
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT t.description
                       FROM fincheck.transaction_installments i
                       JOIN fincheck.transactions t
                         ON t.id = i.transaction_id AND t.user_id = i.user_id
                       JOIN fincheck.cards card ON card.id = t.card_id AND card.user_id = t.user_id
                       WHERE t.user_id = %s
                         AND i.installment_count = %s
                         AND i.installment_number = %s
                         AND i.due_period < %s
                         AND i.due_period >= (%s::date - interval '2 months')
                         AND upper(card.network) = ANY(%s)
                         AND t.deleted_at IS NULL""",
                    (user_id, int(cuotas), int(cuota_actual), due_period, due_period, aliases),
                )
                filas = await cur.fetchall()
                if self._filas_cubren_comercio(filas, comercio, cuotas):
                    return True
                # Los meses que ya pasaron por esta regla quedan como gasto
                # único "COMERCIO n/N", sin plan: sin esto, al tercer mes no
                # quedaba ninguna cuota previa y volvía a armarse un plan.
                await cur.execute(
                    """SELECT t.description
                       FROM fincheck.transactions t
                       JOIN fincheck.cards card ON card.id = t.card_id AND card.user_id = t.user_id
                       WHERE t.user_id = %s
                         AND t.source = 'gastos_tc'
                         AND t.occurred_on < %s
                         AND t.occurred_on >= (%s::date - interval '2 months')
                         AND upper(card.network) = ANY(%s)
                         AND t.deleted_at IS NULL""",
                    (user_id, due_period, due_period, aliases),
                )
                from finance.utils import norm
                objetivo = norm(f"{comercio} {int(cuota_actual)}/{int(cuotas)}").strip()
                return any(norm(str(f["description"] or "")).strip() == objetivo
                           for f in await cur.fetchall())

    async def filas_por_external_ref(
        self, user_id: str, source: str, external_refs: list[str],
    ) -> dict[str, dict[str, Any]]:
        """external_ref -> {"mes", "dia", "monto"} (occurred_on, posted_on,
        amount) de las transacciones activas que ya lo usan. Ver
        pdf_estado_cuenta._id_fn_visa_debitos_repetidos."""
        refs = list(dict.fromkeys(ref for ref in external_refs if ref))
        if not source or not refs:
            return {}
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT external_ref, occurred_on, posted_on, amount
                       FROM fincheck.transactions
                       WHERE user_id = %s AND source = %s
                         AND external_ref = ANY(%s)
                         AND deleted_at IS NULL""",
                    (user_id, source, refs),
                )
                return {
                    str(f["external_ref"]): {
                        "mes": f["occurred_on"], "dia": f["posted_on"],
                        "monto": abs(float(f["amount"])),
                    }
                    for f in await cur.fetchall()
                }

    async def external_refs_transacciones_existentes(
        self, user_id: str, source: str, external_refs: list[str],
    ) -> set[str]:
        """Identidades externas que ya pertenecen a transacciones activas.

        A diferencia de los matchers por monto/comercio/fecha, esta consulta no
        puede fusionar dos consumos reales iguales: compara la identidad exacta
        que el importador extrajo de la linea del resumen.
        """
        refs = list(dict.fromkeys(ref for ref in external_refs if ref))
        if not source or not refs:
            return set()
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT external_ref
                       FROM fincheck.transactions
                       WHERE user_id = %s AND source = %s
                         AND external_ref = ANY(%s)
                         AND deleted_at IS NULL""",
                    (user_id, source, refs),
                )
                return {str(fila["external_ref"]) for fila in await cur.fetchall()}

    @staticmethod
    async def _buscar_instalments_cubiertos_con_cursor(
        cur, *, user_id: str, monto: float, due_period: date,
        cuotas: int, aliases: list[str],
    ) -> list[dict[str, Any]]:
        await cur.execute(
            """SELECT t.description
               FROM fincheck.transaction_installments i
               JOIN fincheck.transactions t
                 ON t.id = i.transaction_id AND t.user_id = i.user_id
               JOIN fincheck.cards card ON card.id = t.card_id AND card.user_id = t.user_id
               WHERE t.user_id = %s
                 AND i.due_period = %s
                 AND i.installment_count = %s
                 AND abs(i.amount) = abs(%s)
                 AND upper(card.network) = ANY(%s)
                 AND t.deleted_at IS NULL""",
            (user_id, due_period, int(cuotas), float(monto), aliases),
        )
        return await cur.fetchall()

    @staticmethod
    def _filas_cubren_comercio(
        filas: list[dict[str, Any]], comercio: str, cuotas: int, ya_cubiertas: int = 0,
    ) -> bool:
        from finance.utils import norm
        patron_cuota = re.compile(rf"\s*/\s*0*{int(cuotas)}(?:\s+\d+)?\s*$", re.IGNORECASE)
        objetivo = norm(comercio).strip()
        coincidencias = 0
        for fila in filas:
            base = patron_cuota.sub("", str(fila.get("description") or ""))
            if norm(base).strip() == objetivo:
                coincidencias += 1
        return coincidencias > ya_cubiertas

    async def guardar_continuacion_cuota_si_descubierta(
        self, *, user_id: str, tarjeta: str, comercio: str, monto: float,
        due_period: date, cuotas: int, source: str, source_ref: str,
        occurred_on: date, description: str, category_id: Optional[str],
        card_id: Optional[str], external_ref: str,
        installment_number: int, shared_type: Optional[str] = None,
        shared_value: Optional[float] = None,
        shared_with_user_id: Optional[str] = None,
        ya_cubiertas: int = 0,
    ) -> Optional[str]:
        """Chequea cobertura y escribe una continuacion de cuota atomicamente.

        El lock por usuario vive solamente durante esta transaccion corta. Asi,
        dos imports concurrentes no pueden observar ambos la cuota descubierta
        y crear dos planes, sin retener una conexion durante I/O externo.

        `ya_cubiertas`: mismo criterio que existe_instalment_cubierto -- el
        caller lo pasa cuando este mismo patrón (comercio+monto+cuotas+
        período) ya le fue asignado a OTRO consumo distinto de este mismo
        lote de import, para no confundir una segunda compra real idéntica
        con la cobertura ya reclamada por la primera.

        Devuelve ``None`` cuando otro plan activo ya cubre la cuota; en caso
        contrario devuelve el id insertado/actualizado.
        """
        if not comercio or monto is None or cuotas <= 1 or due_period is None:
            raise ValueError("Datos insuficientes para guardar la continuacion de cuota.")
        red = str(tarjeta or "").strip().upper()
        aliases = _ALIASES_RED.get(red, [red]) if red else []
        if not aliases:
            raise ValueError("La continuacion de cuota requiere una red de tarjeta.")

        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (user_id,),
                )
                filas = await self._buscar_instalments_cubiertos_con_cursor(
                    cur, user_id=user_id, monto=monto, due_period=due_period,
                    cuotas=cuotas, aliases=aliases,
                )
                if self._filas_cubren_comercio(filas, comercio, cuotas, ya_cubiertas):
                    return None

                resultado = await self._upsert_transaccion_con_cursor(
                    cur, user_id=user_id, source=source, source_ref=source_ref,
                    occurred_on=occurred_on, description=description,
                    monto_con_signo=monto, category_id=category_id,
                    shared_type=shared_type, shared_value=shared_value,
                    shared_with_user_id=shared_with_user_id, card_id=card_id,
                    external_ref=external_ref,
                )
                await self._upsert_plan_cuotas_con_cursor(
                    cur, user_id=user_id, transaction_id=resultado.transaction_id,
                    installment_number=installment_number,
                    installment_count=cuotas, amount=monto,
                    due_period=due_period,
                )
                return resultado.transaction_id

    @staticmethod
    def _categoria_compartido_inequivocos(filas: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        candidatos: list[dict[str, Any]] = []
        vistos: set[tuple] = set()
        for fila in filas:
            compartido = _compartido_completo(fila)
            # La clave de unicidad tiene que incluir la terna completa, no
            # solo categoría+valor -- dos filas con el mismo valor pero
            # compartidas con personas distintas (ej. $5.000 con Dani vs
            # $5.000 con Papá) antes se veían como "un solo candidato"
            # ambiguo enmascarado, perdiendo la ambigüedad real que
            # justamente esta función existe para detectar.
            clave = (
                str(fila["category"]), compartido["compartido_valor"],
                compartido["compartido_tipo"], compartido["compartido_con_user_id"],
            )
            if clave not in vistos:
                vistos.add(clave)
                candidatos.append({"categoria": str(fila["category"]), **compartido})
        return candidatos[0] if len(candidatos) == 1 else None

    async def actualizar_transaccion(
        self, user_id: str, transaction_id: str, **cambios: Any,
    ) -> bool:
        permitidos = {
            "occurred_on", "description", "amount", "category_id", "shared_type",
            "shared_value", "shared_with_user_id", "card_id", "posted_on",
        }
        invalidos = set(cambios) - permitidos
        if invalidos:
            raise ValueError(f"Campos de transacción no editables: {sorted(invalidos)}")
        if not cambios:
            return False
        await self._ensure_open()
        asignaciones = [f"{campo} = %s" for campo in cambios]
        params = [*cambios.values(), user_id, transaction_id]
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    f"""UPDATE fincheck.transactions
                        SET {', '.join(asignaciones)}, updated_at = now()
                        WHERE user_id = %s AND id = %s""",
                    tuple(params),
                )
                return cur.rowcount == 1

    async def obtener_transaccion(self, user_id: str, transaction_id: str) -> Optional[dict[str, Any]]:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT t.id, t.source, t.source_ref, t.occurred_on, t.description, t.amount, t.direction,
                              shared_type, shared_value, shared_with_user_id, category_id, card_id, deleted_at,
                              es_compra_cuotas, t.replaced_by_transaction_id, c.name AS category_name,
                              t.posted_on, EXISTS (SELECT 1 FROM fincheck.transaction_installments i WHERE i.transaction_id = t.id) AS tiene_plan_cuotas
                       FROM fincheck.transactions t
                       LEFT JOIN fincheck.categories c ON c.id=t.category_id
                       WHERE t.user_id = %s AND t.id = %s""",
                    (user_id, transaction_id),
                )
                fila = await cur.fetchone()
                return dict(fila) if fila else None

    async def marcar_papelera_por_id(
        self, user_id: str, transaction_id: str, *, restaurar: bool = False,
    ) -> bool:
        await self._ensure_open()
        valor = "NULL" if restaurar else "now()"
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    # Una copia de mail vinculada al consumo del resumen
                    # (migración 0072) no se restaura: volvería a contar el
                    # mismo gasto dos veces (Codex, 11-dic-26).
                    f"""UPDATE fincheck.transactions
                        SET deleted_at = {valor}, updated_at = now()
                        WHERE user_id = %s AND id = %s
                          {"AND replaced_by_transaction_id IS NULL" if restaurar else ""}""",
                    (user_id, transaction_id),
                )
                return cur.rowcount == 1

    async def migrar_external_ref(
        self, user_id: str, source: str, external_ref_legado: str,
        external_ref_nuevo: str, source_ref_nuevo: str,
    ) -> bool:
        """Renombra el external_ref de una fila activa existente en vez de
        dejar que un external_ref nuevo (ej. resumen_nro pasa de "0" al
        número real tras reprocesar el PDF con el parser corregido) cree
        una fila duplicada -- bug real, ago-26: 24 compras de Mastercard
        quedaron dos veces en GASTOS TC/Cuotas."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.transactions
                       SET external_ref = %s, source_ref = %s, updated_at = now()
                       WHERE user_id = %s AND source = %s AND external_ref = %s
                         AND deleted_at IS NULL""",
                    (external_ref_nuevo, source_ref_nuevo, user_id, source, external_ref_legado),
                )
                return cur.rowcount == 1

    async def marcar_papelera_por_external_ref(
        self, user_id: str, source: str, external_ref: str,
    ) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.transactions
                       SET deleted_at = now(), updated_at = now()
                       WHERE user_id = %s AND source = %s AND external_ref = %s
                         AND deleted_at IS NULL""",
                    (user_id, source, external_ref),
                )
                return cur.rowcount == 1

    async def upsert_transaccion(
        self, *, user_id: str, source: str, source_ref: str, occurred_on: date,
        description: str, monto_con_signo: float, currency: str = "ARS",
        category_id: Optional[str] = None, shared_type: Optional[str] = None,
        shared_value: Optional[float] = None, shared_with_user_id: Optional[str] = None,
        card_id: Optional[str] = None, external_ref: Optional[str] = None,
        payment_rail: Optional[str] = None,
        plan_cuotas: Optional[dict] = None, posted_on: Optional[date] = None,
        adoptar_transaction_id: Optional[str] = None, es_compra_cuotas: Optional[bool] = None,
    ) -> str:
        """Con external_ref, upsert por la identidad externa del usuario
        (user_id, source, external_ref) y actualiza source_ref como ubicación
        operativa. Sin external_ref conserva el mecanismo histórico por fila
        de Sheets. `adoptar_transaction_id`: ver upsert_transaccion_con_resultado."""
        resultado = await self.upsert_transaccion_con_resultado(
            user_id=user_id, source=source, source_ref=source_ref,
            occurred_on=occurred_on, description=description,
            monto_con_signo=monto_con_signo, currency=currency,
            category_id=category_id, shared_type=shared_type,
            shared_value=shared_value, shared_with_user_id=shared_with_user_id,
            card_id=card_id, external_ref=external_ref, payment_rail=payment_rail,
            plan_cuotas=plan_cuotas, posted_on=posted_on,
            adoptar_transaction_id=adoptar_transaction_id, es_compra_cuotas=es_compra_cuotas,
        )
        return resultado.transaction_id

    async def upsert_transaccion_con_resultado(
        self, *, user_id: str, source: str, source_ref: str, occurred_on: date,
        description: str, monto_con_signo: float, currency: str = "ARS",
        category_id: Optional[str] = None, shared_type: Optional[str] = None,
        shared_value: Optional[float] = None, shared_with_user_id: Optional[str] = None,
        card_id: Optional[str] = None, external_ref: Optional[str] = None,
        payment_rail: Optional[str] = None, es_compra_cuotas: Optional[bool] = None,
        reemplazo_plan_cuotas: Optional[dict] = None, plan_cuotas: Optional[dict] = None,
        posted_on: Optional[date] = None, revivir_papelera: bool = False,
        adoptar_transaction_id: Optional[str] = None,
    ) -> ResultadoUpsertTransaccion:
        """`adoptar_transaction_id` (11-dic-26, unificación mail/PDF, pedido de
        Martin: "que ese gasto sea UNO y no DOS"): la fila de mail que el
        resumen confirma pasa a ser la del resumen -- se le cambia la identidad
        (source/external_ref/source_ref) en esta MISMA transacción y el upsert
        la actualiza con los datos del PDF. Antes se creaba otra fila y la del
        mail iba a la papelera. Si no se puede adoptar (ya borrada, o la
        identidad del PDF ya existe), sigue como antes; el caller compara el
        id devuelto para saber si adoptó.

        Igual que upsert_transaccion, pero además devuelve si la fila se
        insertó de cero (ResultadoUpsertTransaccion.insertado) -- lo usa
        aceptar_movimiento (webapp/backend/main.py) para decidir si empujar
        una entrada de /deshacer sin depender del espejo a Sheets (A2,
        8-sep-26, desligar Sheets).

        es_compra_cuotas (10-sep-26, ver migración 0053): None para todo
        caller que no pase por una decisión humana explícita (import de PDF,
        continuaciones de Fase 6) -- solo aceptar_movimiento
        (webapp/backend/main.py) pasa el true/false real del toggle.

        plan_cuotas ejecuta el upsert incremental usado por el importador de
        PDF en la MISMA transacción SQL que el padre. A diferencia de
        reemplazo_plan_cuotas, no borra cuotas históricas anteriores.

        reemplazo_plan_cuotas (16-sep-26, auditoría cruzada, bug real): dict
        con los kwargs de reemplazar_plan_cuotas (es_compra_cuotas,
        installment_number, installment_count, amount, due_period) para
        ejecutarlo en la MISMA transacción SQL que el upsert principal --
        antes aceptar_movimiento llamaba a reemplazar_plan_cuotas() por
        separado, después de que este UPSERT ya se había confirmado; si el
        plan fallaba, la transacción quedaba guardada sin sus cuotas, sin
        undo, y un reintento no la reparaba (insertado=False la segunda
        vez). None (default) conserva el comportamiento histórico para
        callers sin reemplazo explícito."""
        if reemplazo_plan_cuotas is not None and plan_cuotas is not None:
            raise ValueError(
                "reemplazo_plan_cuotas y plan_cuotas son mutuamente excluyentes.")
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                if adoptar_transaction_id and external_ref:
                    await self._adoptar_transaccion_con_cursor(
                        cur, user_id=user_id, transaction_id=adoptar_transaction_id,
                        source=source, external_ref=external_ref, source_ref=source_ref)
                resultado = await self._upsert_transaccion_con_cursor(
                    cur, user_id=user_id, source=source, source_ref=source_ref,
                    occurred_on=occurred_on, description=description,
                    monto_con_signo=monto_con_signo, currency=currency,
                    category_id=category_id, shared_type=shared_type,
                    shared_value=shared_value, shared_with_user_id=shared_with_user_id,
                    card_id=card_id, external_ref=external_ref,
                    payment_rail=payment_rail, es_compra_cuotas=es_compra_cuotas,
                    posted_on=posted_on, revivir_papelera=revivir_papelera,
                )
                if reemplazo_plan_cuotas is not None:
                    await self._reemplazar_plan_cuotas_con_cursor(
                        cur, user_id=user_id, transaction_id=resultado.transaction_id,
                        **reemplazo_plan_cuotas,
                    )
                if plan_cuotas is not None:
                    await self._upsert_plan_cuotas_con_cursor(
                        cur, user_id=user_id, transaction_id=resultado.transaction_id,
                        **plan_cuotas,
                    )
                return resultado

    @staticmethod
    async def _adoptar_transaccion_con_cursor(
        cur, *, user_id: str, transaction_id: str, source: str, external_ref: str, source_ref: str,
    ) -> bool:
        """Le pone a una fila activa la identidad del PDF que la confirma, para
        que el upsert siguiente la actualice en vez de crear otra. Sus cuotas
        se rearman con las del resumen (la fuente real). False si la fila no
        está activa o esa identidad ya la tiene otra fila."""
        await cur.execute(
            """UPDATE fincheck.transactions t
               SET source=%s, external_ref=%s, source_ref=%s, updated_at=now()
               WHERE t.user_id=%s AND t.id=%s AND t.deleted_at IS NULL
                 -- Solo una fila de mail se adopta (Codex): un id equivocado
                 -- nunca convierte otro gasto en el consumo del resumen.
                 AND t.source IN ('mails_bna', 'mails_santander')
                 AND NOT EXISTS (
                     SELECT 1 FROM fincheck.transactions o
                     WHERE o.user_id=t.user_id AND o.id<>t.id AND o.source=%s
                       AND (o.external_ref=%s OR o.source_ref=%s))
               RETURNING id""",
            (source, external_ref, source_ref, user_id, transaction_id,
             source, external_ref, source_ref),
        )
        if not await cur.fetchone():
            return False
        await cur.execute(
            "DELETE FROM fincheck.transaction_installments WHERE transaction_id=%s",
            (transaction_id,),
        )
        return True

    @staticmethod
    async def _upsert_transaccion_con_cursor(
        cur, *, user_id: str, source: str, source_ref: str, occurred_on: date,
        description: str, monto_con_signo: float, currency: str = "ARS",
        category_id: Optional[str] = None, shared_type: Optional[str] = None,
        shared_value: Optional[float] = None, shared_with_user_id: Optional[str] = None,
        card_id: Optional[str] = None, external_ref: Optional[str] = None,
        payment_rail: Optional[str] = None, es_compra_cuotas: Optional[bool] = None,
        posted_on: Optional[date] = None, revivir_papelera: bool = False,
    ) -> ResultadoUpsertTransaccion:
        """`revivir_papelera` (11-dic-26): solo aceptar_movimiento lo pide. Un
        /deshacer viejo mandó la fila a la papelera; al volver a aceptar el
        mismo movimiento, el ON CONFLICT la actualizaba sin limpiar
        deleted_at y el gasto quedaba cargado pero escondido (2 casos reales,
        sep/oct-26). La importación de PDF NO lo usa: ahí "borrar y re-subir
        no recrea el consumo" es a propósito."""
        amount = abs(monto_con_signo)
        direction = "income" if monto_con_signo < 0 else "expense"
        conflict_target = (
            "(user_id, source, external_ref) "
            "WHERE source IS NOT NULL AND external_ref IS NOT NULL"
            if external_ref else "(user_id, source, source_ref)"
        )
        await cur.execute(
            f"""INSERT INTO fincheck.transactions
                         (user_id, category_id, occurred_on, description, amount, currency,
                          direction, source, source_ref, external_ref, shared_type, shared_value, shared_with_user_id, card_id,
                          payment_rail, es_compra_cuotas, posted_on)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT {conflict_target} DO UPDATE SET
                          source_ref = EXCLUDED.source_ref,
                          category_id = EXCLUDED.category_id, occurred_on = EXCLUDED.occurred_on,
                         description = EXCLUDED.description, amount = EXCLUDED.amount,
                         direction = EXCLUDED.direction, shared_type = EXCLUDED.shared_type,
                         shared_value = EXCLUDED.shared_value, shared_with_user_id = EXCLUDED.shared_with_user_id,
                         card_id = EXCLUDED.card_id,
                         payment_rail = COALESCE(EXCLUDED.payment_rail, fincheck.transactions.payment_rail),
                         es_compra_cuotas = EXCLUDED.es_compra_cuotas,
                         posted_on = COALESCE(EXCLUDED.posted_on, fincheck.transactions.posted_on),
                         {"deleted_at = NULL," if revivir_papelera else ""}
                         updated_at = now()
                       RETURNING id, (xmax = 0) AS inserted""",
                    (user_id, category_id, occurred_on, description, amount, currency,
                     direction, source, source_ref, external_ref,
                     shared_type, shared_value, shared_with_user_id, card_id, payment_rail,
                     es_compra_cuotas, posted_on),
                )
        fila = await cur.fetchone()
        return ResultadoUpsertTransaccion(transaction_id=str(fila["id"]), insertado=bool(fila["inserted"]))

    async def upsert_plan_cuotas(
        self, *, user_id: str, transaction_id: str, installment_number: int,
        installment_count: int, amount: float, due_period: date,
    ) -> int:
        """Materializa desde la cuota actual hasta el final, idempotente."""
        if installment_count <= 1:
            return 0
        if not 1 <= installment_number <= installment_count:
            raise ValueError("Número de cuota fuera de rango.")
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                return await self._upsert_plan_cuotas_con_cursor(
                    cur, user_id=user_id, transaction_id=transaction_id,
                    installment_number=installment_number,
                    installment_count=installment_count, amount=amount,
                    due_period=due_period,
                )

    @staticmethod
    async def _upsert_plan_cuotas_con_cursor(
        cur, *, user_id: str, transaction_id: str, installment_number: int,
        installment_count: int, amount: float, due_period: date,
    ) -> int:
        if installment_count <= 1:
            return 0
        if not 1 <= installment_number <= installment_count:
            raise ValueError("Numero de cuota fuera de rango.")
        filas = []
        periodo = due_period.replace(day=1)
        for numero in range(installment_number, installment_count + 1):
            filas.append((numero, periodo))
            periodo = (date(periodo.year + 1, 1, 1) if periodo.month == 12
                       else date(periodo.year, periodo.month + 1, 1))
        for numero, vencimiento in filas:
            await cur.execute(
                        """INSERT INTO fincheck.transaction_installments
                               (user_id, transaction_id, installment_number,
                                installment_count, amount, due_period)
                           VALUES (%s, %s, %s, %s, %s, %s)
                           ON CONFLICT (transaction_id, installment_number) DO UPDATE SET
                               installment_count = EXCLUDED.installment_count,
                               amount = EXCLUDED.amount, due_period = EXCLUDED.due_period""",
                (user_id, transaction_id, numero, installment_count, amount, vencimiento),
            )
        return len(filas)

    async def reemplazar_plan_cuotas(
        self, *, user_id: str, transaction_id: str, es_compra_cuotas: bool,
        installment_number: Optional[int] = None, installment_count: Optional[int] = None,
        amount: Optional[float] = None, due_period: Optional[date] = None,
    ) -> int:
        """A diferencia de upsert_plan_cuotas (usado por el import de PDF,
        donde cada llamada trae siempre el mismo dato del parser), esta es
        la única vía de aceptar_movimiento (9-sep-26, decisión explícita de
        cuotas al aceptar) -- acá SÍ puede haber un reintento con una
        decisión DISTINTA a la de un intento anterior (ej. la transacción
        quedó confirmada pero el plan de cuotas falló, y quien reintenta
        corrige 1/12 a 1/6, o pasa de "es cuotas" a "no es cuotas"). Un
        upsert por-cuota nunca borra filas sobrantes de un intento previo
        (ON CONFLICT solo pisa la cuota que vuelve a mandarse) -- por eso
        acá primero se borra TODO el plan existente de esa transacción y
        recién después se recrea desde cero si corresponde, atómico.

        installment_number/installment_count ausentes con es_compra_cuotas=
        true (10-sep-26, migración 0053, pedido de Martin: "el toggle
        debería ser solo Sí/No"): estado nuevo, "confirmado que es cuota,
        números todavía pendientes de la fuente real" (mail/PDF) -- se borra
        cualquier plan viejo igual y se devuelve 0 sin crear nada, en vez de
        romper contra el `installment_count <= 1` de
        _upsert_plan_cuotas_con_cursor (que no tolera None). Un solo campo
        presente es un estado contradictorio que no debería llegar acá si
        MovimientoAceptar validó bien (ver schemas.py) -- de todos modos se
        rechaza acá también, defensa en profundidad para cualquier otro
        caller."""
        if es_compra_cuotas and (installment_number is None) != (installment_count is None):
            raise ValueError(
                "installment_number e installment_count deben venir juntos o ninguno.")
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                return await self._reemplazar_plan_cuotas_con_cursor(
                    cur, user_id=user_id, transaction_id=transaction_id,
                    es_compra_cuotas=es_compra_cuotas,
                    installment_number=installment_number,
                    installment_count=installment_count, amount=amount,
                    due_period=due_period,
                )

    @classmethod
    async def _reemplazar_plan_cuotas_con_cursor(
        cls, cur, *, user_id: str, transaction_id: str, es_compra_cuotas: bool,
        installment_number: Optional[int] = None, installment_count: Optional[int] = None,
        amount: Optional[float] = None, due_period: Optional[date] = None,
    ) -> int:
        """Cuerpo de reemplazar_plan_cuotas, extraído para poder correr
        dentro de la misma transacción que el upsert principal (ver
        upsert_transaccion_con_resultado -- reemplazo_plan_cuotas)."""
        await cur.execute(
            "DELETE FROM fincheck.transaction_installments WHERE transaction_id = %s",
            (transaction_id,),
        )
        if not es_compra_cuotas or installment_number is None or installment_count is None:
            return 0
        return await cls._upsert_plan_cuotas_con_cursor(
            cur, user_id=user_id, transaction_id=transaction_id,
            installment_number=installment_number,
            installment_count=installment_count, amount=amount,
            due_period=due_period,
        )

    async def resolver_card_alias(
        self, user_id: str, alias: str, bank: Optional[str] = None,
    ) -> Optional[str]:
        """id de fincheck.cards resuelto por un alias aprendido. `bank=None`
        consulta el alias genérico; sin fila activa devuelve None.

        Fallback (14-sep-26, auditoría cruzada): si ningún alias aprendido
        matchea, prueba un match directo texto=network contra las tarjetas
        propias del usuario -- una tarjeta de red "AMEX" ya resuelve sola
        apenas existe en fincheck.cards, sin depender de que alguien haya
        tageado antes esa red exacta. Evita repetir el patrón ya prohibido
        de diccionarios hardcodeados por red en el código de la app (ver
        card_aliases: "el tageo enseña el alias genérico sin un seed
        separado") -- acá no hace falta ni eso, con que la red ya exista
        alcanza."""
        alias_normalized = (alias or "").strip().lower()
        if not alias_normalized:
            return None
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT c.id
                       FROM fincheck.card_aliases ca
                       JOIN fincheck.cards c
                         ON c.user_id = %s AND c.network = ca.network
                        AND c.archived_at IS NULL
                       WHERE ca.alias_normalized = %s
                         AND (ca.bank IS NOT DISTINCT FROM %s OR ca.bank IS NULL)
                         AND ca.active
                       ORDER BY ca.bank IS NULL
                       LIMIT 1""",
                    (user_id, alias_normalized, bank),
                )
                fila = await cur.fetchone()
                if fila:
                    return str(fila["id"])
                await cur.execute(
                    """SELECT id FROM fincheck.cards
                       WHERE user_id = %s AND archived_at IS NULL
                         AND upper(network) = upper(%s)
                       LIMIT 1""",
                    (user_id, alias_normalized),
                )
                fila = await cur.fetchone()
                return str(fila["id"]) if fila else None

    async def listar_tarjetas(self, user_id: str) -> list[dict[str, Any]]:
        """Tarjetas propias activas, con la etiqueta mostrada ya resuelta
        (nickname si lo personalizó, si no issuer+network armado acá mismo
        -- mismo criterio en todo lugar que muestra una tarjeta, ver
        `_ETIQUETA_TARJETA_SQL`)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    f"""SELECT id, issuer, network, last4, nickname,
                               {etiqueta_tarjeta_sql()} AS etiqueta
                        FROM fincheck.cards
                        WHERE user_id = %s AND archived_at IS NULL
                        ORDER BY network, issuer""",
                    (user_id,),
                )
                return [dict(fila) for fila in await cur.fetchall()]

    async def renombrar_tarjeta(self, user_id: str, card_id: str, nickname: Optional[str]) -> bool:
        """`nickname=None` o vacío vuelve a la etiqueta automática
        (issuer+network). `WHERE user_id = %s` alcanza para la ownership --
        RLS igual lo exigiría, pero así el caller sabe de una si la tarjeta
        no era suya (False) sin depender del mensaje de error de RLS."""
        valor = (nickname or "").strip() or None
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    "UPDATE fincheck.cards SET nickname = %s WHERE id = %s AND user_id = %s",
                    (valor, card_id, user_id),
                )
                return cur.rowcount == 1

    async def upsert_regla_categoria(
        self, *, user_id: str, pattern: str, category_id: str, times_used: int = 0,
    ) -> str:
        """Upsert por (user_id, pattern) -- clave natural de DICCIONARIO BOT
        (la palabra ya es única por usuario en Sheets), a diferencia de
        transactions no hace falta un source_ref inventado. category_id es
        NOT NULL en destino: el caller (personal_data_mirror) es responsable
        de no llamar esto si no pudo resolver una categoría."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.merchant_category_rules
                         (user_id, pattern, category_id, times_used)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (user_id, pattern) DO UPDATE SET
                         category_id = EXCLUDED.category_id, times_used = EXCLUDED.times_used,
                         updated_at = now()
                       RETURNING id""",
                    (user_id, pattern, category_id, times_used),
                )
                fila = await cur.fetchone()
                return str(fila["id"])

    async def listar_reglas_categoria(self, user_id: str) -> list[dict[str, Any]]:
        """Lista el diccionario activo con la metadata que expone la webapp."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT r.pattern, c.name AS category, r.created_at, r.times_used
                       FROM fincheck.merchant_category_rules r
                       JOIN fincheck.categories c ON c.id = r.category_id
                       WHERE r.user_id = %s AND r.deleted_at IS NULL
                       ORDER BY lower(r.pattern), r.pattern""",
                    (user_id,),
                )
                return [dict(fila) for fila in await cur.fetchall()]

    async def marcar_papelera_regla(self, user_id: str, pattern: str) -> bool:
        """Marca una regla activa; False si no existe o ya estaba borrada."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.merchant_category_rules SET deleted_at = now(), updated_at = now()
                       WHERE user_id = %s AND pattern = %s AND deleted_at IS NULL""",
                    (user_id, pattern),
                )
                return cur.rowcount > 0

    async def actualizar_categoria_regla(
        self, *, user_id: str, pattern: str, category_id: str,
    ) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.merchant_category_rules
                       SET category_id = %s, updated_at = now()
                       WHERE user_id = %s AND pattern = %s AND deleted_at IS NULL""",
                    (category_id, user_id, pattern),
                )
                return cur.rowcount > 0

    async def agregar_regla_categoria(
        self, *, user_id: str, pattern: str, category_id: str,
    ) -> str:
        """Alta idempotente: reaprender restaura y conserva times_used."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.merchant_category_rules
                         (user_id, pattern, category_id, times_used)
                       VALUES (%s, %s, %s, 0)
                       ON CONFLICT (user_id, pattern) DO UPDATE SET
                         category_id = EXCLUDED.category_id, deleted_at = NULL,
                         updated_at = now()
                       RETURNING id""",
                    (user_id, pattern, category_id),
                )
                fila = await cur.fetchone()
                return str(fila["id"])

    async def incrementar_contadores_reglas(self, user_id: str, contadores: dict[str, int]) -> None:
        """Incrementa todo el batch o nada; una regla ausente hace rollback."""
        if not contadores:
            return
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                for pattern, incremento in contadores.items():
                    await cur.execute(
                        """UPDATE fincheck.merchant_category_rules
                           SET times_used = times_used + %s, updated_at = now()
                           WHERE user_id = %s AND pattern = %s AND deleted_at IS NULL""",
                        (int(incremento), user_id, pattern),
                    )
                    if cur.rowcount != 1:
                        raise ValueError(f"La regla activa '{pattern}' no existe en Postgres.")

    async def restaurar_regla(self, user_id: str, pattern: str) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.merchant_category_rules SET deleted_at = NULL, updated_at = now()
                       WHERE user_id = %s AND pattern = %s AND deleted_at IS NOT NULL""",
                    (user_id, pattern),
                )
                return cur.rowcount > 0

    async def agregar_categoria_propia(self, user_id: str, nombre: str) -> None:
        """Idempotente por (user_id, lower(name)) -- mismo criterio
        case-insensitive que resolver_categoria/listar_categorias de acá
        abajo (migración 0049, 7-sep-26: antes el ON CONFLICT apuntaba al
        índice exacto categories_user_id_name_uq, que no cubre el índice
        case-insensitive categories_user_name_uq -- agregar "mascotas"
        cuando ya existía "Mascotas" no lo atrapaba el ON CONFLICT pero SÍ
        violaba el índice case-insensitive, tirando un UniqueViolation sin
        manejar en vez del no-op que el código asumía). `is_base=false`
        siempre -- las 18 base viven con user_id NULL, insertadas por la
        migración de fundación, nunca acá."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """INSERT INTO fincheck.categories (user_id, name, is_base)
                       VALUES (%s, %s, false)
                       ON CONFLICT (user_id, lower(name)) WHERE user_id IS NOT NULL
                       DO UPDATE SET archived_at = NULL, name = EXCLUDED.name""",
                    (user_id, nombre),
                )

    async def renombrar_categoria_propia(
        self, user_id: str, categoria_actual: str, categoria_nueva: str,
    ) -> bool:
        actual = str(categoria_actual or "").strip()
        nueva = str(categoria_nueva or "").strip()
        if not actual or not nueva:
            raise ValueError("Los nombres de categoría no pueden estar vacíos.")
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """SELECT id FROM fincheck.categories
                       WHERE user_id = %s AND lower(name) = lower(%s)
                         AND is_base = false AND archived_at IS NULL""",
                    (user_id, actual),
                )
                if not await cur.fetchone():
                    await cur.execute(
                        """SELECT 1 FROM fincheck.categories
                           WHERE user_id IS NULL AND lower(name) = lower(%s)
                             AND is_base = true AND archived_at IS NULL""",
                        (actual,),
                    )
                    if await cur.fetchone():
                        raise CategoriaBaseError("Las categorías base no se pueden renombrar.")
                    return False
                try:
                    await cur.execute(
                        """UPDATE fincheck.categories SET name = %s
                           WHERE user_id = %s AND lower(name) = lower(%s)
                             AND is_base = false AND archived_at IS NULL""",
                        (nueva, user_id, actual),
                    )
                except UniqueViolation as exc:
                    raise CategoriaDuplicadaError(
                        f"Ya existe una categoría propia '{nueva}'."
                    ) from exc
                renombrada = cur.rowcount == 1
                if renombrada:
                    # El ledger compartido guarda la categoría como texto, no
                    # como id: sin esto los gastos/recurrencias compartidos
                    # quedaban con el nombre viejo (Rocky->Mascotas, 7-oct-26).
                    # Solo las filas que creó este usuario; no cambia montos.
                    for tabla in ("shared_expenses", "shared_recurrences"):
                        await cur.execute(
                            f"""UPDATE fincheck.{tabla} SET category = %s
                                WHERE created_by = %s AND lower(category) = lower(%s)""",
                            (nueva, user_id, actual),
                        )
                    # Sugerencias de movimientos detectados aún pendientes: si
                    # conservan el nombre viejo, aceptarlas recrea la categoría
                    # renombrada (auditoría 8-oct-26).
                    await cur.execute(
                        """UPDATE fincheck.detected_movements SET suggested_category = %s
                           WHERE user_id = %s AND lower(suggested_category) = lower(%s)""",
                        (nueva, user_id, actual),
                    )
                return renombrada

    async def archivar_categoria_propia(self, user_id: str, categoria: str) -> bool:
        nombre = str(categoria or "").strip()
        if not nombre:
            raise ValueError("La categoría no puede estar vacía.")
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.categories SET archived_at = now()
                       WHERE user_id = %s AND lower(name) = lower(%s)
                         AND is_base = false AND archived_at IS NULL""",
                    (user_id, nombre),
                )
                if cur.rowcount == 1:
                    return True
                await cur.execute(
                    """SELECT 1 FROM fincheck.categories
                       WHERE user_id IS NULL AND lower(name) = lower(%s)
                         AND is_base = true AND archived_at IS NULL""",
                    (nombre,),
                )
                if await cur.fetchone():
                    raise CategoriaBaseError("Las categorías base no se pueden archivar.")
                return False

    async def marcar_papelera_transaccion(self, user_id: str, source: str, source_ref: str) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.transactions SET deleted_at = now(), updated_at = now()
                       WHERE user_id = %s AND source = %s AND source_ref = %s AND deleted_at IS NULL""",
                    (user_id, source, source_ref),
                )
                return cur.rowcount > 0

    async def marcar_papelera_transaccion_por_id(
        self, user_id: str, transaction_id: str, *, reemplazada_por: Optional[str] = None,
    ) -> bool:
        """Igual que marcar_papelera_transaccion, pero por id -- lo usa
        _resolver_contra_mails_bna (pdf_estado_cuenta.py) para mandar a la
        papelera la transacción de mail que acaba de matchear, una vez que
        ya escribió su equivalente de PDF en GASTOS TC (bug real, 4-sep-26:
        el match nunca la sacaba de encima, quedaban las dos -- duplicado
        real, ej. FEDERACION PATRONAL)."""
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                # reemplazada_por (11-dic-26, migración 0072): la copia del mail
                # queda apuntando al consumo del resumen que la reemplazó -- la
                # Papelera ya no la muestra y no hace falta adivinar el par.
                await cur.execute(
                    # El vínculo solo apunta a un consumo activo del mismo
                    # usuario (Codex); si no, la fila igual va a la papelera.
                    """WITH r AS (
                           SELECT p.id FROM fincheck.transactions p
                           WHERE p.id = %s::uuid AND p.user_id = %s AND p.deleted_at IS NULL)
                       UPDATE fincheck.transactions SET deleted_at = now(), updated_at = now(),
                              replaced_by_transaction_id = (SELECT id FROM r),
                              replaced_reason = CASE WHEN EXISTS (SELECT 1 FROM r) THEN 'resumen_pdf' END,
                              replaced_at = CASE WHEN EXISTS (SELECT 1 FROM r) THEN now() END
                       WHERE user_id = %s AND id = %s AND deleted_at IS NULL""",
                    (reemplazada_por, user_id, user_id, transaction_id),
                )
                return cur.rowcount > 0

    async def restaurar_transaccion(self, user_id: str, source: str, source_ref: str) -> bool:
        await self._ensure_open()
        async with self._pool.connection() as conn, conn.transaction():
            async with conn.cursor() as cur:
                await cur.execute("SELECT fincheck.set_request_context(%s, false)", (user_id,))
                await cur.execute(
                    """UPDATE fincheck.transactions SET deleted_at = NULL, updated_at = now()
                       WHERE user_id = %s AND source = %s AND source_ref = %s AND deleted_at IS NOT NULL
                         AND replaced_by_transaction_id IS NULL""",
                    (user_id, source, source_ref),
                )
                return cur.rowcount > 0

    # Nota: fincheck.proyeccion_overrides (la tabla de "adelantos" manuales)
    # ya no tiene lectores ni escritores acá -- ProyeccionStore.calcular_
    # proyeccion (services/proyeccion_db.py) usa directo el monto real de
    # fincheck.transactions en vez de un override manual (2-sep-26, decisión
    # de Martin). La tabla, ya vacía, se borró el 4-dic-26 (migración 0070).
