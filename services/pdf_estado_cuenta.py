# services/pdf_estado_cuenta.py
"""Importador de resúmenes de tarjeta subidos como PDF desde la webapp --
mismo "medio trabajo" que mp_watcher_webapp.py/gmail_watcher_webapp.py
para los consumos (quedan PENDIENTE en MOVIMIENTOS DETECTADOS y la webapp
los resuelve en Registros: categoría + mes al aceptar), PERO subir o
reprocesar un PDF NO es un staging inocuo: además escribe datos
financieros reales. Efectos persistentes por formato:
- Santander (Visa/Amex): bruto del mes (`actualizar_bruto_tarjeta`,
  reemplaza el valor previo del período), vencimiento/cierre en
  `card_statements`, consumos PENDIENTE.
- BNA Visa/Mastercard: lo mismo, más resolución DIRECTA a `transactions`
  (GASTOS TC) de los consumos ya resueltos por mail (Fase 5) o
  continuación de una cuota trackeada (Fase 6), sin pasar por Registros;
  más filas lump-sum de adicionales reconocidos por `card_signatures`.
- Mercado Pago: bruto ("Tarjeta MP", del que /pagos calcula la obligación)
  y vencimiento en `card_statements`, ambos con el año inferido por
  `_inferir_anio_cercano`; reconcilia el plan de cuotas
  (`_reconciliar_cuotas_mp`); consumos PENDIENTE.
Todas las escrituras de consumo son idempotentes por identidad exacta
(`external_ref`); las de bruto/vencimiento reemplazan por período.

Cubre 4 formatos, cada uno con su propio parser puro en finance/ (esta
capa sólo orquesta: extrae texto, arma el detalle/id/fecha por tipo,
clasifica y registra):
- Santander (Visa/Amex de Daniela) -- finance/santander_pdf_parser.py
- Visa del Banco Nación (Martin) -- finance/bna_visa_pdf_parser.py
- Mastercard del Banco Nación (Martin) -- finance/bna_master_pdf_parser.py
- Mercado Pago (Martin) -- finance/mp_pdf_parser.py

Extracción de texto con `pypdf` (ya era dependencia del proyecto --
requirements.txt la traía sin usarla en ningún lado, no hizo falta sumar
pdfplumber ni ninguna otra).

A diferencia de mp_watcher_webapp.py/gmail_watcher_webapp.py, acá no hay
"vistos" -- cada subida es una acción puntual del usuario, no un polling
recurrente. `registrar_movimiento_detectado` conserva el upsert por id y,
antes de crear un pendiente, `_clasificar_y_registrar` también verifica si
esa identidad exacta ya existe como transacción activa de GASTOS TC. Esto
es necesario para las resoluciones directas de Fase 5/6, que nunca tuvieron
una fila RESUELTO en detected_movements.

⚠️ Alcance acotado, revisado 23/24-ago-26 (era más estricto hasta acá: ver
git log si hace falta el criterio original de ago-4). El primer mes real
de uso mostró que dejar el cierre 100% manual/conversacional no
funcionaba en la práctica -- nadie corría la skill vieja aparte, así que
CARGAS MANUALES/GASTOS TC quedaban desactualizados y `pagos.py` (deuda
real) también. Fase 1 (23-ago-26): al ACEPTAR un consumo detectado por
PDF en Registros, va directo a `GASTOS TC` (no a GASTOS BOT/MAILS_*, ver
webapp/backend/main.py::aceptar_movimiento) -- y al procesar un PDF de
Visa/Mastercard del BNA, el SALDO ACTUAL completo (titular+adicionales)
se escribe solo en `CARGAS MANUALES` (ver `_actualizar_bruto_cargas_
manuales` abajo). Fase 2, familia en lump-sum (24-ago-26): los bloques
de adicionales ahora se cargan solos en GASTOS TC como una fila lump por
cada uno reconocido. Ago-26 (rediseño): el reconocimiento (propia vs.
adicional, y de quién) ya NO usa diccionarios hardcodeados en
`finance/constants.py` -- sale de `fincheck.card_signatures`
(services/shared_ledger_db.py::SharedLedgerStore, dato tageado por el
usuario, mismo `fincheck.users` que ya usa "Compartido"). Un identificador
sin tagear todavía NO se inventa: se reporta en `pendientes_clasificar`
del resultado para que la webapp le pregunte al usuario una vez. Fase 2,
cruce de compartidos (24-ago-26, Paso 5bis de la skill vieja) -- RETIRADO
8-sep-26 (A2, desligar Sheets): `SheetsService.buscar_compartido_mail_bna`
solo alimentaba la columna H (Compartido) de la copia en Sheets de GASTOS
TC, nunca la deuda real (`fincheck.shared_expenses`, que sale siempre de
`body.compartido_con` en aceptar_movimiento) -- al retirar esa columna
junto con el resto del espejo, el cruce quedó sin ningún consumidor.
Deliberadamente
NUNCA se neteta el impuesto en USD del bruto (pedido explícito de
Martin, 24-ago-26: "a veces corresponde", restarlo mal genera deuda real
con el banco) -- el bruto que va a CARGAS MANUALES siempre es el SALDO
ACTUAL completo del PDF, sin ajustar. Desde el corte D1 (9-sep-26),
RESUMEN/CATEGORÍAS se calculan desde Postgres y CUOTAS desde
`transaction_installments`: el import ya no crea columnas ni filas en
esas hojas legacy. Los planes se persisten al resolver/aceptar la
transacción, cuando ya existe una categoría y una transacción propietaria;
el mero parseo no crea una estructura financiera paralela. MP también
escribe bruto y vencimiento (ver `procesar_pdf_mp`): su PDF no imprime el
año, así que se infiere con `_inferir_anio_cercano` (el año más cercano al
momento de procesar, no el calendario actual); no aplica familia
lump-sum.
Fase 3, vencimientos (24-ago-26, Paso 6 de la skill): al procesar un PDF
se hace upsert de fecha+monto en `fincheck.card_statements` (ver
`_actualizar_vencimiento` y `ResumenStore.upsert_vencimiento`) -- la
fecha sale de un patrón propio por tipo de tarjeta (`detectar_
vencimiento` en cada parser, formato distinto entre Visa y Mastercard,
verificado contra resúmenes reales), nunca se inventa; sin match no
escribe nada. El monto es el mismo SALDO ACTUAL que va a CARGAS
MANUALES. Fase 5, resolución contra MAILS_BNA (24-ago-26,
pedido explícito de Martin: "que matchee con todo lo que ya tiene el
sistema... el resumen definitivo es el que subo en pdf"): cierra un
hueco real -- un consumo ya cargado por mail durante el mes (MAILS_BNA,
categoría+compartido ya resueltos ahí) nunca llegaba a GASTOS TC, solo
se descartaba del pendiente (ver `existe_movimiento_por_monto_fecha`,
Fase original de este módulo). Ahora, ANTES de dejar cada consumo del
titular como PENDIENTE, `_resolver_contra_mails_bna` intenta un match
único contra MAILS_BNA por comercio+monto+mes+cuotas(+tarjeta si
aplica, ver SheetsService.buscar_resuelto_mail_bna) -- match único
escribe directo en GASTOS TC con la categoría/compartido ya resueltos,
sin pasar por Registros; match ambiguo, sin match, o categoría vacía en
el candidato: sigue el flujo normal (clasificar + pendiente), "no
inventar datos". `guardar_gasto_tc_postgres` es idempotente por
(user_id, source, external_ref) -- reprocesar el mismo PDF nunca duplica
esta escritura."""
import asyncio
import hashlib
import logging
import re
from datetime import date
from typing import Optional

import pypdf


def _inferir_anio_cercano(dia: int, mes: int, ahora: date) -> int:
    """Año más cercano a `ahora` para un día/mes sin año explícito (MP no
    imprime el año en ningún lado del PDF, ver finance/mp_pdf_parser.py).
    Prueba año-2 a año+2 de `ahora` (el rango, no solo ±1, para que un 29
    de febrero siempre tenga algún año bisiesto candidato) y se queda con
    el que arma la fecha más cercana en días -- así un vencimiento o
    consumo de enero, procesado en diciembre, cae en el año que viene y
    no en el actual (bug real, 1-sep-26: pisaba en silencio la carga
    manual "Tarjeta MP" de un año atrás, ver docstring de procesar_pdf_mp)."""
    candidatos = []
    for delta in (-2, -1, 0, 1, 2):
        try:
            candidatos.append(date(ahora.year + delta, mes, dia))
        except ValueError:
            continue
    return min(candidatos, key=lambda d: abs((d - ahora).days)).year


def _fecha_pdf_iso(valor: Optional[dict]) -> Optional[str]:
    """Serializa una fecha detectada sin inventar componentes faltantes."""
    if not valor:
        return None
    try:
        anio = int(valor["anio"])
        if anio < 100:
            anio += 2000
        return date(anio, int(valor["mes"]), int(valor["dia"])).isoformat()
    except (KeyError, TypeError, ValueError):
        return None

from finance import santander_pdf_parser as _santander_v1
from finance import santander_pdf_parser_v2 as _santander_v2
from services.gmail_watcher import mes_imputado_bna
from services.personal_data_mirror import (
    guardar_continuacion_cuota_postgres,
    guardar_gasto_tc_postgres,
)


class PdfImportContext:
    """Contexto Postgres-only que necesita el motor de importación.

    Conserva la interfaz mínima que históricamente aportaba ``SheetsService``
    sin construir un spreadsheet ni ejecutar lecturas/escrituras de Google
    Sheets. Los dobles de los tests y callers legacy pueden seguir pasando un
    objeto compatible directamente a ``procesar_pdf_resumen``.
    """

    _lock_import_pdf = asyncio.Lock()

    def __init__(self, database_url: str, user_id: str):
        if not database_url or not user_id:
            raise RuntimeError("El import PDF requiere DATABASE_URL y un user_id explícito.")
        self._database_url = database_url
        self._detected_movements_user_id = user_id

    @staticmethod
    def limpiar_numero(texto):
        from finance.utils import limpiar_numero
        return limpiar_numero(texto)

    @staticmethod
    def mes_a_serial(mes_str):
        from finance.utils import mes_a_serial
        return mes_a_serial(mes_str)

    async def cargar_diccionario_bot(self):
        from services.personal_data_mirror import cargar_diccionario_bot
        return await cargar_diccionario_bot(self._detected_movements_user_id)

    async def registrar_movimiento_detectado(self, fuente, id_mov, tipo, detalle, monto, **kwargs):
        from services.detected_movements_db import DetectedMovementsStore
        store = DetectedMovementsStore(self._database_url)
        try:
            return await store.registrar(
                user_id=self._detected_movements_user_id, fuente=fuente,
                external_id=str(id_mov), tipo=tipo, detalle=detalle,
                monto=self.limpiar_numero(str(monto)), **kwargs)
        finally:
            await store.close()

    async def actualizar_estado_movimiento(
        self, id_mov, nuevo_estado: str, ledger_pendiente: Optional[dict] = None,
    ) -> bool:
        from services.detected_movements_db import DetectedMovementsStore
        store = DetectedMovementsStore(self._database_url)
        try:
            return await store.actualizar_estado(
                self._detected_movements_user_id, str(id_mov), nuevo_estado,
                ledger_pendiente)
        finally:
            await store.close()

    async def existe_movimiento_por_monto_fecha(self, monto, fecha_real, comercio=""):
        from services.detected_movements_db import DetectedMovementsStore
        store = DetectedMovementsStore(self._database_url)
        try:
            return await store.existe_monto_fecha(
                self._detected_movements_user_id, self.limpiar_numero(str(monto)),
                fecha_real, comercio)
        finally:
            await store.close()

    async def existe_en_gastos_bot(self, monto, comercio, periodo: Optional[date] = None):
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.existe_gasto_por_monto_comercio(
                self._detected_movements_user_id,
                self.limpiar_numero(str(monto)), comercio, periodo=periodo)
        finally:
            await store.close()

    async def existen_en_gastos_bot(self, consumos):
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            normalizados = [{
                "occurred_on": c.get("periodo") or c.get("occurred_on") or date(
                    2000 + c["anio"], c["mes"], c["dia"]),
                "monto": self.limpiar_numero(str(c["monto_texto"])),
                "comercio": c.get("comercio") or "",
            } for c in consumos]
            return await store.existen_gastos_por_monto_comercio(
                self._detected_movements_user_id, normalizados)
        finally:
            await store.close()

    async def buscar_categoria_cuota_historica(self, tarjeta, nro_op, **kwargs):
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.buscar_categoria_cuota_historica(
                self._detected_movements_user_id, tarjeta, nro_op, **kwargs)
        finally:
            await store.close()

    async def es_cuota_congelada(self, tarjeta, **kwargs):
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.es_cuota_congelada(
                self._detected_movements_user_id, tarjeta, **kwargs)
        finally:
            await store.close()

    async def existe_instalment_cubierto(self, tarjeta, **kwargs):
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.existe_instalment_cubierto(
                self._detected_movements_user_id, tarjeta, **kwargs)
        finally:
            await store.close()

    async def filas_por_external_ref(self, external_refs: list[str]) -> dict:
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.filas_por_external_ref(
                self._detected_movements_user_id, "gastos_tc", external_refs)
        finally:
            await store.close()

    async def external_refs_transacciones_existentes(self, external_refs: list[str]) -> set[str]:
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.external_refs_transacciones_existentes(
                self._detected_movements_user_id, "gastos_tc", external_refs)
        finally:
            await store.close()

    async def actualizar_bruto_tarjeta(self, tarjeta, monto, mes_anio):
        from services.manual_charges_db import ManualChargesStore
        store = ManualChargesStore(self._database_url)
        try:
            await store.upsert_reemplazar(
                user_id=self._detected_movements_user_id,
                concept=tarjeta.lower(), period=mes_anio,
                amount=float(monto), confirmed=True)
        finally:
            await store.close()

    async def upsert_vencimiento(self, tarjeta, dia, mes, anio, monto, descripcion, *,
                                 cierre=None, proximo_cierre=None, proximo_vencimiento=None):
        from services.resumen_db import ResumenStore
        redes = (["MASTER", "MASTERCARD", "MC"]
                 if tarjeta.upper() in {"MASTER", "MASTERCARD", "MC"} else [tarjeta])

        def _fecha(f):
            return date(2000 + f["anio"], f["mes"], f["dia"]) if f else None

        store = ResumenStore(self._database_url)
        try:
            await store.upsert_vencimiento(
                self._detected_movements_user_id, redes, date(2000 + anio, mes, dia),
                self.limpiar_numero(str(monto)), descripcion, _fecha(cierre),
                next_closing_date=_fecha(proximo_cierre),
                next_due_date=_fecha(proximo_vencimiento))
        finally:
            await store.close()
from finance.utils import parse_fecha as _parse_fecha, MESES as _MESES

logger = logging.getLogger(__name__)

TOLERANCIA_RECONCILIACION = 10  # pesos -- absorbe el redondeo por línea (limpiar_numero redondea cada
# monto individualmente antes de sumar, mientras el total declarado por el PDF es un solo número ya
# redondeado -- verificado contra 3 PDFs reales, ago-4: la deriva típica es de ~1 peso cada 30-85 líneas)


def extraer_texto_pdf(contenido: bytes) -> str:
    """Concatena el texto de todas las páginas. Puede tirar si el PDF
    viene corrupto/protegido -- el caller decide cómo reportarlo."""
    import io
    lector = pypdf.PdfReader(io.BytesIO(contenido))
    return "\n".join(pagina.extract_text() or "" for pagina in lector.pages)


def _gastos_completos(consumos: list[dict], sheets_service) -> bool:
    """True si el PDF trajo al menos un consumo y CADA UNO tiene comercio
    (no vacío) e importe (>0) -- el chequeo que directamente hubiera
    frenado el bug real del 25-ago-26 (29 movimientos de Mastercard con
    comercio vacío y montos como 20/9/10, restos de campos mal
    delimitados por el layout nuevo del PDF)."""
    if not consumos:
        return False
    return all(
        c.get("comercio", "").strip() and sheets_service.limpiar_numero(c["monto_texto"]) > 0
        for c in consumos
    )


def campos_completos_master(texto: str, *, titular, resumen_nro, vencimiento, cierre,
                             saldo_actual_num, consumos, reconciliado, sheets_service) -> dict:
    """Checklist de completitud del PDF de Mastercard (pedido de Martin,
    25-ago-26): un resumen solo se considera "bien leído" si TODO esto se
    reconoció -- si falta cualquiera, el parser probablemente se comió
    algo en silencio (como pasó con el bug de arriba, que igual reconciliaba
    en apariencia porque el desbarajuste de campos por poco no descuadraba
    el total). Sin esto no hay ninguna señal para activar el fallback a
    Claude (Etapa 2, todavía no implementada) -- por ahora solo diagnóstico,
    expuesto en el resultado del import."""
    from finance.bna_master_pdf_parser import parsear_bloques_adicionales
    n_adicionales_texto = texto.count("TOTAL ADICIONAL")
    n_adicionales_parseados = len(parsear_bloques_adicionales(texto))
    return {
        "resumen_nro": bool(resumen_nro) and resumen_nro != "0",
        "titular": bool(titular),
        "adicionales": n_adicionales_texto == n_adicionales_parseados,
        "fecha_vencimiento": vencimiento is not None,
        "fecha_cierre": cierre is not None,
        "saldo_actual": saldo_actual_num is not None,
        "gastos": _gastos_completos(consumos, sheets_service),
        "reconciliado": bool(reconciliado),
    }


def campos_completos_visa(texto: str, *, titular, bloques_todos, resumen_nro, vencimiento, cierre,
                           saldo_actual_num, consumos, reconciliado, sheets_service) -> dict:
    """Mismo checklist que campos_completos_master (26-ago-26: ya incluye
    "fecha_cierre" y "N° de Resumen" -- verificados contra un PDF real de
    Visa Signature, ver finance/bna_visa_pdf_parser.py::detectar_cierre/
    detectar_resumen_nro). resumen_nro acá es puramente informativo para
    el checklist -- Visa arma el id de cada consumo con tarjeta+referencia,
    nunca con resumen_nro."""
    n_bloques_texto = texto.count("Total Consumos de")
    return {
        "resumen_nro": bool(resumen_nro) and resumen_nro != "0",
        "titular": bool(titular),
        "adicionales": n_bloques_texto == len(bloques_todos),
        "fecha_vencimiento": vencimiento is not None,
        "fecha_cierre": cierre is not None,
        "saldo_actual": saldo_actual_num is not None,
        "gastos": _gastos_completos(consumos, sheets_service),
        "reconciliado": bool(reconciliado),
    }


# Etapa 2 del checklist de completitud (25-ago-26, ver
# feature_checklist_completitud_pdf en memoria): cuando un campo de HEADER
# no se reconoció con los regex conocidos, se le pide a Claude que lo
# extraiga y proponga un regex nuevo -- verificado antes de confiar en él
# (ver _resolver_campo_faltante). Deliberadamente NO cubre "gastos" ni
# "adicionales" (listas de varios registros, no un solo valor): un regex
# mal generalizado ahí puede perder o inventar un gasto en silencio, un
# riesgo que no vale la pena para un campo de header -- si esos dos fallan,
# se sigue sin registrar nada (mismo criterio "no inventar datos" de
# siempre) y queda para revisión manual, como cualquier PDF roto hasta hoy.
CAMPOS_APRENDIBLES_MASTER = {
    "resumen_nro": {
        "grupos": ["nro"],
        "instrucciones": (
            "El N° de Resumen (etiquetas como 'N° Resumen:' o similar) -- "
            "una secuencia de dígitos, sin puntos ni espacios."
        ),
    },
    "fecha_vencimiento": {
        "grupos": ["dia", "mes", "anio"],
        "instrucciones": (
            "La fecha de VENCIMIENTO ACTUAL de este resumen (cuándo hay que "
            "pagarlo) -- no la fecha de cierre, ni el vencimiento anterior o "
            "próximo. 'dia' y 'anio' van con 2 dígitos, 'mes' es el nombre "
            "corto tal cual aparece en el texto (ej 'ago', 'sep', 'Jul')."
        ),
    },
    "fecha_cierre": {
        "grupos": ["dia", "mes", "anio"],
        "instrucciones": (
            "La fecha de CIERRE de este resumen (a veces aparece como "
            "'Estado de cuenta al') -- la fecha hasta la cual se incluyen "
            "consumos en ESTE resumen, no el vencimiento ni el próximo "
            "cierre. Mismo formato que fecha_vencimiento."
        ),
    },
    "saldo_actual": {
        "grupos": ["monto"],
        "instrucciones": (
            "El SALDO ACTUAL total a pagar (incluye titular+adicionales+"
            "intereses/impuestos) -- no 'TOTAL TITULAR', que es solo la "
            "parte del titular."
        ),
    },
}


def _normalizar_valor_aprendido(campo: str, grupos_valor: dict):
    """Convierte los grupos de texto crudo que devuelve Claude a la MISMA
    forma que ya devuelven los detectar_* del parser (dict {dia,mes,anio}
    para fechas, string para resumen_nro/saldo_actual) -- así el resto del
    código no necesita bifurcar según de dónde salió el dato. None si el
    valor no se puede normalizar (nunca se inventa un campo a medias)."""
    from finance.bna_master_pdf_parser import _MESES_NUM
    if campo in ("fecha_vencimiento", "fecha_cierre"):
        if not grupos_valor.get("dia") or not grupos_valor.get("mes") or not grupos_valor.get("anio"):
            return None
        mes_num = _MESES_NUM.get(str(grupos_valor["mes"]).strip(".").lower()[:3])
        if not mes_num:
            return None
        try:
            return {"dia": int(grupos_valor["dia"]), "mes": mes_num, "anio": int(grupos_valor["anio"])}
        except (ValueError, TypeError):
            return None
    if campo == "resumen_nro":
        return str(grupos_valor.get("nro") or "").strip() or None
    if campo == "saldo_actual":
        return str(grupos_valor.get("monto") or "").strip() or None
    return None


async def _resolver_campo_faltante(*, campo: str, texto: str, banco: str,
                                    titular_user_id: Optional[str], card_signatures_store,
                                    claude_service, registro: dict):
    """Un campo de header que los regex conocidos no reconocieron. Primero
    prueba un patrón ya aprendido (Postgres, fincheck.pdf_line_patterns);
    si no hay o ya no matchea, le pide a Claude que lo extraiga Y proponga
    un regex nuevo. El regex propuesto se AUTOVALIDA corriéndolo contra el
    mismo texto y comparando que reproduzca EXACTAMENTE lo mismo que Claude
    dijo en "valor" -- nunca se confía ciego en un regex generado por IA
    (podría matchear otra cosa por casualidad). Solo si autovalida se
    guarda para la próxima vez. None si ningún camino funcionó -- nunca se
    inventa un valor."""
    if not titular_user_id or not card_signatures_store:
        return None
    grupos = registro["grupos"]

    patron_guardado = await card_signatures_store.resolver_patron_aprendido(titular_user_id, banco, campo)
    if patron_guardado:
        try:
            m = re.search(patron_guardado, texto, re.IGNORECASE)
        except re.error:
            m = None
        if m and all(m.groupdict().get(g) for g in grupos):
            valor = _normalizar_valor_aprendido(campo, m.groupdict())
            if valor:
                return valor
        logger.warning(
            f"pdf_estado_cuenta: el patrón aprendido para '{campo}' ({banco}) ya no matchea -- reintento con Claude")

    if not claude_service:
        return None
    try:
        respuesta = await claude_service.extraer_campo_pdf(texto, campo, grupos, registro["instrucciones"])
    except Exception as e:
        logger.error(f"pdf_estado_cuenta: Claude falló extrayendo '{campo}' ({banco}): {e}")
        return None
    if not respuesta:
        return None
    valor_crudo = respuesta.get("valor") or {}
    valor = _normalizar_valor_aprendido(campo, valor_crudo)
    if not valor:
        return None

    patron_propuesto = respuesta.get("regex")
    if patron_propuesto:
        try:
            m = re.search(patron_propuesto, texto, re.IGNORECASE)
        except re.error:
            m = None
        coincide = bool(m) and all(
            str(m.groupdict().get(g, "")).strip() == str(valor_crudo.get(g, "")).strip() for g in grupos)
        if coincide:
            await card_signatures_store.guardar_patron_aprendido(titular_user_id, banco, campo, patron_propuesto)
        else:
            logger.warning(
                f"pdf_estado_cuenta: Claude propuso un regex para '{campo}' ({banco}) que no se "
                f"autovalida, no lo guardo -- {patron_propuesto!r}")
    return valor


def _detalle_consumo(comercio: str, cuota_actual, cuotas, categoria) -> str:
    detalle = comercio
    if cuota_actual and cuotas:
        detalle += f" ({cuota_actual}/{cuotas})"
    if categoria:
        detalle += f" [{categoria}]"
    return detalle


def _es_plan_cuotas_estructurado(consumo: dict) -> bool:
    """True solo cuando el parser extrajo un N/M bancario coherente.

    El texto del comercio no participa de la decisión: un sufijo ``/18``
    puede ser parte del nombre de una suscripción o un identificador del
    comercio. Los parsers dejan ``cuota_actual``/``cuotas`` en ``None`` si
    el resumen no trae su marcador estructurado (por ejemplo ``Cuota N/M``
    en Visa BNA).
    """
    cuota_actual = consumo.get("cuota_actual")
    cuotas = consumo.get("cuotas")
    return (
        isinstance(cuota_actual, int)
        and not isinstance(cuota_actual, bool)
        and isinstance(cuotas, int)
        and not isinstance(cuotas, bool)
        and 1 <= cuota_actual <= cuotas
        and cuotas > 1
    )


async def _clasificar_y_registrar(
    consumos: list[dict], fuente: str, sheets_service, claude_service, diccionario_bot: dict,
    id_fn, fecha_fn=None, detalle_fn=None, cuota_siguiente_es_cargo_nuevo: bool = False,
) -> int:
    """Loop compartido por los 4 importadores: clasifica cada consumo
    (DICCIONARIO BOT + Claude, mismo mecanismo que MP/mails) y lo deja
    PENDIENTE en MOVIMIENTOS DETECTADOS. Devuelve cuántos se registraron
    (un error puntual de Sheets en una fila no aborta las demás).

    Antes de registrar, salta los consumos que YA existen por monto+fecha
    real (cualquier fuente/estado) -- pedido real de Martin (22-ago-26):
    la mayoría de lo que trae el resumen a fin de mes ya se cargó día a
    día al aceptar el aviso por mail/MP, y volver a dejarlo PENDIENTE
    duplicaba la revisión (68 pendientes en un mes real, la mayoría ya
    resueltos). Lo que NO matchea sigue cayendo PENDIENTE como siempre --
    típicamente porque no llegó el mail, no hay que perderlo. Filas
    aceptadas antes de que existiera la columna fecha_real (bug real
    "Edenor", 23-ago-26) matchean por monto+comercio en vez de fecha --
    ver el fallback en SheetsService.existe_movimiento_por_monto_fecha.

    También salta lo que YA está en GASTOS BOT (bug real "Merpago*1xcombo
    stackertri"/"Rappi", 24-ago-26: Martin los había cargado a mano en
    "Cargar gasto" antes de que llegara el resumen, y volvieron a quedar
    itemizados en GASTOS TC -- doble conteo real en RESUMEN). A diferencia
    del chequeo de arriba, acá SÍ es seguro saltear sin más: GASTOS BOT es
    un total oficial, no informativo -- ver SheetsService.existe_en_
    gastos_bot."""
    ids_por_consumo = [(c, id_fn(c)) for c in consumos]
    refs_resueltas: set[str] = set()
    metodo_refs = None
    if "external_refs_transacciones_existentes" in vars(sheets_service):
        metodo_refs = vars(sheets_service)["external_refs_transacciones_existentes"]
    elif hasattr(type(sheets_service), "external_refs_transacciones_existentes"):
        metodo_refs = getattr(sheets_service, "external_refs_transacciones_existentes")
    if callable(metodo_refs):
        try:
            refs_resueltas = set(await metodo_refs([id_mov for _, id_mov in ids_por_consumo]))
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude chequear identidades resueltas del PDF: {e}")

    async def procesar_consumo(c: dict, id_mov: str) -> int:
        # Reprocesar el mismo resumen puede volver a recorrer una linea que
        # antes se resolvio directo en GASTOS TC (Fase 5/6) y por eso nunca
        # tuvo una fila RESUELTO en detected_movements. La identidad exacta
        # del renglon ya persistida en transactions es la autoridad: evita
        # reabrir un PENDIENTE sin comparar monto/comercio/mes, por lo que dos
        # compras reales iguales conservan sus referencias distintas.
        if id_mov in refs_resueltas:
            return 0
        comercio = c["comercio"]
        monto = sheets_service.limpiar_numero(c["monto_texto"])
        fecha_real = fecha_fn(c) if fecha_fn else ""
        # cuota_siguiente_es_cargo_nuevo (9-dic-26, solo MP): la cuota 2/N
        # tiene el mismo monto y la misma fecha de compra que la 1/N, así que
        # este chequeo la tomaba por "ya cargada" y nunca entraba (Femmto y
        # MercadoLibre, 2/2 perdidas). Es un cargo nuevo de este resumen.
        es_cuota_siguiente = (
            cuota_siguiente_es_cargo_nuevo and _es_plan_cuotas_estructurado(c)
            and c["cuota_actual"] >= 2)
        if (fecha_real and not es_cuota_siguiente
                and await sheets_service.existe_movimiento_por_monto_fecha(monto, fecha_real, comercio=comercio)):
            return 0
        # Una compra en cuotas que el watcher ya cargó por el TOTAL (ej. MP:
        # $90.000 en 2 cuotas) aparece en el PDF por el monto de UNA cuota
        # ($45.000) y con otro descriptor ("CURUPET" vs "Mon Ami ..."), así que
        # el match exacto de arriba no la reconoce y se cargaba por segunda vez,
        # con su deuda duplicada en el ledger (caso real 1-oct-26). Misma fecha
        # real y monto total = cuota x cantidad de cuotas.
        if (fecha_real and _es_plan_cuotas_estructurado(c)
                and await sheets_service.existe_movimiento_por_monto_fecha(
                    round(monto * c["cuotas"], 2), fecha_real, comercio=comercio)):
            return 0
        if await sheets_service.existe_en_gastos_bot(
                monto, comercio, periodo=_parse_fecha(fecha_real) if fecha_real else None):
            return 0
        try:
            res = await claude_service.clasificar_gasto(comercio, diccionario_bot=diccionario_bot)
            categoria = res.get("categoria")
        except Exception as e:
            logger.warning(f"pdf_estado_cuenta: no pude clasificar '{comercio}': {e}")
            categoria = None

        detalle = (
            detalle_fn(c, categoria) if detalle_fn
            else _detalle_consumo(comercio, c["cuota_actual"], c["cuotas"], categoria)
        )
        try:
            cuota_kwargs = {}
            if _es_plan_cuotas_estructurado(c):
                cuota_kwargs = {
                    "cuotas": c["cuotas"], "cuota_actual": c["cuota_actual"],
                    "monto_total": monto * c["cuotas"],
                }
            await sheets_service.registrar_movimiento_detectado(
                fuente, id_mov, "gasto", detalle, monto, fecha_real=fecha_real,
                categoria_sugerida=categoria or "",
                reconciliation_transaction_id=c.get("reconciliation_transaction_id"),
                **cuota_kwargs)
            return 1
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude registrar {id_mov}: {e}")
            return 0

    return sum(await asyncio.gather(*(
        procesar_consumo(c, id_mov) for c, id_mov in ids_por_consumo)))


async def _reconciliar_cuotas_mp(
    consumos: list[dict], fecha_obj_fn, vencimiento_periodo,
    actor_email: Optional[str] = None,
) -> None:
    """Completa/corrige el plan de cuotas de transacciones de Mercado Pago
    ya aceptadas, con los números reales que trae el PDF (10-sep-26,
    migración 0053, pedido de Martin: "el toggle debería ser solo Sí/No" --
    diseño debatido con Codex, reemplaza una primera versión que metía esto
    en `_clasificar_y_registrar`, descartada por 3 problemas reales: esa
    rama casi nunca se alcanza para un gasto de MP visto por el watcher
    -contine antes en existe_movimiento_por_monto_fecha-, el matcher
    monto+comercio no garantiza una sola fila, y upsert_plan_cuotas no
    limpia cuotas sobrantes de un plan más largo. Ver memoria
    plan_cuotas_decision_explicita_al_aceptar para el debate completo).

    A propósito NO reusa `existe_en_gastos_bot`/`existe_movimiento_por_
    monto_fecha` (pensadas solo para "saltear sin escribir nada", donde un
    match de más es inofensivo) -- acá el match dispara una ESCRITURA sobre
    una fila concreta, así que usa `buscar_gasto_bot_unico_por_periodo`
    (mes + candidato único, ver services/personal_data_db.py -- por MES y
    no por fecha exacta: hallazgo real de Codex en la revisión de código,
    `occurred_on` de la transacción aceptada siempre es el día 1 del mes
    elegido al aceptar, nunca el día real de compra que trae el PDF; con
    fecha exacta esto no encontraba nada en el camino normal). Si el
    usuario ya dijo explícitamente que NO es cuota, se respeta esa decisión
    igual que ya hace Fase 5 para mail (_resolver_contra_mails_bna).

    `transacciones_ya_reconciliadas` (mismo hallazgo de Codex): dos
    consumos del PDF con igual mes/monto/comercio pueden matchear la MISMA
    transacción ya aceptada -- sin este guard, el segundo pisaría el plan
    que acababa de escribir el primero en silencio. Una vez que una
    transacción recibe un plan en esta corrida, cualquier otro consumo que
    vuelva a matchearla se trata como ambiguo (no se escribe, se loguea).

    Solo Mercado Pago por ahora (pedido explícito, para no ampliar el
    alcance de este cambio a Santander/BNA sin necesidad -- esos ya tienen
    su propio mecanismo, Fase 5, con otra identidad y otras garantías)."""
    # Corta antes de resolver identidad/abrir Postgres si ningún consumo
    # tiene cuotas estructuradas -- el caso común (la mayoría de los PDFs
    # de MP no traen ninguna cuota), evita una conexión de más.
    if not actor_email or vencimiento_periodo is None or not any(
        _es_plan_cuotas_estructurado(c) for c in consumos
    ):
        return
    from config import DATABASE_URL
    from finance.utils import limpiar_numero
    from services.personal_data_db import PersonalDataStore
    from services.shared_ledger_db import resolver_actor_user_id

    try:
        user_id = resolver_actor_user_id(actor_email)
    except Exception as e:
        logger.error(f"pdf_estado_cuenta: no pude resolver el usuario para reconciliar cuotas de MP: {e}")
        return
    store = PersonalDataStore(DATABASE_URL)
    transacciones_ya_reconciliadas: set[str] = set()
    try:
        for c in consumos:
            if not _es_plan_cuotas_estructurado(c):
                continue
            fecha = fecha_obj_fn(c)
            if fecha is None:
                continue
            monto = limpiar_numero(c["monto_texto"])
            try:
                match = await store.buscar_gasto_bot_unico_por_periodo(
                    user_id, monto, c["comercio"], fecha)
            except Exception as e:
                logger.error(
                    f"pdf_estado_cuenta: no pude buscar la transacción de MP para "
                    f"reconciliar cuotas de {c['comercio']}: {e}")
                continue
            if not match or match.get("es_compra_cuotas") is False:
                continue
            if match["id"] in transacciones_ya_reconciliadas:
                logger.warning(
                    f"pdf_estado_cuenta: {c['comercio']} matcheó una transacción de MP "
                    f"({match['id']}) que otro consumo de este mismo PDF ya reconcilió -- "
                    f"ambiguo, no se pisa el plan ya escrito.")
                continue
            try:
                await store.reemplazar_plan_cuotas(
                    user_id=user_id, transaction_id=match["id"], es_compra_cuotas=True,
                    installment_number=c["cuota_actual"], installment_count=c["cuotas"],
                    amount=monto, due_period=vencimiento_periodo,
                )
                transacciones_ya_reconciliadas.add(match["id"])
                logger.info(
                    f"pdf_estado_cuenta: completé/corregí el plan de cuotas de {c['comercio']} "
                    f"({c['cuota_actual']}/{c['cuotas']}) en la transacción {match['id']} "
                    f"con los datos del PDF de MP.")
            except Exception as e:
                logger.error(
                    f"pdf_estado_cuenta: no pude reconciliar el plan de cuotas de MP "
                    f"para {c['comercio']} (transacción {match['id']}): {e}")
    finally:
        await store.close()


# Lista de formatos de PDF de Santander conocidos, probados en orden hasta
# que uno reconozca el tipo de tarjeta -- el banco ya cambió la plantilla
# una vez (ago-26 -> sep-26, ver docstring de santander_pdf_parser_v2) sin
# avisar, así que ninguno reemplaza al anterior: un PDF viejo reprocesado
# o una cuenta a la que el banco no le migró el formato nuevo todavía
# tiene que seguir andando por el módulo original.
_FORMATOS_SANTANDER = (_santander_v1, _santander_v2)


def _detectar_formato_santander(texto: str):
    """(módulo, tipo) del primer formato de la lista que reconoce el
    texto, o (None, None) si ninguno lo hace."""
    for modulo in _FORMATOS_SANTANDER:
        tipo = modulo.detectar_tipo(texto)
        if tipo:
            return modulo, tipo
    return None, None


async def procesar_pdf_santander(
    contenido: bytes,
    sheets_service,
    claude_service,
    diccionario_bot: dict,
) -> dict:
    """Parsea el PDF y deja cada consumo como PENDIENTE en MOVIMIENTOS
    DETECTADOS de `sheets_service`. Devuelve
    {"tipo", "titular", "ultimos4", "consumos": N}.

    Tira ValueError si ningún formato conocido (ver _FORMATOS_SANTANDER)
    reconoce el tipo de tarjeta (Visa/Amex) -- señal de que no es un
    resumen de Santander o el banco cambió la plantilla otra vez."""
    import asyncio

    texto = await asyncio.to_thread(extraer_texto_pdf, contenido)

    formato, tipo = _detectar_formato_santander(texto)
    if not formato:
        raise ValueError("No reconocí este PDF como un resumen de Visa/Amex de Santander.")

    titular = formato.detectar_titular(texto)
    ultimos4 = formato.detectar_ultimos4(texto) or "0000"
    consumos = formato.parsear_consumos(texto)

    # Cierre/vencimiento actual (sólo el formato nuevo los expone -- el PDF
    # real de Dani de sep-26 los trae clarísimos en el encabezado, "Cierre
    # actual"/"Vencimiento actual"; el formato viejo no se tocó, así que un
    # PDF con esa plantilla sigue sin esto, ver getattr). El "mes" que sale
    # de acá es el bucket (ej. "sep-26") usado para mostrar el período,
    # el bruto y el upsert de VENCIMIENTOS de más abajo.
    from finance.utils import MESES as _MESES_ABREV
    cierre = getattr(formato, "detectar_cierre", lambda _t: None)(texto)
    vencimiento = getattr(formato, "detectar_vencimiento", lambda _t: None)(texto)
    mes_str = None
    if vencimiento:
        anio_completo = vencimiento["anio"] + 2000 if vencimiento["anio"] < 100 else vencimiento["anio"]
        mes_str = f"{_MESES_ABREV[vencimiento['mes'] - 1]}-{str(anio_completo)[-2:]}"

    # Bruto de tarjeta (3-sep-26, pedido de Martin: "por qué no le daríamos
    # esa función también" -- paridad con procesar_pdf_bna_visa/_master, que
    # ya hacen esto). "Total a pagar" (SALDO ACTUAL completo, no solo lo
    # nuevo) directo a Postgres via _actualizar_bruto_cargas_manuales/
    # actualizar_bruto_tarjeta -- ésta ya no bloquea el write por Visa/Amex
    # no estar en _FILAS_TARJETAS_BRUTO (fix de hoy mismo), solo se salta el
    # espejo a Sheets (Dani no tiene hoja CARGAS MANUALES). Solo el formato
    # nuevo expone "Total a pagar" -- el viejo sigue sin esto (getattr).
    # No bloqueante: un problema acá no debe tirar abajo el import, los
    # consumos igual quedan pendientes en Registros.
    saldo_actual = getattr(formato, "detectar_saldo_actual", lambda _t: None)(texto)
    saldo_actual_num = sheets_service.limpiar_numero(saldo_actual) if saldo_actual else None
    bruto_mes = await _actualizar_bruto_cargas_manuales(
        sheets_service, tipo.capitalize(), saldo_actual_num, mes_str)

    # Vencimiento (3-sep-26, mismo pedido de paridad con BNA): upsert en
    # card_statements ("Hoy" lee de ahí para el aviso de "vence pronto").
    # _actualizar_vencimiento ya es genérico (usado tal cual por BNA Visa/
    # Mastercard) y su espejo a Sheets no bloquea si falla -- Dani SÍ tiene
    # hoja VENCIMIENTOS real (a diferencia de CARGAS MANUALES), así que acá
    # no hace falta ningún guard adicional como el del bruto.
    vencimiento_actualizado = await _actualizar_vencimiento(
        sheets_service, tipo.capitalize(), vencimiento, saldo_actual_num, mes_str, cierre=cierre,
        proximo_cierre=getattr(formato, "detectar_proximo_cierre", lambda _t: None)(texto),
        proximo_vencimiento=getattr(formato, "detectar_proximo_vencimiento", lambda _t: None)(texto))

    # Reconciliación (mismo criterio que cargar-resumen-dani-sheets: la
    # suma de lo itemizado debe dar EXACTAMENTE el total que el propio PDF
    # declara -- si no cierra, el parser se comió o duplicó una línea, no
    # hay que confiar ciegamente en el regex). No bloquea la carga (los
    # consumos igual quedan pendientes para revisar en Registros), solo
    # avisa -- a diferencia de la skill, acá no hay forma de "frenar y
    # preguntar" en el momento, es una subida sin conversación.
    total_declarado = formato.detectar_total_consumos(texto)
    suma_parseada = round(sum(sheets_service.limpiar_numero(c["monto_texto"]) for c in consumos), 2)
    total_declarado_num = sheets_service.limpiar_numero(total_declarado) if total_declarado else None
    # Mismo TOLERANCIA_RECONCILIACION que BNA Visa/Mastercard/MP (bug real,
    # 3-sep-26: acá se comparaba con "< 0.01", exacto -- pero limpiar_numero
    # trunca cada línea a entero, así que sumar 29 líneas redondeadas
    # individualmente puede desviarse ~1 peso del total ya redondeado del
    # PDF, exactamente lo que este constante existe para absorber. Un PDF
    # bien leído marcaba "no coincide" solo por eso.
    reconciliado = (
        total_declarado_num is not None
        and abs(suma_parseada - total_declarado_num) <= TOLERANCIA_RECONCILIACION
    )

    n_registrados = await _clasificar_y_registrar(
        consumos, f"SANTANDER_{tipo}", sheets_service, claude_service, diccionario_bot,
        id_fn=lambda c: f"pdf-santander-{ultimos4}-{c['referencia']}",
        fecha_fn=lambda c: f"{c['dia']:02d}/{c['mes']:02d}/20{c['anio']:02d}",
    )

    return {
        "tipo": tipo, "titular": titular, "ultimos4": ultimos4, "consumos": n_registrados,
        "total_declarado": total_declarado_num, "total_parseado": suma_parseada,
        "reconciliado": reconciliado, "mes": mes_str,
        "fecha_cierre": _fecha_pdf_iso(cierre), "fecha_vencimiento": _fecha_pdf_iso(vencimiento),
        "saldo_actual": saldo_actual_num, "bruto_cargas_manuales_mes": bruto_mes,
        "vencimiento_actualizado": vencimiento_actualizado,
    }


async def _mes_bucket_bna(sheets_service, tarjeta: str, fechas: list[date], cierre: Optional[date] = None):
    """Bucket del mes (mmm-aa) -- compartido por el bruto de CARGAS
    MANUALES y el lump-sum de familia (24-ago-26), para que ambos usen el
    MISMO mes aunque el titular no haya tenido consumos propios ese ciclo
    (ahí `fechas` viene de TODOS los bloques, no sólo el propio -- ver cada
    caller).

    Si el propio PDF ya trae su fecha de cierre (`cierre`, casi siempre
    disponible -- Etapa 1 del checklist de completitud), se usa DIRECTO
    con el mismo criterio "cierre en mes M -> carga en M+1" -- sin
    depender de que ESE cierre ya esté upseteado en card_statements.
    Bug real (4-sep-26): un resumen recién subido todavía no tiene su
    propio cierre en la tabla (se upsetea recién más abajo en el
    caller), así que buscar "el próximo cierre" con la fecha del consumo
    más reciente (`mes_imputado_bna` sobre `max(fechas)`) no encontraba
    nada y caía al fallback de mes calendario siguiente, pasándose de
    largo un mes -- confirmado con un duplicado real (FEDERACION
    PATRONAL, mismo consumo del 18/08 cargado por mail en sep-26 y por
    este PDF en oct-26, el cruce de Fase 5 no los reconoció como el
    mismo por el mes distinto). Sin cierre conocido (el PDF no lo
    imprimió y tampoco lo resolvió el fallback a Claude), sigue el
    criterio viejo -- peor, pero es el mismo de siempre."""
    if cierre:
        total = cierre.year * 12 + (cierre.month - 1) + 1
        anio, mes = divmod(total, 12)
        return f"{_MESES[mes]}-{str(anio)[2:]}"
    if not fechas:
        return None
    return await mes_imputado_bna(sheets_service, tarjeta, max(fechas))


async def _actualizar_bruto_cargas_manuales(sheets_service, tarjeta: str, monto_total, mes_str):
    """Escribe el SALDO ACTUAL completo (titular + adicionales) de Visa/
    Mastercard en CARGAS MANUALES -- fase 1 de automatizar el cierre del
    resumen (23-ago-26, ver services/sheets.py::actualizar_bruto_tarjeta
    para el porqué del cambio de plan). Devuelve el mes bucket si escribió,
    None si no pudo (sin bucket calculable, sin total declarado, o falló
    la escritura -- un problema acá no debe tirar abajo el import: los
    consumos igual quedan pendientes en Registros)."""
    if not monto_total or not mes_str:
        return None
    try:
        await sheets_service.actualizar_bruto_tarjeta(tarjeta, monto_total, mes_str)
    except Exception as e:
        logger.error(f"pdf_estado_cuenta: no pude actualizar el bruto de {tarjeta} en CARGAS MANUALES: {e}")
        return None
    return mes_str


async def _actualizar_bruto_mp(
    sheets_service, monto_total, mes_str: str, actor_email: Optional[str],
):
    """Guarda el total del resumen MP como ``Tarjeta MP`` Postgres-first.

    /pagos calcula la obligación de MP desde esa carga manual, no desde
    VENCIMIENTOS. El período es el mes de vencimiento impreso en el PDF.
    """
    if not monto_total or not mes_str:
        return None
    try:
        await sheets_service.actualizar_bruto_tarjeta("MP", monto_total, mes_str)
    except Exception as e:
        logger.error(
            "pdf_estado_cuenta: no pude confirmar Tarjeta MP en Postgres: %s", e)
        return None
    return mes_str


async def _actualizar_vencimiento(
    sheets_service, tarjeta: str, venc: Optional[dict], monto, mes_str,
    cierre: Optional[dict] = None, proximo_cierre: Optional[dict] = None,
    proximo_vencimiento: Optional[dict] = None,
) -> bool:
    """Upsert de la fila de vencimiento en VENCIMIENTOS (Fase 3, 24-ago-26,
    Paso 6 de la skill cargar-resumen-mati-sheets, ver SheetsService.
    upsert_vencimiento) -- fecha y monto salen del propio PDF (un parser
    por tipo de tarjeta, formato de fecha distinto entre Visa y Mastercard,
    verificado contra resúmenes reales) o del fallback a Claude (Etapa 2
    del checklist de completitud, ver _resolver_campo_faltante), nunca se
    inventan. `venc` ya viene resuelto por el caller -- antes esta función
    llamaba a `detectar_vencimiento_fn(texto)` ella misma, lo que no dejaba
    lugar para el fallback (ni para reusar el mismo valor en el checklist
    sin volver a correr el regex). Sin match (PDF cambió de formato y el
    fallback tampoco lo resolvió) no escribe nada, se loguea -- un problema
    acá no tira abajo el resto del import."""
    if not venc or not monto or not mes_str:
        return False
    try:
        args = (
            tarjeta, venc["dia"], venc["mes"], venc["anio"], monto,
            f"Vencimiento {mes_str}",
        )
        # Solo los kwargs con dato: el "próximo cierre" (29-oct-26) es lo que
        # dice hasta qué día entran consumos en el resumen que viene.
        kwargs = {k: v for k, v in (
            ("cierre", cierre), ("proximo_cierre", proximo_cierre),
            ("proximo_vencimiento", proximo_vencimiento)) if v}
        await sheets_service.upsert_vencimiento(*args, **kwargs)
    except Exception as e:
        logger.error(f"pdf_estado_cuenta: no pude actualizar VENCIMIENTOS de {tarjeta}: {e}")
        return False
    return True


async def _filtrar_ya_en_gastos_bot(
    sheets_service, consumos: list[dict], mes_str: Optional[str] = None,
) -> list[dict]:
    """Corre ANTES de Fase 5/6 (que escriben directo a GASTOS TC, sin
    pasar por _clasificar_y_registrar) -- sin este filtro previo, un
    consumo que Martin ya cargó a mano en GASTOS BOT podría resolverse
    igual vía Fase 5/6 y duplicarse antes de llegar siquiera al chequeo
    que ya tiene _clasificar_y_registrar (ver SheetsService.existe_en_
    gastos_bot para el bug real que motivó esto). Un problema puntual
    (Sheets caído) no descarta el consumo -- lo deja seguir el flujo
    normal en vez de arriesgarse a perderlo."""
    if not consumos:
        return []
    periodo_financiero = _parse_fecha(mes_str) if mes_str else None
    consumos_para_dedup = [
        {**c, "periodo": periodo_financiero} if periodo_financiero else c
        for c in consumos
    ]
    # Producción usa Postgres: resolver el lote entero evita abrir una
    # conexión por cada renglón del PDF. El fallback mantiene compatibilidad
    # con dobles de prueba y adaptadores legacy.
    metodo_lote = (
        getattr(sheets_service, "existen_en_gastos_bot", None)
        if hasattr(type(sheets_service), "existen_en_gastos_bot")
        else None
    )
    if callable(metodo_lote):
        try:
            existentes = await metodo_lote(consumos_para_dedup)
            if len(existentes) == len(consumos):
                return [c for c, existe in zip(consumos, existentes) if not existe]
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude chequear GASTOS BOT por lote: {e}")

    resultado = []
    for c in consumos:
        try:
            periodo = (
                periodo_financiero
                or (date(2000 + c["anio"], c["mes"], c["dia"]) if "anio" in c else None)
            )
            ya_existe = await sheets_service.existe_en_gastos_bot(c["monto_texto"], c["comercio"], periodo=periodo)
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude chequear GASTOS BOT para {c['comercio']}: {e}")
            ya_existe = False
        if not ya_existe:
            resultado.append(c)
    return resultado


def _fecha_del_consumo(c: dict) -> Optional[date]:
    """Día del consumo de un renglón BNA ({dia, mes, anio de 2 dígitos})."""
    try:
        return date(2000 + c["anio"], c["mes"], c["dia"])
    except (KeyError, TypeError, ValueError):
        return None


async def _resolver_contra_mails_bna(
    sheets_service, tarjeta_brand: str, mes_str, consumos: list[dict], id_fn,
    actor_email: Optional[str] = None, external_ref_legado_fn=None,
) -> tuple[list[dict], list[str]]:
    """Fase 5 (24-ago-26): antes de dejar cada consumo del titular como
    PENDIENTE, intenta resolverlo directo contra lo que ya se cargó día a
    día por mail (`MAILS_BNA` -- categoría y compartido que Martin ya
    eligió al aceptar el mail, ver SheetsService.buscar_resuelto_mail_bna:
    comercio+monto+mes+cuotas, +tarjeta cuando aplica). EXACTAMENTE un
    candidato o nada, mismo criterio "no inventar datos" de siempre. Un
    match escribe directo en GASTOS TC (100% Postgres desde el 8-sep-26,
    A3, desligar Sheets) -- cierra el hueco real de que esos consumos
    nunca llegaban ahí (antes solo se descartaban del pendiente, ver
    memoria feature-resumen-pdf-vs-compartido-diario). guardar_gasto_tc_
    postgres es idempotente por (user_id, source, external_ref), así que
    reprocesar el mismo PDF nunca duplica esta escritura. Si el mail estaba
    compartido, primero confirma la migración de su deuda a la identidad del
    PDF; si esa migración o la escritura personal fallan, el consumo cae al
    flujo normal (clasificar + pendiente) como red de seguridad -- nunca se
    pierde. Devuelve
    (consumos_sin_resolver, descripciones resueltas)."""
    if not mes_str:
        return consumos, []
    store = None
    ledger_store = None
    user_id = None
    if actor_email:
        from config import DATABASE_URL
        from services.personal_data_db import PersonalDataStore
        from services.shared_ledger_db import SharedLedgerStore, resolver_actor_user_id
        user_id = resolver_actor_user_id(actor_email)
        store = PersonalDataStore(DATABASE_URL)
        ledger_store = SharedLedgerStore(DATABASE_URL)
    sin_resolver, resueltos = [], []
    try:
        matches_lote = None
        periodo = None
        if store:
            try:
                mes_obj = _parse_fecha(mes_str)
                periodo = date(mes_obj.year, mes_obj.month, 1)
                # El cruce por fecha (9-dic-26) solo para renglones que todavía
                # no están en Tarjeta: al reprocesar un resumen viejo no debe
                # pisar con datos del mail un consumo ya cargado (y quizás
                # editado después).
                try:
                    ya_cargados = set(await store.external_refs_transacciones_existentes(
                        user_id, "gastos_tc", [id_fn(c) for c in consumos]))
                except Exception as e:
                    # Sin poder confirmarlo, no se cruza por fecha (conservador).
                    logger.error(f"pdf_estado_cuenta: no pude leer refs ya cargadas: {e}")
                    ya_cargados = {id_fn(c) for c in consumos}
                matches_lote = await store.buscar_mails_resueltos(
                    user_id, periodo,
                    [{
                        "comercio": c["comercio"],
                        "monto": sheets_service.limpiar_numero(c["monto_texto"]),
                        "fecha": None if id_fn(c) in ya_cargados else _fecha_del_consumo(c),
                    } for c in consumos],
                )
            except Exception as e:
                logger.error(f"pdf_estado_cuenta: no pude resolver mails por lote: {e}")
                matches_lote = None
        for indice, c in enumerate(consumos):
            cuotas = c.get("cuotas") or 1
            try:
                if matches_lote is not None:
                    match = matches_lote[indice]
                elif store and periodo:
                    match = await store.buscar_mail_resuelto(
                        user_id, periodo, c["comercio"],
                        sheets_service.limpiar_numero(c["monto_texto"]))
                else:
                    # Compatibilidad de tests/callers internos antiguos sin identidad.
                    match = await sheets_service.buscar_resuelto_mail_bna(
                        c["comercio"], c["monto_texto"], mes_str,
                        cuotas=cuotas, tarjeta=c.get("tarjeta"))
            except Exception as e:
                logger.error(f"pdf_estado_cuenta: no pude resolver {c['comercio']} contra mails Postgres: {e}")
                match = None
            if not match:
                sin_resolver.append(c)
                continue
            # Respetar un "No" explícito (10-sep-26, migración 0053, pedido
            # de Martin): si un humano ya decidió al aceptar el movimiento
            # que ESTO NO es una compra en cuotas, esa decisión pesa más que
            # lo que el parser del PDF crea ver en "CUOTAS DEL MES" -- sin
            # esto, el toggle Sí/No de Registros.jsx (que existe justamente
            # para evitar el bug CINE FAN BLACK) no protegía nada una vez
            # que llegaba el PDF real. `is False` a propósito: None (nunca
            # se preguntó) y True siguen confiando en el parser como antes.
            respeta_no_cuotas = match.get("es_compra_cuotas") is False
            cuota_actual_final = 1 if respeta_no_cuotas else (c.get("cuota_actual") or 1)
            cuotas_final = 1 if respeta_no_cuotas else cuotas
            if respeta_no_cuotas and cuotas > 1:
                logger.info(
                    f"pdf_estado_cuenta: {c['comercio']} venía como {cuotas} cuotas en el PDF, pero "
                    f"la transacción de mail {match.get('id')} tiene es_compra_cuotas=false explícito -- "
                    f"se respeta esa decisión y se carga como gasto único.")
            descripcion = f"{c['comercio']} /{cuotas_final}" if cuotas_final > 1 else c["comercio"]
            external_ref = id_fn(c)
            # Si el mail matcheado ya estaba compartido, la deuda del
            # ledger quedó correlacionada con SU identidad (detected:<id> ->
            # movimiento:<id>), no con la de esta transacción nueva del PDF
            # -- sin esto, editar más tarde la fila del PDF no encuentra esa
            # deuda y crea una segunda para el mismo gasto real. Antes de
            # archivar la vieja, confirmar la reasignación a la identidad
            # nueva. La migración debe confirmarse ANTES de crear la fila
            # personal del PDF: si falla o no encuentra ninguna identidad, el
            # consumo vuelve a sin_resolver y la transacción de mail queda
            # activa, evitando dos gastos personales mientras el reproceso
            # reintenta la transición idempotente.
            migracion_ledger_confirmada = True
            # (group_id, ref_viejo, ref_nuevo) si ESTA pasada movió la deuda:
            # si después falla el guardado personal, se devuelve a la identidad
            # del mail (auditoría 12-dic-26, Codex) -- si no, editar el mail
            # antes del reproceso no la encontraba y creaba una segunda deuda.
            migracion_a_revertir = None
            if match.get("compartido_con_user_id"):
                migracion_ledger_confirmada = False
                try:
                    from services.shared_ledger_db import source_ref_ledger_para_transaccion
                    if ledger_store and match.get("source_ref"):
                        group_id, _, _ = await ledger_store.group_y_personas(
                            user_id, match["compartido_con_user_id"])
                        if group_id:
                            ref_viejo = source_ref_ledger_para_transaccion(match["source_ref"])
                            ref_nuevo = source_ref_ledger_para_transaccion(f"pdf:{external_ref}")
                            estado_migracion = await ledger_store.migrar_source_ref(
                                group_id, ref_viejo, ref_nuevo, user_id, detalle=True,
                            )
                            migracion_ledger_confirmada = bool(estado_migracion)
                            if estado_migracion == "migrado":
                                migracion_a_revertir = (group_id, ref_viejo, ref_nuevo)
                except Exception as e:
                    logger.warning(
                        f"pdf_estado_cuenta: no pude migrar la deuda compartida de {c['comercio']} "
                        f"de la identidad de mail a pdf:{external_ref}: {e} -- "
                        f"la transacción de mail queda activa para reintentar.")
                if not migracion_ledger_confirmada:
                    logger.warning(
                        f"pdf_estado_cuenta: no se confirmó la migración de la deuda compartida de "
                        f"{c['comercio']} a pdf:{external_ref}; la transacción de mail queda activa "
                        f"para reintentar.")
                    sin_resolver.append({
                        **c, "reconciliation_transaction_id": match["id"],
                    })
                    continue
            try:
                # Unificación mail/PDF (11-dic-26, pedido de Martin): la fila
                # del mail pasa a ser la del resumen -- un solo gasto, sin
                # copia en la papelera. Si no se puede adoptar, sigue el
                # camino anterior (fila nueva + mail a la papelera).
                transaction_id = await guardar_gasto_tc_postgres(
                    sheets_service, actor_email=actor_email, external_ref=external_ref,
                    mes=mes_str, tarjeta=tarjeta_brand, descripcion=descripcion,
                    monto_texto=c["monto_texto"], categoria=match["categoria"],
                    compartido_valor=match["compartido_valor"],
                    compartido_tipo=match.get("compartido_tipo"),
                    compartido_con_user_id=match.get("compartido_con_user_id"),
                    installment_number=cuota_actual_final,
                    installment_count=cuotas_final,
                    external_ref_legado=external_ref_legado_fn(c) if external_ref_legado_fn else None,
                    fecha_real=_fecha_del_consumo(c),
                    adoptar_transaction_id=match.get("id") if store else None,
                    es_compra_cuotas=match.get("es_compra_cuotas"),
                )
                resueltos.append(descripcion)
            except Exception as e:
                logger.error(f"pdf_estado_cuenta: Postgres rechazó el match de {c['comercio']}: {e}")
                if migracion_a_revertir:
                    group_id, ref_viejo, ref_nuevo = migracion_a_revertir
                    try:
                        if not await ledger_store.migrar_source_ref(group_id, ref_nuevo, ref_viejo, user_id):
                            raise RuntimeError("no encontró la deuda migrada")
                    except Exception as e2:
                        logger.error(
                            f"pdf_estado_cuenta: no pude devolver la deuda compartida de {c['comercio']} "
                            f"a la identidad del mail ({ref_nuevo} -> {ref_viejo}): {e2} -- el reproceso "
                            f"del PDF la retoma; no editar ese gasto del mail hasta entonces.")
                sin_resolver.append({
                    **c, "reconciliation_transaction_id": match["id"],
                })
                continue
            # Manda a la papelera la transacción de mail que se acaba de
            # matchear -- bug real (4-sep-26, duplicado FEDERACION
            # PATRONAL): el match escribía el equivalente de PDF en GASTOS
            # TC pero nunca sacaba de encima a la de mail, así que quedaban
            # las dos contando el mismo gasto. Best-effort: si falla, el
            # consumo ya quedó bien registrado por el PDF (lo que importa),
            # solo se loguea para revisar la duplicada a mano.
            adoptado = bool(match.get("id")) and str(transaction_id or "") == str(match.get("id"))
            mail_archivado = adoptado or not (store and match.get("id"))
            if store and match.get("id") and migracion_ledger_confirmada and not adoptado:
                try:
                    borrada = await store.marcar_papelera_transaccion_por_id(
                        user_id, match["id"], reemplazada_por=transaction_id)
                except Exception as e:
                    borrada = False
                    logger.warning(
                        f"pdf_estado_cuenta: no pude mandar a la papelera la transacción de mail "
                        f"{match['id']} tras matchear {c['comercio']}: {e}")
                if not borrada:
                    # Hallazgo de Codex (4-sep-26): un False silencioso (fila
                    # ya borrada, o no encontrada) dejaba el duplicado sin
                    # ningún rastro en el log -- ahora siempre se ve.
                    logger.warning(
                        f"pdf_estado_cuenta: match de {c['comercio']} contra la transacción de mail "
                        f"{match['id']} no la mandó a la papelera (ya borrada o inexistente) -- "
                        f"revisar duplicado a mano.")
                mail_archivado = borrada
            if (store and mail_archivado
                    and hasattr(sheets_service, "actualizar_estado_movimiento")):
                await sheets_service.actualizar_estado_movimiento(
                    external_ref, "CARGADO")
    finally:
        if store:
            await store.close()
        if ledger_store:
            await ledger_store.close()
    return sin_resolver, resueltos


async def _resolver_contra_cuotas_existentes(
    sheets_service, tarjeta_brand: str, mes_str, consumos: list[dict], nro_op_fn, id_fn,
    actor_email: Optional[str] = None, external_ref_legado_fn=None,
) -> tuple[list[dict], list[str]]:
    """Fase 6 (24-ago-26): corre sobre lo que Fase 5 no pudo resolver.
    Para una cuota que es CONTINUACIÓN de un plan ya trackeado (cuota_actual
    > 1), busca su Nro Op en el propio historial de GASTOS TC (ver
    SheetsService.buscar_categoria_cuota_historica) y reusa la categoría/
    compartido de un mes anterior -- Fase 5 (mail) nunca las resuelve
    porque el banco no manda un mail nuevo por cada cuota del mes, solo al
    momento de la compra original, así que quedaban pendientes siempre
    (pedido real de Martin: "las cuotas... deberían ser reconocidas ya").
    La primera cuota (cuota_actual == 1, o sin info de cuotas) sigue el
    flujo normal -- ahí sí puede no haber historial todavía."""
    if not mes_str:
        return consumos, []
    from collections import Counter
    from finance.utils import norm as _norm_patron
    due_period = _parse_fecha(mes_str)
    sin_resolver, resueltos = [], []
    # Cuántas veces este lote YA le asignó el patrón comercio+monto+cuotas a
    # OTRO consumo (hallazgo auditoría 20-oct-26): sin esto, dos compras
    # reales y distintas con el mismo comercio/monto/cuotas/período (ej. el
    # mismo producto comprado dos veces el mismo mes) se confunden -- la
    # segunda "ya está cubierta" por la fila de la primera y se pierde.
    ya_resueltos_en_este_lote: Counter = Counter()
    for c in consumos:
        cuotas, cuota_actual = c.get("cuotas"), c.get("cuota_actual")
        if not cuotas or not cuota_actual or cuotas <= 1 or cuota_actual <= 1:
            sin_resolver.append(c)
            continue
        monto_consumo = sheets_service.limpiar_numero(c["monto_texto"])
        clave_patron = (_norm_patron(c["comercio"]).strip(), round(monto_consumo, 2), cuotas)
        ya_cubiertas = ya_resueltos_en_este_lote[clave_patron]
        # Antes de nada: ¿ya existe, para CUALQUIER fuente (incluido lo
        # migrado de Sheets como 'sheets_cuotas_compra', que
        # buscar_categoria_cuota_historica no ve), un installment que cubre
        # exactamente este período/comercio/monto/red? Si sí, no crear nada
        # -- la cuota ya está trackeada, aunque su identidad de import no
        # tenga nada que ver con la de este PDF (bug real, 31-ago-26: la
        # misma cuota de Mastercard terminó en 3 filas por resumen_nro
        # inestable entre lecturas, ninguna reconocida contra el plan
        # histórico migrado de Sheets).
        try:
            cubierta = await sheets_service.existe_instalment_cubierto(
                tarjeta_brand, comercio=c["comercio"],
                monto=monto_consumo,
                due_period=due_period, cuotas=cuotas, ya_cubiertas=ya_cubiertas)
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude chequear cobertura de {c['comercio']}: {e}")
            cubierta = False
        if cubierta:
            resueltos.append(f"{c['comercio']} /{cuotas}")
            ya_resueltos_en_este_lote[clave_patron] += 1
            continue
        try:
            match = await sheets_service.buscar_categoria_cuota_historica(
                tarjeta_brand, nro_op_fn(c), comercio=c["comercio"],
                monto=sheets_service.limpiar_numero(c["monto_texto"]), cuotas=cuotas)
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude resolver cuota histórica de {c['comercio']}: {e}")
            match = None
        if not match:
            sin_resolver.append(c)
            continue
        descripcion = f"{c['comercio']} /{cuotas}"
        # Cargo mensual impreso como cuota fija (CINE FAN BLACK "10/18" todos
        # los meses, 10-dic-26): sin esto, cada aumento de precio armaba un
        # plan nuevo de N-n cuotas superpuesto con el anterior. Va como gasto
        # del mes, sin plan ni cuotas futuras.
        try:
            congelada = await sheets_service.es_cuota_congelada(
                tarjeta_brand, comercio=c["comercio"], cuotas=cuotas,
                cuota_actual=cuota_actual, due_period=due_period)
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: no pude chequear cuota fija de {c['comercio']}: {e}")
            sin_resolver.append(c)
            continue
        if congelada:
            descripcion = f"{c['comercio']} {cuota_actual}/{cuotas}"
            try:
                await guardar_gasto_tc_postgres(
                    sheets_service, actor_email=actor_email, external_ref=id_fn(c),
                    mes=mes_str, tarjeta=tarjeta_brand, descripcion=descripcion,
                    monto_texto=c["monto_texto"], categoria=match["categoria"],
                    compartido_valor=match["compartido_valor"],
                    compartido_tipo=match.get("compartido_tipo"),
                    compartido_con_user_id=match.get("compartido_con_user_id"),
                    external_ref_legado=external_ref_legado_fn(c) if external_ref_legado_fn else None,
                    fecha_real=_fecha_del_consumo(c),
                )
                ya_resueltos_en_este_lote[clave_patron] += 1
                resueltos.append(descripcion)
            except Exception as e:
                logger.error(f"pdf_estado_cuenta: Postgres rechazó el cargo fijo de {c['comercio']}: {e}")
                sin_resolver.append(c)
            continue
        try:
            external_ref = id_fn(c)
            await guardar_continuacion_cuota_postgres(
                sheets_service, actor_email=actor_email, external_ref=external_ref,
                mes=mes_str, tarjeta=tarjeta_brand, comercio=c["comercio"],
                descripcion=descripcion,
                monto_texto=c["monto_texto"], categoria=match["categoria"],
                compartido_valor=match["compartido_valor"],
                compartido_tipo=match.get("compartido_tipo"),
                compartido_con_user_id=match.get("compartido_con_user_id"),
                installment_number=c.get("cuota_actual") or 1,
                installment_count=c.get("cuotas") or 1,
                external_ref_legado=external_ref_legado_fn(c) if external_ref_legado_fn else None,
                ya_cubiertas=ya_cubiertas,
            )
            ya_resueltos_en_este_lote[clave_patron] += 1
            # None cuando otro import ganó el lock despues del chequeo
            # preliminar -- el store no escribió, pero la cuota queda
            # igual de resuelta (ya la trackea el otro import).
            resueltos.append(descripcion)
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: Postgres rechazó la cuota histórica de {c['comercio']}: {e}")
            sin_resolver.append(c)
            continue
    return sin_resolver, resueltos


async def _registrar_familia_lump_sum(
    sheets_service, tarjeta_brand: str, mes_str, adicionales: list[tuple],
    actor_email: Optional[str] = None,
) -> list[str]:
    """Una fila lump-sum por adicional RECONOCIDO en GASTOS TC (categoría
    = su nombre, sin revisión en Registros -- regla 4 de cargar-resumen-
    mati-sheets: no hay ambigüedad que preguntar, el nombre corto ya
    viene resuelto por el caller contra el mapeo de finance/constants.py).
    Nro Op sintético (el nombre en mayúsculas, no un '-' como en la carga
    manual) -- necesita ser único para que la idempotencia de GASTOS TC
    por (mes, tarjeta, Nro Op) distinga entre dos adicionales del mismo
    mes/tarjeta, algo que un '-' compartido no permitiría. Un problema
    puntual con un adicional no tira abajo los demás ni el resto del
    import. Devuelve los nombres cortos efectivamente cargados.

    `compartido_con_user_id` y el `external_ref` usan el UUID estable. El
    nombre corto queda solamente en descripción/categoría para presentación;
    si el adicional no tiene identidad resoluble, la FK queda en NULL."""
    if not mes_str:
        return []
    cargados = []
    for adicional in adicionales:
        nombre_corto, monto_texto = adicional[:2]
        persona_user_id = adicional[2] if len(adicional) > 2 else None
        detalle = f"{nombre_corto} ({tarjeta_brand})"
        try:
            identidad = persona_user_id or nombre_corto
            external_ref = f"lump-{tarjeta_brand}-{mes_str}-{identidad}"
            # external_ref_legado (18-sep-26, auditoria cruzada, bug real):
            # si el adicional se identificaba por nombre_corto (sin cuenta
            # fusionada) y despues se fusiona su placeholder con una cuenta
            # real, persona_user_id pasa a existir y external_ref cambia de
            # identidad -- sin este legado, reprocesar el mismo PDF/mes
            # insertaba una fila lump-sum nueva en vez de renombrar la vieja.
            external_ref_legado = (
                f"lump-{tarjeta_brand}-{mes_str}-{nombre_corto}"
                if persona_user_id else None
            )
            await guardar_gasto_tc_postgres(
                sheets_service, actor_email=actor_email, external_ref=external_ref,
                mes=mes_str, tarjeta=tarjeta_brand, descripcion=detalle,
                monto_texto=monto_texto, categoria=detalle,
                compartido_con_user_id=persona_user_id,
                external_ref_legado=external_ref_legado,
            )
            cargados.append(nombre_corto)
        except Exception as e:
            logger.error(f"pdf_estado_cuenta: Postgres rechazó el lump-sum de {nombre_corto} ({tarjeta_brand}): {e}")
            continue
    return cargados


async def _id_fn_visa_debitos_repetidos(sheets_service, consumos, mes_str, id_base):
    """Identidad de un renglón de Visa BNA: tarjeta + comprobante + flag.

    Algunos comprobantes se repiten y la identidad base choca:
    - Débitos automáticos (Federación Patronal, Nación Seguros): el MISMO
      comprobante todos los meses -- bug real, 9-dic-26: Federación quedó en
      Tarjeta solo en sep-26 y oct/nov/dic vivían solo como mail.
    - Peajes (AUTOPISTAS URBAN / AUTOPISTA DEL OE): siempre 000001*, aun
      dentro del MISMO resumen -- bug real, 10-dic-26: el resumen vto oct-26
      traía 1.876,54 (01-sep) y 497,08 (08-sep) y el segundo se perdió.

    Regla (las cuotas conservan a propósito una sola identidad por compra y
    no entran): la base la conserva el renglón que ya la tiene persistida en
    ESTE mes (mismo día o, si la fila no guardó el día, mismo monto ±1); si
    ninguna fila la tiene, el primero del PDF. El resto suma `-ddmmyy` (y
    `-2`, `-3`... si además repiten el día). Así un reprocesamiento genera
    las mismas refs y las identidades ya persistidas no cambian. Dos
    renglones idénticos (mismo día, monto y comercio) comparten ref: ese caso
    ya lo descarta antes `existe_movimiento_por_monto_fecha`.

    Si no se puede leer la base, la importación falla (antes caía a la
    identidad base y reintroducía el choque en silencio -- auditoría 10-dic).
    """
    consultar = getattr(sheets_service, "filas_por_external_ref", None)
    if not callable(consultar) or not consumos:
        return id_base
    filas = await consultar([id_base(c) for c in consumos])
    bucket = _parse_fecha(mes_str)
    bucket = (bucket.year, bucket.month) if bucket else None

    def _dia(c):
        return date(2000 + c["anio"], c["mes"], c["dia"])

    grupos: dict[str, list[dict]] = {}
    for c in consumos:
        if (c.get("cuotas") or 1) <= 1:
            grupos.setdefault(id_base(c), []).append(c)

    # Por contenido y no por id(): Fase 5/6 pueden copiar el dict del consumo.
    def _clave(c):
        return (id_base(c), c["dia"], c["mes"], c["anio"], c.get("monto_texto"), c.get("comercio"))

    asignadas: dict[tuple, str] = {}
    for base, grupo in grupos.items():
        fila = filas.get(base)
        if fila is None:
            dueno = grupo[0]
        elif (fila["mes"].year, fila["mes"].month) != bucket:
            dueno = None
        else:
            dueno = next((c for c in grupo if fila.get("dia") == _dia(c)), None)
            if dueno is None and fila.get("dia") is None:
                dueno = next((c for c in grupo if abs(
                    sheets_service.limpiar_numero(c["monto_texto"]) - fila["monto"]) <= 1), None)
        usadas = {base}
        for c in grupo:
            if c is dueno:
                asignadas[_clave(c)] = base
                continue
            ref = f"{base}-{c['dia']:02d}{c['mes']:02d}{c['anio']:02d}"
            n = 2
            while ref in usadas:
                ref = f"{base}-{c['dia']:02d}{c['mes']:02d}{c['anio']:02d}-{n}"
                n += 1
            usadas.add(ref)
            asignadas[_clave(c)] = ref

    def id_fn(c):
        return asignadas.get(_clave(c), id_base(c))

    return id_fn


async def procesar_pdf_bna_visa(
    contenido: bytes, sheets_service, claude_service, diccionario_bot: dict,
    titular_user_id: Optional[str] = None, card_signatures_store=None,
    actor_email: Optional[str] = None,
) -> dict:
    """Visa del Banco Nación -- ver finance/bna_visa_pdf_parser.py. Cada
    bloque (el titular puede tener más de una tarjeta propia, y puede
    haber bloques de adicionales) se resuelve contra
    fincheck.card_signatures (ver services/shared_ledger_db.py::
    SharedLedgerStore) -- ya NO se adivina por nombre repetido (heurística
    borrada ago-26, ver docstring del parser). `persona_user_id ==
    titular_user_id` -> se itemiza como propio; otra persona -> lump-sum;
    sin signature todavía -> `pendientes_clasificar`, el caller (webapp)
    le pregunta al usuario una vez y con `tagear_card_signature` queda
    resuelto para siempre. Si no hay `titular_user_id` (auth deshabilitado,
    dev local sin login) no se puede resolver nada -- todo queda pendiente,
    no se itemiza ni se lumpea nada a ciegas.

    El bruto que va a CARGAS MANUALES usa TODOS los bloques (clasificados
    o no) -- ahí no hay lump-sum que perder, es el SALDO ACTUAL real de la
    tarjeta completa."""
    import asyncio
    from finance.bna_visa_pdf_parser import (
        detectar_tipo as _detectar_tipo, detectar_titular, parsear_bloques,
        detectar_vencimiento, detectar_saldo_actual, detectar_cierre, detectar_resumen_nro,
        detectar_proximo_cierre, detectar_proximo_vencimiento,
    )

    texto = await asyncio.to_thread(extraer_texto_pdf, contenido)
    if not _detectar_tipo(texto):
        raise ValueError("No reconocí este PDF como un resumen de Visa del Banco Nación.")

    titular = detectar_titular(texto)
    bloques_todos = parsear_bloques(texto)

    # cierre se detecta ACÁ (4-sep-26, reordenado) para que _mes_bucket_bna
    # lo use directo en vez de adivinar por card_statements -- ver su
    # docstring para el bug real que esto arregla. Es un regex puro sobre
    # `texto`, no depende de nada resuelto más abajo; se reusa tal cual en
    # el upsert de VENCIMIENTOS de más abajo (Fase 3), sin volver a
    # detectarlo.
    cierre = detectar_cierre(texto)
    if not cierre:
        cierre = await _resolver_campo_faltante(
            campo="fecha_cierre", texto=texto, banco="VISA", titular_user_id=titular_user_id,
            card_signatures_store=card_signatures_store, claude_service=claude_service,
            registro=CAMPOS_APRENDIBLES_MASTER["fecha_cierre"],
        )
    cierre_date = date(2000 + cierre["anio"], cierre["mes"], cierre["dia"]) if cierre else None

    # mes_str se calcula ANTES de resolver bloques (26-ago-26, reordenado
    # otra vez: `marcar_card_pendiente` -- ver el loop de abajo -- necesita
    # el bucket para poder escribir el lump-sum RETROACTIVO cuando se tagea
    # después, ver tagear_card_signature) -- ya se calculaba antes de
    # clasificar por otro motivo (_resolver_contra_mails_bna, Fase 5 más
    # abajo, también lo necesita). `fechas_todas` sale de TODOS los bloques
    # (no solo los propios), no depende de haber resuelto nada todavía --
    # solo se usa si `cierre_date` no está disponible (ver _mes_bucket_bna).
    fechas_todas = [
        date(2000 + c["anio"], c["mes"], c["dia"]) for b in bloques_todos for c in b["consumos"]
    ]
    mes_str = await _mes_bucket_bna(sheets_service, "Visa", fechas_todas, cierre=cierre_date)

    bloques_propios, bloques_adicionales, pendientes_clasificar = [], [], []
    for b in bloques_todos:
        persona_user_id = (
            await card_signatures_store.resolver_card_signature(titular_user_id, "VISA", b["tarjeta"])
            if titular_user_id else None
        )
        if persona_user_id is None:
            pendientes_clasificar.append({
                "banco": "VISA", "identificador": b["tarjeta"],
                "nombre_pdf": b["nombre"], "monto_texto": b["total_texto"],
            })
            if titular_user_id:
                await card_signatures_store.marcar_card_pendiente(
                    titular_user_id, "VISA", b["tarjeta"], b["nombre"], b["total_texto"], mes_str)
        elif persona_user_id == titular_user_id:
            bloques_propios.append(b)
        else:
            bloques_adicionales.append((persona_user_id, b))

    consumos = [
        {**c, "tarjeta": b["tarjeta"]}
        for b in bloques_propios
        for c in b["consumos"]
    ]

    total_declarado_num = sum(sheets_service.limpiar_numero(b["total_texto"]) for b in bloques_propios)
    suma_parseada = sum(sheets_service.limpiar_numero(c["monto_texto"]) for c in consumos)
    # Devoluciones sueltas con comprobante (ej. devolución parcial de
    # CotoDigital): el banco ya las restó en "Total Consumos" del bloque,
    # pero no se itemizan -- bug real, nov-26: sin esto la reconciliación
    # se descuadraba en el importe exacto de la devolución. Mismo criterio
    # que descuentos_sueltos de Mastercard (ver procesar_pdf_bna_master).
    creditos_sueltos = sum(
        sheets_service.limpiar_numero(cr["monto_texto"])
        for b in bloques_propios for cr in b.get("creditos_sueltos", [])
    )
    reconciliado = abs((suma_parseada - creditos_sueltos) - total_declarado_num) <= TOLERANCIA_RECONCILIACION

    # referencia+flag (sin separador) para que el Nro Op resultante (mismo
    # criterio que webapp/backend/main.py::aceptar_movimiento, que lo saca
    # del sufijo del id) matchee la convención histórica de GASTOS TC/
    # CUOTAS -- bug real, ver docstring de finance/bna_visa_pdf_parser.py.
    id_base = lambda c: f"pdf-bna-visa-{c['tarjeta']}-{c['referencia']}{c['flag']}"
    nro_op_fn = lambda c: f"{c['referencia']}{c['flag']}"
    id_fn = await _id_fn_visa_debitos_repetidos(sheets_service, consumos, mes_str, id_base)

    # Antes de Fase 5/6: descarta lo que Martin ya cargó a mano en GASTOS
    # BOT (bug real "Merpago*1xcombostackertri"/"Rappi", 24-ago-26) --
    # ver _filtrar_ya_en_gastos_bot. Conserva `consumos` para la
    # reconciliación y el resultado, pero sólo la lista filtrada avanza a
    # las escrituras Postgres.
    consumos_sin_gastos_bot = await _filtrar_ya_en_gastos_bot(
        sheets_service, consumos, mes_str)

    # Fase 5 (24-ago-26): lo que ya se resolvió por mail durante el mes va
    # directo a GASTOS TC, no vuelve a pasar por Registros -- ver
    # _resolver_contra_mails_bna.
    consumos_a_revisar, resueltos_por_mail = await _resolver_contra_mails_bna(
        sheets_service, "VISA", mes_str, consumos_sin_gastos_bot,
        id_fn=id_fn, actor_email=actor_email)
    # Fase 6 (24-ago-26): lo que Fase 5 no resolvió pero es continuación de
    # una cuota ya trackeada (cuota_actual > 1) también va directo, con la
    # categoría que ya tiene en GASTOS TC de un mes anterior -- ver
    # _resolver_contra_cuotas_existentes.
    consumos_a_revisar, resueltos_por_cuota = await _resolver_contra_cuotas_existentes(
        sheets_service, "VISA", mes_str, consumos_a_revisar,
        nro_op_fn=nro_op_fn, id_fn=id_fn, actor_email=actor_email)

    n_registrados = await _clasificar_y_registrar(
        consumos_a_revisar, "BNA_VISA", sheets_service, claude_service, diccionario_bot,
        id_fn=id_fn,
        fecha_fn=lambda c: f"{c['dia']:02d}/{c['mes']:02d}/20{c['anio']:02d}",
    )

    # SALDO ACTUAL real del header del PDF -- NO la suma de "Total Consumos"
    # por bloque, que no incluye los cargos que el banco agrega después de
    # sumarlos (intereses, IVA, percepciones): bug real, ago-25, el bruto de
    # CARGAS MANUALES quedaba ~$17.000 por debajo del resumen real. Sin
    # match (el PDF cambió de formato), no se inventa un número -- no se
    # escribe nada, se loguea (mismo criterio que el resto del módulo).
    saldo_actual_texto = detectar_saldo_actual(texto)
    if not saldo_actual_texto:
        logger.error("pdf_estado_cuenta: no encontré el SALDO ACTUAL en el PDF de Visa, no actualizo el bruto")
    saldo_actual_num = sheets_service.limpiar_numero(saldo_actual_texto) if saldo_actual_texto else None
    bruto_mes = await _actualizar_bruto_cargas_manuales(sheets_service, "Visa", saldo_actual_num, mes_str)
    # RESUMEN y CATEGORÍAS se calculan desde transactions/manual_charges;
    # CUOTAS se calcula desde transaction_installments. No se crean columnas
    # ni filas auxiliares en las hojas legacy.
    resumen_actualizado = bool(bruto_mes)
    categorias_actualizada = True
    cuotas_actualizada = True
    cuotas_nuevas = []

    adicionales_resueltos = []
    for persona_user_id, b in bloques_adicionales:
        nombre_corto = await card_signatures_store.nombre_persona(titular_user_id, persona_user_id)
        if nombre_corto:
            adicionales_resueltos.append((nombre_corto, b["total_texto"], persona_user_id))
    familia_cargada = await _registrar_familia_lump_sum(
        sheets_service, "VISA", mes_str, adicionales_resueltos, actor_email=actor_email)
    if pendientes_clasificar:
        logger.info(
            f"pdf_estado_cuenta: {len(pendientes_clasificar)} tarjeta(s) sin clasificar en Visa -- "
            f"{[p['identificador'] for p in pendientes_clasificar]}")

    # resumen_nro/cierre (26-ago-26): igual que Mastercard, con fallback a
    # Claude si el regex conocido no matchea -- ver CAMPOS_APRENDIBLES_MASTER
    # (nombre histórico, las instrucciones son genéricas para ambos bancos).
    resumen_nro = detectar_resumen_nro(texto)
    if not resumen_nro:
        resumen_nro = await _resolver_campo_faltante(
            campo="resumen_nro", texto=texto, banco="VISA", titular_user_id=titular_user_id,
            card_signatures_store=card_signatures_store, claude_service=claude_service,
            registro=CAMPOS_APRENDIBLES_MASTER["resumen_nro"],
        )
    # cierre (incluido el fallback aprendido/Claude) ya se resolvió más arriba
    # y se reutiliza acá para el mismo bucket y el upsert de VENCIMIENTOS.
    vencimiento = detectar_vencimiento(texto)
    vencimiento_actualizado = await _actualizar_vencimiento(
        sheets_service, "Visa", vencimiento, saldo_actual_num, mes_str,
        cierre=cierre, proximo_cierre=detectar_proximo_cierre(texto),
        proximo_vencimiento=detectar_proximo_vencimiento(texto))

    campos_completos = campos_completos_visa(
        texto, titular=titular, bloques_todos=bloques_todos, resumen_nro=resumen_nro,
        vencimiento=vencimiento, cierre=cierre,
        saldo_actual_num=saldo_actual_num, consumos=consumos, reconciliado=reconciliado,
        sheets_service=sheets_service,
    )
    if not all(campos_completos.values()):
        faltantes = [k for k, v in campos_completos.items() if not v]
        logger.warning(f"pdf_estado_cuenta: Visa, checklist incompleto -- falta {faltantes}")

    return {
        "tipo": "VISA", "titular": titular, "consumos": n_registrados,
        "total_declarado": total_declarado_num, "total_parseado": suma_parseada,
        "reconciliado": reconciliado, "bruto_cargas_manuales_mes": bruto_mes,
        "familia_lump_sum": familia_cargada, "pendientes_clasificar": pendientes_clasificar,
        "categorias_actualizada": categorias_actualizada, "cuotas_actualizada": cuotas_actualizada,
        "resumen_actualizado": resumen_actualizado, "vencimiento_actualizado": vencimiento_actualizado,
        "cuotas_nuevas": cuotas_nuevas, "resueltos_por_mail": resueltos_por_mail,
        "resueltos_por_cuota": resueltos_por_cuota,
        "campos_completos": campos_completos, "todo_reconocido": all(campos_completos.values()),
        "mes": mes_str, "fecha_vencimiento": _fecha_pdf_iso(vencimiento),
        "fecha_cierre": _fecha_pdf_iso(cierre), "saldo_actual": saldo_actual_num,
    }


async def procesar_pdf_bna_master(
    contenido: bytes, sheets_service, claude_service, diccionario_bot: dict,
    titular_user_id: Optional[str] = None, card_signatures_store=None,
    actor_email: Optional[str] = None,
) -> dict:
    """Mastercard del Banco Nación (Martin) -- ver
    finance/bna_master_pdf_parser.py. La financiación Plan V (si Papá la
    tiene activa) entra en el TOTAL TITULAR del PDF pero nunca se
    itemiza -- se descuenta del total declarado antes de reconciliar,
    para no marcar como error algo esperable."""
    import asyncio
    from finance.bna_master_pdf_parser import (
        detectar_tipo as _detectar_tipo, detectar_titular as _detectar_titular,
        detectar_total_titular, detectar_resumen_nro, total_financiacion_plan_v,
        total_descuentos_sueltos, parsear_consumos as _parsear_consumos,
        parsear_bloques_adicionales,
        detectar_vencimiento, detectar_saldo_actual, detectar_cierre, detectar_proximo_cierre,
        detectar_proximo_vencimiento,
    )
    from finance.utils import norm as _norm

    texto = await asyncio.to_thread(extraer_texto_pdf, contenido)
    if not _detectar_tipo(texto):
        raise ValueError("No reconocí este PDF como un resumen de Mastercard del Banco Nación.")

    titular = _detectar_titular(texto)
    # resumen_nro (Etapa 2, 25-ago-26): se resuelve ACÁ, antes de armar
    # id_fn -- si se resolviera recién al final (junto al resto del
    # checklist) los consumos ya se habrían registrado con resumen_nro="0",
    # demasiado tarde para corregirlo.
    resumen_nro_crudo = detectar_resumen_nro(texto)
    if not resumen_nro_crudo:
        resumen_nro_crudo = await _resolver_campo_faltante(
            campo="resumen_nro", texto=texto, banco="MC", titular_user_id=titular_user_id,
            card_signatures_store=card_signatures_store, claude_service=claude_service,
            registro=CAMPOS_APRENDIBLES_MASTER["resumen_nro"],
        )
    resumen_nro_resuelto = bool(resumen_nro_crudo)
    resumen_nro_crudo = resumen_nro_crudo or "0"

    # resumen_nro CANÓNICO (1-sep-26, generaliza el caso puntual "0" de
    # abajo a cualquier variante): resumen_nro se re-extrae en cada lectura
    # del PDF y el fallback a Claude no es determinístico -- dos lecturas
    # del MISMO PDF pueden extraer valores distintos. La huella es un hash
    # del TEXTO completo del PDF (no de campos de header sueltos, que
    # pueden fallar su propia extracción, y que dos resúmenes DISTINTOS con
    # el mismo cierre/vencimiento/total podrían compartir por casualidad):
    # identifica que es literalmente el mismo archivo, nunca dos resúmenes
    # reales distintos. fijar_resumen_nro_canonico es un upsert atómico
    # (INSERT ... ON CONFLICT DO UPDATE ... RETURNING) -- el primer
    # resumen_nro que gana la carrera es el canónico para siempre, incluso
    # con dos lecturas concurrentes del mismo PDF.
    resumen_nro_canonico = None
    if titular_user_id:
        texto_hash = hashlib.sha256(texto.encode("utf-8")).hexdigest()
        if resumen_nro_resuelto:
            resumen_nro_canonico = await card_signatures_store.fijar_resumen_nro_canonico(
                titular_user_id, texto_hash, resumen_nro_crudo)
        else:
            resumen_nro_canonico = await card_signatures_store.resolver_resumen_nro_canonico(
                titular_user_id, texto_hash)

    resumen_nro = resumen_nro_canonico or resumen_nro_crudo
    # Legado a remapear: el "0" de un fallback fallido en una lectura
    # anterior (siempre que ESTA lectura sí resolvió algo real), y el
    # resumen_nro CRUDO de esta lectura si perdió la carrera contra un
    # canónico ya fijado antes. migrar_external_ref es un no-op si esa
    # fila no existe -- probar ambos candidatos es seguro (ver
    # guardar_gasto_tc_postgres).
    legados = []
    if resumen_nro_resuelto and resumen_nro != "0":
        legados.append("0")
    if resumen_nro_crudo != resumen_nro:
        legados.append(resumen_nro_crudo)
    legados = [l for l in dict.fromkeys(legados) if l != resumen_nro]
    external_ref_legado_fn = (
        (lambda c, _legados=legados: [f"pdf-bna-master-{l}-{c['cupon']}" for l in _legados])
        if legados else None
    )
    consumos = _parsear_consumos(texto)

    total_declarado_texto = detectar_total_titular(texto)
    total_declarado_num = sheets_service.limpiar_numero(total_declarado_texto) if total_declarado_texto else None
    plan_v = round(total_financiacion_plan_v(texto))
    # Descuentos sueltos (ej. "DTO.VER"): entran en TOTAL TITULAR pero
    # parsear_consumos los descarta (no son un gasto a clasificar) --
    # bug real, oct-26: sin esto la reconciliación se descuadraba en el
    # importe exacto del descuento. Mismo criterio que plan_v.
    descuentos_sueltos = round(total_descuentos_sueltos(texto))
    suma_parseada = sum(sheets_service.limpiar_numero(c["monto_texto"]) for c in consumos)
    reconciliado = (
        total_declarado_num is not None
        and abs((suma_parseada + descuentos_sueltos) - (total_declarado_num - plan_v)) <= TOLERANCIA_RECONCILIACION
    )

    # cierre se detecta ACÁ (4-sep-26, reordenado, mismo motivo que Visa --
    # ver docstring de _mes_bucket_bna) para que el bucket use el cierre
    # REAL de este PDF en vez de adivinar por card_statements. Se reusa tal
    # cual en el upsert de VENCIMIENTOS de más abajo (Fase 3).
    cierre = detectar_cierre(texto)
    if not cierre:
        cierre = await _resolver_campo_faltante(
            campo="fecha_cierre", texto=texto, banco="MC", titular_user_id=titular_user_id,
            card_signatures_store=card_signatures_store, claude_service=claude_service,
            registro=CAMPOS_APRENDIBLES_MASTER["fecha_cierre"],
        )
    cierre_date = date(2000 + cierre["anio"], cierre["mes"], cierre["dia"]) if cierre else None

    # Bucket a partir de las fechas del titular -- a diferencia de Visa,
    # el PDF de Master no imprime consumos itemizados de los adicionales
    # (solo el total lump por bloque, ver parsear_bloques_adicionales),
    # así que no hay fecha propia de ellos para sumar al cálculo. Se
    # calcula ANTES de clasificar (a diferencia del orden original) porque
    # _resolver_contra_mails_bna lo necesita para cruzar contra MAILS_BNA --
    # solo se usa si `cierre_date` no está disponible (ver _mes_bucket_bna).
    fechas_titular = [date(2000 + c["anio"], c["mes"], c["dia"]) for c in consumos]
    mes_str = await _mes_bucket_bna(sheets_service, "Mastercard", fechas_titular, cierre=cierre_date)

    id_fn = lambda c: f"pdf-bna-master-{resumen_nro}-{c['cupon']}"
    nro_op_fn = lambda c: c["cupon"]

    # Antes de Fase 5/6: ver docstring en procesar_pdf_bna_visa.
    consumos_sin_gastos_bot = await _filtrar_ya_en_gastos_bot(
        sheets_service, consumos, mes_str)

    # Fase 5 (24-ago-26): lo que ya se resolvió por mail durante el mes va
    # directo a GASTOS TC, no vuelve a pasar por Registros -- ver
    # _resolver_contra_mails_bna. Mastercard no imprime la tarjeta por
    # consumo en el PDF, así que ese filtro extra queda deshabilitado acá
    # (c.get("tarjeta") es None para todos).
    consumos_a_revisar, resueltos_por_mail = await _resolver_contra_mails_bna(
        sheets_service, "MC", mes_str, consumos_sin_gastos_bot,
        id_fn=id_fn, actor_email=actor_email,
        external_ref_legado_fn=external_ref_legado_fn)
    # Fase 6 (24-ago-26): ver docstring en procesar_pdf_bna_visa.
    consumos_a_revisar, resueltos_por_cuota = await _resolver_contra_cuotas_existentes(
        sheets_service, "MC", mes_str, consumos_a_revisar,
        nro_op_fn=nro_op_fn, id_fn=id_fn, actor_email=actor_email,
        external_ref_legado_fn=external_ref_legado_fn)

    n_registrados = await _clasificar_y_registrar(
        consumos_a_revisar, "BNA_MASTERCARD", sheets_service, claude_service, diccionario_bot,
        id_fn=id_fn,
        fecha_fn=lambda c: f"{c['dia']:02d}/{c['mes']:02d}/20{c['anio']:02d}",
    )

    # SALDO ACTUAL real del header del PDF -- NO "TOTAL TITULAR" (bug real,
    # ago-25: TOTAL TITULAR no incluye adicionales, saldo pendiente
    # arrastrado ni intereses/IVA/percepciones, dejaba el bruto de CARGAS
    # MANUALES muy por debajo del resumen real -- ver detectar_saldo_actual).
    # Sin match, Etapa 2 intenta el fallback antes de rendirse -- recién ahí
    # se loguea y no se actualiza el bruto (nunca se inventa un número).
    saldo_actual_texto = detectar_saldo_actual(texto)
    if not saldo_actual_texto:
        saldo_actual_texto = await _resolver_campo_faltante(
            campo="saldo_actual", texto=texto, banco="MC", titular_user_id=titular_user_id,
            card_signatures_store=card_signatures_store, claude_service=claude_service,
            registro=CAMPOS_APRENDIBLES_MASTER["saldo_actual"],
        )
    if not saldo_actual_texto:
        logger.error("pdf_estado_cuenta: no encontré el SALDO ACTUAL en el PDF de Mastercard, no actualizo el bruto")
    saldo_actual_num = sheets_service.limpiar_numero(saldo_actual_texto) if saldo_actual_texto else None
    bruto_mes = await _actualizar_bruto_cargas_manuales(sheets_service, "Mastercard", saldo_actual_num, mes_str)
    resumen_actualizado = bool(bruto_mes)
    categorias_actualizada = True
    cuotas_actualizada = True

    vencimiento = detectar_vencimiento(texto)
    if not vencimiento:
        vencimiento = await _resolver_campo_faltante(
            campo="fecha_vencimiento", texto=texto, banco="MC", titular_user_id=titular_user_id,
            card_signatures_store=card_signatures_store, claude_service=claude_service,
            registro=CAMPOS_APRENDIBLES_MASTER["fecha_vencimiento"],
        )
    cuotas_nuevas = []

    # cierre (incluido el fallback aprendido/Claude) ya se resolvió más arriba
    # y se reutiliza acá para el mismo bucket y el upsert de VENCIMIENTOS.
    vencimiento_actualizado = await _actualizar_vencimiento(
        sheets_service, "Mastercard", vencimiento, saldo_actual_num, mes_str,
        cierre=cierre, proximo_cierre=detectar_proximo_cierre(texto),
        proximo_vencimiento=detectar_proximo_vencimiento(texto))

    # A diferencia de Visa, Mastercard YA distingue titular de adicional en
    # el propio texto del PDF ("TOTAL TITULAR" vs "TOTAL ADICIONAL") -- eso
    # no cambia. card_signatures solo resuelve DE QUIÉN es cada bloque
    # "TOTAL ADICIONAL" (identificador = nombre truncado normalizado, o un
    # número suelto si el adicional ya no tiene tarjeta propia).
    adicionales_resueltos, pendientes_clasificar = [], []
    for b in parsear_bloques_adicionales(texto):
        identificador = _norm(b["nombre"]).strip()
        persona_user_id = (
            await card_signatures_store.resolver_card_signature(titular_user_id, "MC", identificador)
            if titular_user_id else None
        )
        if persona_user_id is None:
            pendientes_clasificar.append({
                "banco": "MC", "identificador": identificador,
                "nombre_pdf": b["nombre"], "monto_texto": b["total_texto"],
            })
            if titular_user_id:
                await card_signatures_store.marcar_card_pendiente(
                    titular_user_id, "MC", identificador, b["nombre"], b["total_texto"], mes_str)
            continue
        nombre_corto = await card_signatures_store.nombre_persona(titular_user_id, persona_user_id)
        if nombre_corto:
            adicionales_resueltos.append((nombre_corto, b["total_texto"], persona_user_id))
    familia_cargada = await _registrar_familia_lump_sum(
        sheets_service, "MC", mes_str, adicionales_resueltos, actor_email=actor_email)
    if pendientes_clasificar:
        logger.info(
            f"pdf_estado_cuenta: {len(pendientes_clasificar)} adicional(es) sin clasificar en Mastercard -- "
            f"{[p['identificador'] for p in pendientes_clasificar]}")

    campos_completos = campos_completos_master(
        texto, titular=titular, resumen_nro=resumen_nro, vencimiento=vencimiento,
        cierre=cierre, saldo_actual_num=saldo_actual_num, consumos=consumos,
        reconciliado=reconciliado, sheets_service=sheets_service,
    )
    if not all(campos_completos.values()):
        faltantes = [k for k, v in campos_completos.items() if not v]
        logger.warning(f"pdf_estado_cuenta: Mastercard, checklist incompleto -- falta {faltantes}")

    return {
        "tipo": "MASTERCARD", "titular": titular, "consumos": n_registrados,
        "total_declarado": total_declarado_num, "total_parseado": suma_parseada,
        "reconciliado": reconciliado, "bruto_cargas_manuales_mes": bruto_mes,
        "familia_lump_sum": familia_cargada, "pendientes_clasificar": pendientes_clasificar,
        "categorias_actualizada": categorias_actualizada, "cuotas_actualizada": cuotas_actualizada,
        "resumen_actualizado": resumen_actualizado, "vencimiento_actualizado": vencimiento_actualizado,
        "cuotas_nuevas": cuotas_nuevas, "resueltos_por_mail": resueltos_por_mail,
        "resueltos_por_cuota": resueltos_por_cuota,
        "campos_completos": campos_completos, "todo_reconocido": all(campos_completos.values()),
        "mes": mes_str, "fecha_vencimiento": _fecha_pdf_iso(vencimiento),
        "fecha_cierre": _fecha_pdf_iso(cierre),
    }


async def procesar_pdf_mp(
    contenido: bytes, sheets_service, claude_service, diccionario_bot: dict,
    actor_email: Optional[str] = None,
) -> dict:
    """Mercado Pago (Martin) -- ver finance/mp_pdf_parser.py. El PDF trae
    día y mes de cada consumo (y del vencimiento) SIN año -- se infiere
    el año más cercano al momento de procesar el PDF (1-sep-26: usar
    siempre el año calendario actual pisaba en silencio la carga manual
    "Tarjeta MP" de un año atrás al procesar el resumen de diciembre,
    cuyo vencimiento cae en enero del año que viene -- ver
    _inferir_anio_cercano y _actualizar_bruto_mp, `/pagos` calcula la
    obligación de MP desde esa carga manual, no desde VENCIMIENTOS, así
    que no era "solo una alerta informativa" como decía este docstring
    antes). Esto permite deduplicar contra el movimiento detectado
    previamente por el watcher."""
    import asyncio
    from finance.utils import MESES
    from finance.mp_pdf_parser import (
        detectar_tipo as _detectar_tipo, detectar_titular as _detectar_titular,
        detectar_total_consumos, parsear_consumos as _parsear_consumos,
        detectar_vencimiento as _detectar_vencimiento_mp,
        detectar_proximo_cierre as _detectar_proximo_cierre_mp,
        detectar_proximo_vencimiento as _detectar_proximo_vencimiento_mp,
    )

    texto = await asyncio.to_thread(extraer_texto_pdf, contenido)
    if not _detectar_tipo(texto):
        raise ValueError("No reconocí este PDF como un resumen de Mercado Pago.")

    titular = _detectar_titular(texto)
    consumos = _parsear_consumos(texto)

    total_declarado_texto = detectar_total_consumos(texto)
    total_declarado_num = sheets_service.limpiar_numero(total_declarado_texto) if total_declarado_texto else None
    suma_parseada = sum(sheets_service.limpiar_numero(c["monto_texto"]) for c in consumos)
    reconciliado = (
        total_declarado_num is not None
        and abs(suma_parseada - total_declarado_num) <= TOLERANCIA_RECONCILIACION
    )

    def _detalle_mp(c, categoria):
        base = _detalle_consumo(c["comercio"], c["cuota_actual"], c["cuotas"], categoria)
        return f"{base} ({c['dia']:02d}/{MESES[c['mes'] - 1]})"

    ahora = date.today()

    def _id_mp(c):
        # Sufijo -c{n} en la cuota 2/N+ (9-dic-26) por si MP repite el número
        # de operación entre cuotas: sin él, la 2/N chocaría con la identidad
        # de la 1/N ya cargada. En Femmto dic-26 la 2/2 trajo otro número, así
        # que no se puede deducir el id de una cuota futura desde la 1/N. La
        # 1/N y lo que no es cuota conservan el id de siempre.
        base = f"pdf-mp-{c['operacion']}"
        if _es_plan_cuotas_estructurado(c) and c["cuota_actual"] >= 2:
            return f"{base}-c{c['cuota_actual']}"
        return base

    def _fecha_mp_obj(c):
        try:
            anio = _inferir_anio_cercano(c["dia"], c["mes"], ahora)
            return date(anio, c["mes"], c["dia"])
        except (TypeError, ValueError):
            return None

    def _fecha_mp(c):
        fecha = _fecha_mp_obj(c)
        return fecha.strftime("%d/%m/%Y") if fecha else ""

    # Vencimiento ANTES de clasificar/registrar (10-sep-26, reordenado para
    # _reconciliar_cuotas_mp: el plan de cuotas necesita el mes de
    # vencimiento del resumen como due_period -- mismo criterio que ya usa
    # Fase 5/6 para mail, ver guardar_gasto_tc_postgres). El resto del
    # comportamiento (actualizar bruto/vencimiento) sigue igual, solo
    # movido más arriba.
    bruto_mes = None
    resumen_actualizado = False
    vencimiento_actualizado = False
    mes_str_venc = None
    anio_venc = None
    vencimiento_periodo = None
    venc = _detectar_vencimiento_mp(texto)
    if venc:
        anio_venc = _inferir_anio_cercano(venc["dia"], venc["mes"], ahora)
        mes_str_venc = f"{MESES[venc['mes'] - 1]}-{str(anio_venc)[2:]}"
        vencimiento_periodo = date(anio_venc, venc["mes"], 1)
        if total_declarado_num:
            bruto_mes = await _actualizar_bruto_mp(
                sheets_service, total_declarado_num, mes_str_venc, actor_email)
            resumen_actualizado = bool(bruto_mes)
            # Sin año en el PDF: el próximo ciclo cae después del vencimiento
            # actual, así que solo cambia de año si el mes "da la vuelta".
            def _con_anio(f):
                return {**f, "anio": (anio_venc + (f["mes"] < venc["mes"])) % 100} if f else None
            vencimiento_actualizado = await _actualizar_vencimiento(
                sheets_service, "MP", {**venc, "anio": anio_venc % 100}, total_declarado_num, mes_str_venc,
                proximo_cierre=_con_anio(_detectar_proximo_cierre_mp(texto)),
                proximo_vencimiento=_con_anio(_detectar_proximo_vencimiento_mp(texto)))

    await _reconciliar_cuotas_mp(consumos, _fecha_mp_obj, vencimiento_periodo, actor_email)

    n_registrados = await _clasificar_y_registrar(
        consumos, "MP_PDF", sheets_service, claude_service, diccionario_bot,
        id_fn=_id_mp,
        fecha_fn=_fecha_mp,
        detalle_fn=_detalle_mp,
        cuota_siguiente_es_cargo_nuevo=True,
    )

    return {
        "tipo": "MP", "titular": titular, "consumos": n_registrados,
        "total_declarado": total_declarado_num, "total_parseado": suma_parseada,
        "reconciliado": reconciliado,
        "bruto_cargas_manuales_mes": bruto_mes,
        "resumen_actualizado": resumen_actualizado,
        "vencimiento_actualizado": vencimiento_actualizado,
        "mes": mes_str_venc,
        "fecha_vencimiento": _fecha_pdf_iso(
            {**venc, "anio": anio_venc} if venc else None),
        "fecha_cierre": None,
    }


async def procesar_pdf_resumen(
    contenido: bytes, sheets_service, claude_service, diccionario_bot: dict,
    titular_user_id: Optional[str] = None, card_signatures_store=None,
    actor_email: Optional[str] = None,
) -> dict:
    """Detecta automáticamente cuál de los 4 formatos es el PDF (Santander,
    Visa/Mastercard del BNA, o Mercado Pago) y lo procesa con el parser
    correspondiente -- un solo endpoint/botón para cualquier resumen,
    sea de Martin o de un usuario secundario (ago-14, pedido de Martin:
    "que sea un único ingreso para cualquier tipo de resumen"). Antes
    eran dos endpoints separados (Santander vs. BNA/MP) -- unificados acá
    porque el auto-detect por contenido ya existía para 3 de los 4
    formatos, sumar el cuarto es la misma idea sin necesidad de que el
    usuario elija banco a mano.

    Orden de la cadena a propósito: BNA Visa/Mastercard y MP van ANTES
    que Santander. El detector de Santander original (finance/santander_
    pdf_parser.py) matchea con un simple `\\bVISA\\b` sin ancla de banco --
    el de BNA Visa exige además el label "TITULAR DE CUENTA" (ver su propio
    docstring: "para no confundirse con el Visa de otro banco, ej.
    Santander"), así que si Santander se chequeara primero, cualquier
    resumen Visa del BNA se clasificaría mal (bug real encontrado al
    unificar, ago-14: tipo quedaba "VISA" pero titular/consumos salían
    del parser equivocado). Santander queda último, como fallback de lo
    que ningún detector más específico reconoció -- ver
    _detectar_formato_santander para la lista de formatos de Santander
    probados ahí adentro (el banco ya cambió de plantilla una vez, sep-26,
    ver santander_pdf_parser_v2)."""
    import asyncio
    from finance.bna_visa_pdf_parser import detectar_tipo as _detectar_visa
    from finance.bna_master_pdf_parser import detectar_tipo as _detectar_master
    from finance.mp_pdf_parser import detectar_tipo as _detectar_mp

    texto = await asyncio.to_thread(extraer_texto_pdf, contenido)
    if _detectar_visa(texto):
        return await procesar_pdf_bna_visa(
            contenido, sheets_service, claude_service, diccionario_bot,
            titular_user_id, card_signatures_store, actor_email)
    if _detectar_master(texto):
        return await procesar_pdf_bna_master(
            contenido, sheets_service, claude_service, diccionario_bot,
            titular_user_id, card_signatures_store, actor_email)
    if _detectar_mp(texto):
        return await procesar_pdf_mp(
            contenido, sheets_service, claude_service, diccionario_bot,
            actor_email=actor_email)
    if _detectar_formato_santander(texto)[0]:
        return await procesar_pdf_santander(contenido, sheets_service, claude_service, diccionario_bot)
    raise ValueError("No reconocí este PDF como un resumen de Santander, Visa/Mastercard del BNA o Mercado Pago.")


async def enviar_pdf_para_revision(contenido: bytes, filename: str, email: str) -> bool:
    """PDF de un banco no soportado (ej. BBVA) + consentimiento explícito
    del usuario (webapp/backend/main.py::importar_pdf_resumen) -- se lo
    manda a Martin por Telegram para que sume soporte a ese banco (pedido
    ago-21: "los usuarios pueden subir el pdf y dar OK para que lo
    analicemos"). `telegram.Bot` funciona standalone sin
    Application/polling, mismo TELEGRAM_TOKEN que ya usa el bot -- no
    hace falta guardar el PDF en ningún lado, esto ES el almacenamiento.
    No bloqueante: si Telegram falla, el upload no se cae por eso."""
    import config
    from telegram import Bot

    if not config.TELEGRAM_TOKEN or not config.ALLOWED_USER_ID:
        logger.error("enviar_pdf_para_revision: falta TELEGRAM_TOKEN o ALLOWED_USER_ID")
        return False
    try:
        bot = Bot(token=config.TELEGRAM_TOKEN)
        await bot.send_document(
            chat_id=config.ALLOWED_USER_ID,
            document=contenido,
            filename=filename or "resumen.pdf",
            caption=(
                f"📄 PDF de un banco no reconocido, subido por {email or '?'} "
                "con su OK para analizarlo y sumar soporte a ese banco."
            ),
        )
        return True
    except Exception as e:
        logger.error(f"enviar_pdf_para_revision: no pude enviar a Telegram: {e}")
        return False
