# finance/bna_master_pdf_parser.py
"""Parser del PDF de resumen de Mastercard del Banco Nación (BNA, tarjeta
de Martin), armado a partir de un resumen real (ago-4) y REESCRITO
(24-ago-26) contra un segundo resumen real (ago-26) que reveló que el
formato asumido en ago-4 ya no aplica -- el parser viejo devolvía CERO
consumos contra este PDF real, en silencio, sin ningún error. Funciones
puras sobre texto ya extraído con pypdf -- mismo criterio que
finance/santander_pdf_parser.py y finance/bna_visa_pdf_parser.py.

Formato real (verificado contra la salida de pypdf de dos resúmenes
reales, ago-4 y ago-26 -- pypdf linealiza el layout distinto a como se ve
el PDF renderizado, y el layout en sí puede cambiar de un resumen a otro
del mismo banco; ante la duda, volcar `pypdf.PdfReader(...).pages[i].
extract_text()` de un PDF real antes de asumir un patrón):

- Dentro de "DETALLE DEL MES" (singular -- el ago-4 asumía "DETALLES",
  plural, que ya no aparece) cada renglón trae la FECHA AL PRINCIPIO:
  "{dia}-{mes}-{aa}{desc}[ {N}/{M}]{cupon}{monto}". A diferencia de lo
  asumido en ago-4, NO hay espacio garantizado entre ningún par de
  campos (fecha pegada a la descripción, cupón pegado al monto, etc.) --
  el regex de renglón no exige NINGÚN espacio, solo el orden y la forma
  de cada campo (cupón = exactamente 5 dígitos, ancla confiable para
  separar dónde termina la descripción/cuota y empieza el cupón+monto).
  Por eso se usa `finditer` sobre el tramo completo en vez de
  `splitlines()` + un regex por línea -- varias transacciones pueden
  quedar pegadas en una sola "línea" de texto, sin salto de línea entre
  medio, y splitlines() las perdía todas.
- Los montos NO siempre traen separador de miles (ej. "45678,90", no
  "45.678,90") -- a diferencia del resumen de ago-4. El patrón acepta
  ambas formas (con y sin separador) por si algún resumen futuro vuelve
  a incluirlo.
- Sólo el PRIMER tramo (antes de la primera "TOTAL TITULAR...") es del
  titular -- lo que sigue (otro "COMPRAS DEL MES"/"CUOTAS DEL MES" con su
  propio "TOTAL ADICIONAL...") es de un familiar adicional y no se
  itemiza (regla: familia en lump-sum, ver skill cargar-resumen-mati-
  sheets).
- El bloque "PLAN SDO.CUOTIF." / "PR.FINANCIACION" (financiación Plan V)
  NUNCA se itemiza aunque esté dentro del tramo del titular -- misma
  regla. No hay un resumen real a mano con Plan V activo para verificar
  este camino contra el formato nuevo (solo se pudo reconciliar el resto
  del parser); si aparece y la reconciliación no cierra, revisar esto
  primero.
- Líneas de consumo en USD (ej. "APPLE.COM/BILL(USA,USD,20,00)") no
  traen columna de PESOS -- el único monto es en DÓLARES, no en pesos.
  Se descartan (no hay con qué registrarlas en pesos sin inventar un
  tipo de cambio) -- se detectan por el texto "USD" dentro de la
  descripción ya capturada (no se puede buscar "en la línea", ya no hay
  líneas confiables).
- "Pares que se anulan" (mismo comercio, mismo importe, signo opuesto --
  ej. "MERPAGO*JUEGOSMALDON 06/06" +6.744,44 y su reverso -6.744,44 al
  día siguiente, visto en un PDF real): si sólo se descarta el negativo
  (crédito) y se deja el positivo, la reconciliación contra "TOTAL
  TITULAR" queda descuadrada en el importe del par -- se excluyen AMBOS
  lados del par antes de registrar nada (mismo criterio que ya pedía la
  skill cargar-resumen-mati-sheets para este caso).
"""
import re
from typing import Optional

from finance.utils import MESES

_MESES_NUM = {m: i + 1 for i, m in enumerate(MESES)}
_MESES_NUM["set"] = 9  # variante vieja de septiembre (ver santander_pdf_parser)

# Con separador de miles ("1.111.222,33") O sin él ("45678,90") -- el
# resumen de ago-26 no lo trae, el de ago-4 sí lo traía.
_RE_MONTO = r"-?\d{1,3}(?:\.\d{3})*,\d{2}|-?\d+,\d{2}"
# Ago-26 (2do resumen real, "v2"): fecha PRIMERO, comercio después --
# "02-Jun-26KIOSCO CENTRO000101000,00". Confirmado contra 2 resúmenes
# reales (ago-4 y ago-26).
_RE_LINEA_FECHA_PRIMERO = re.compile(
    rf"(?P<dia>\d{{2}})-(?P<mes>[a-zé]{{3,4}})\.?-(?P<anio>\d{{2}})"
    rf"(?P<desc>.+?)"
    rf"(?:\s*(?P<cuota_n>\d{{2}})/(?P<cuota_total>\d{{2}}))?"
    rf"\s*(?P<cupon>\d{{5}})\s*(?P<monto>{_RE_MONTO})",
    re.IGNORECASE,
)
# Ago-26 (3er resumen real, "2026.08 Master.pdf", encontrado 25-ago-26):
# el MISMO banco linealiza un resumen de otro mes al revés -- comercio
# PRIMERO, fecha después: "EMOVA SUBTE22-jul.-26 05035 1.621,00". Con
# _RE_LINEA_FECHA_PRIMERO sola, el grupo "desc" quedaba vacío para estas
# líneas (el regex igual "matcheaba" arrancando en la fecha, dejando el
# comercio real -- que está ANTES -- fuera del match): 29 movimientos
# reales quedaron PENDIENTE sin descripción, y el chequeo de duplicados
# (que compara por comercio) no los reconoció como ya cargados por mail
# semanas atrás. Mismo problema de fondo que ya documentado para MP/BNA
# Visa: pypdf linealiza el layout distinto según el PDF, no hay un único
# orden confiable -- se prueban los dos patrones y se toma, por cada
# cupón (ancla única e inequívoca en ambos formatos), el que dio la
# descripción más larga -- ver _lineas_consumo.
_RE_LINEA_COMERCIO_PRIMERO = re.compile(
    rf"(?P<desc>.+?)"
    rf"(?:\s*(?P<cuota_n>\d{{2}})/(?P<cuota_total>\d{{2}}))?"
    rf"(?P<dia>\d{{2}})-(?P<mes>[a-zé]{{3,4}})\.?-(?P<anio>\d{{2}})"
    rf"\s*(?P<cupon>\d{{5}})\s*(?P<monto>{_RE_MONTO})",
    re.IGNORECASE,
)
_RE_TITULAR = re.compile(rf"TOTAL TITULAR\s*(?P<nombre>.+?)\s*(?P<total>{_RE_MONTO})")
_RE_ADICIONAL = re.compile(rf"TOTAL ADICIONAL\s*(?P<nombre>.+?)\s*(?P<total>{_RE_MONTO})")
_RE_RESUMEN_NRO = re.compile(
    r"(?:Resumen:\s*|MASTERCARD[^\n]*\n\s*\d{3}-[\d-]+\n\s*)(\d{10,14})(?=\s*(?:\n|Estado de cuenta))",
    re.IGNORECASE,
)
# Formato viejo (ago-4): la fecha va PEGADA a la etiqueta, misma línea.
_RE_VENCIMIENTO = re.compile(
    r"Vencimiento actual\s*:\s*(?P<dia>\d{2})-(?P<mes>[A-Za-zé]{3,4})\.?-(?P<anio>\d{2})"
)
# pypdf linealiza el header en bloque "valores, después labels" (verificado
# ago-26: "...1.234.567,89\n123.400,00\nEstado de cuenta al:\nVencimiento
# actual:\nSaldo actual:   $\nPago Minimo:  $") -- el monto que precede a
# "Estado de cuenta al:" es siempre el SALDO ACTUAL real (titular+
# adicionales+intereses/IVA/percepciones), a diferencia de "TOTAL TITULAR"
# (bug real, ago-25: el bruto de CARGAS MANUALES quedaba muy por debajo del
# resumen real -- TOTAL TITULAR no incluye adicionales ni los cargos que el
# banco agrega después).
_RE_SALDO_ACTUAL = re.compile(
    rf"(?P<saldo>{_RE_MONTO})\s*\n{_RE_MONTO}\s*\nEstado de cuenta al:"
)
_RE_SALDO_ACTUAL_ETIQUETA = re.compile(
    rf"Saldo actual\s*:\s*\$?\s*(?P<saldo>(?:{_RE_MONTO}))",
    re.IGNORECASE,
)
_RE_CIERRE_ETIQUETA = re.compile(
    r"Estado de cuenta al\s*:\s*(?P<dia>\d{2})-(?P<mes>[A-Za-zé]{3,4})\.?-(?P<anio>\d{2})",
    re.IGNORECASE,
)
# Formato nuevo (25-ago-26, "2026.08 Master.pdf"): acá "Vencimiento actual"
# NO trae la fecha pegada -- el bloque completo linealiza como DOS fechas
# seguidas (cierre, vencimiento) y DOS montos (saldo, pago mínimo) ANTES de
# las 4 etiquetas correspondientes, en el mismo orden ("Estado de cuenta
# al:" = fecha de CIERRE, "Vencimiento actual:" = fecha de vencimiento --
# confirmado contra VENCIMIENTOS real de Martin, fecha_cierre 20/08/2026
# para el resumen con vencimiento 02/09/2026). _RE_VENCIMIENTO (arriba) no
# matcheaba nada acá y devolvía None en silencio -- VENCIMIENTOS nunca se
# actualizó para este resumen real hasta que se detectó armando el
# checklist de completitud.
_RE_HEADER_FECHAS = re.compile(
    rf"(?P<cierre_dia>\d{{2}})-(?P<cierre_mes>[a-zé]{{3,4}})\.?-(?P<cierre_anio>\d{{2}})\s*\n"
    rf"(?P<dia>\d{{2}})-(?P<mes>[a-zé]{{3,4}})\.?-(?P<anio>\d{{2}})\s*\n"
    # _RE_MONTO trae un "|" a nivel tope -- sin el grupo no-capturante acá
    # ese "|" corta TODO el regex en dos alternativas top-level (ninguna
    # de las dos con los grupos con nombre de arriba), y el match "exitoso"
    # sale vacío de fechas -- bug real, encontrado corriendo los tests
    # contra el fixture viejo (ago-4) antes de dar esto por bueno.
    rf"(?:{_RE_MONTO})\s*\n(?:{_RE_MONTO})\s*\nEstado de cuenta al:",
    re.IGNORECASE,
)
# Mismo formato nuevo: "Próximo Cierre:"/"Próximo Vencimiento:" tampoco traen
# la fecha pegada -- salen más abajo como "{U$S} {próximo cierre}\n{próximo
# vencimiento}\n{cierre anterior} Compras Anteriores:" ("12,34 19-nov.-26\n
# 02-dic.-26\n24-sep.-26 Compras Anteriores:") -- verificado (29-oct-26)
# contra los resúmenes reales de jun a oct-26.
_RE_PROXIMO_CIERRE = re.compile(
    r"(?P<dia>\d{2})-(?P<mes>[a-zé]{3,4})\.?-(?P<anio>\d{2})\s*\n"
    r"\s*(?P<vdia>\d{2})-(?P<vmes>[a-zé]{3,4})\.?-(?P<vanio>\d{2})\s*\n"
    r"\s*\d{2}-[a-zé]{3,4}\.?-\d{2}\s*Compras Anteriores",
    re.IGNORECASE,
)
_INICIO_DETALLE = ("DETALLES DEL MES", "DETALLE DEL MES")  # plural (ago-4) o singular (ago-26)


def detectar_tipo(texto: str) -> Optional[str]:
    return "MASTERCARD" if "MASTERCARD" in texto.upper() else None


def detectar_titular(texto: str) -> Optional[str]:
    m = _RE_TITULAR.search(texto)
    return m.group("nombre").strip() if m else None


def detectar_total_titular(texto: str) -> Optional[str]:
    """Monto en pesos que el propio PDF declara como total del titular
    (línea 'TOTAL TITULAR ...') -- para reconciliar contra la suma de lo
    parseado, mismo criterio que el resto de los importadores de PDF."""
    m = _RE_TITULAR.search(texto)
    return m.group("total") if m else None


def detectar_saldo_actual(texto: str) -> Optional[str]:
    """Monto en pesos que el propio PDF declara como SALDO ACTUAL (el
    número que precede al bloque de labels 'Estado de cuenta al:/
    Vencimiento actual:/Saldo actual: $/Pago Minimo: $', ver _RE_SALDO_
    ACTUAL) -- lo que realmente hay que pagarle al banco, a diferencia de
    'TOTAL TITULAR' (no incluye adicionales, saldo pendiente arrastrado ni
    intereses/IVA/percepciones)."""
    m = _RE_SALDO_ACTUAL_ETIQUETA.search(texto) or _RE_SALDO_ACTUAL.search(texto)
    return m.group("saldo") if m else None


def detectar_resumen_nro(texto: str) -> Optional[str]:
    m = _RE_RESUMEN_NRO.search(texto)
    return m.group(1) if m else None


def detectar_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} de la fecha de vencimiento --
    para VENCIMIENTOS (Paso 6 de la skill cargar-resumen-mati-sheets).
    Prueba el formato viejo (etiqueta+fecha pegadas) y el nuevo (bloque de
    fechas antes que las etiquetas, ver _RE_HEADER_FECHAS) -- None si
    ninguno matchea, no se inventa una fecha de pago."""
    m = _RE_VENCIMIENTO.search(texto)
    if m:
        mes_num = _MESES_NUM.get(m.group("mes").strip(".").lower()[:3])
        return {"dia": int(m.group("dia")), "mes": mes_num, "anio": int(m.group("anio"))} if mes_num else None
    m = _RE_HEADER_FECHAS.search(texto)
    if not m:
        return None
    mes_num = _MESES_NUM.get(m.group("mes").strip(".").lower()[:3])
    if not mes_num:
        return None
    return {"dia": int(m.group("dia")), "mes": mes_num, "anio": int(m.group("anio"))}


def detectar_cierre(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} de la fecha de CIERRE ('Estado
    de cuenta al') -- la que decide a qué resumen entra un consumo (hasta
    esa fecha, el resumen actual; después, el siguiente). Solo existe en
    el formato nuevo del PDF (ver _RE_HEADER_FECHAS) -- el viejo (ago-4) no
    la imprime en ningún lado reconocible, devuelve None."""
    m_directo = _RE_CIERRE_ETIQUETA.search(texto)
    if m_directo:
        mes_num = _MESES_NUM.get(m_directo.group("mes").strip(".").lower()[:3])
        return ({"dia": int(m_directo.group("dia")), "mes": mes_num,
                 "anio": int(m_directo.group("anio"))} if mes_num else None)
    m = _RE_HEADER_FECHAS.search(texto)
    if not m:
        return None
    mes_num = _MESES_NUM.get(m.group("cierre_mes").strip(".").lower()[:3])
    if not mes_num:
        return None
    return {"dia": int(m.group("cierre_dia")), "mes": mes_num, "anio": int(m.group("cierre_anio"))}


def detectar_proximo_cierre(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} del PRÓXIMO cierre -- hasta qué
    día entran consumos en el resumen que viene. None si no matchea (el
    formato viejo, ago-4, no lo expone de forma reconocible)."""
    return _proximo(texto, "")


def detectar_proximo_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} del vencimiento del resumen que
    cierra en el próximo cierre, o None."""
    return _proximo(texto, "v")


def _proximo(texto: str, prefijo: str) -> Optional[dict]:
    m = _RE_PROXIMO_CIERRE.search(texto)
    if not m:
        return None
    mes_num = _MESES_NUM.get(m.group(f"{prefijo}mes").strip(".").lower()[:3])
    if not mes_num:
        return None
    return {"dia": int(m.group(f"{prefijo}dia")), "mes": mes_num, "anio": int(m.group(f"{prefijo}anio"))}


def parsear_bloques_adicionales(texto: str) -> list[dict]:
    """[{nombre, total_texto}, ...] -- uno por cada línea 'TOTAL ADICIONAL
    NOMBRE monto' (familia en lump-sum, ver skill cargar-resumen-mati-
    sheets regla 4). El nombre impreso puede venir truncado (el PDF no
    imprime número de tarjeta acá como sí hace Visa) o ser un número
    plano (ej. '3') cuando el adicional ya no tiene tarjeta propia pero
    le quedaron cargos -- no se intenta limpiar/interpretar acá, la
    resolución a persona real vive en fincheck.card_signatures (ver
    services/pdf_estado_cuenta.py::procesar_pdf_bna_master)."""
    return [
        {"nombre": m.group("nombre").strip(), "total_texto": m.group("total")}
        for m in _RE_ADICIONAL.finditer(texto)
    ]


def _tramo_titular(texto: str) -> Optional[str]:
    """Texto entre el inicio del detalle del mes y la primera 'TOTAL
    TITULAR' -- None si no se encuentra alguno de los dos límites."""
    idx_inicio = next((texto.find(v) for v in _INICIO_DETALLE if v in texto), -1)
    idx_fin = texto.find("TOTAL TITULAR")
    if idx_inicio == -1 or idx_fin == -1 or idx_fin <= idx_inicio:
        return None
    return texto[idx_inicio:idx_fin]


def _lineas_consumo(tramo: str) -> list[dict]:
    """Prueba los dos órdenes de campo conocidos (fecha-primero,
    comercio-primero -- ver comentarios de los regex) y devuelve una
    lista de matches, uno por cupón (5 dígitos, la única ancla que no
    cambia de orden en ningún formato visto hasta ahora). Si un cupón
    matchea con los dos patrones (el que no corresponde a este PDF
    generalmente da un "desc" vacío o casi vacío, ver docstring del
    módulo), gana el que dio la descripción más larga -- nunca hace
    falta detectar de antemano qué formato es este resumen."""
    por_cupon: dict[str, "re.Match"] = {}
    for patron in (_RE_LINEA_FECHA_PRIMERO, _RE_LINEA_COMERCIO_PRIMERO):
        for m in patron.finditer(tramo):
            cupon = m.group("cupon")
            existente = por_cupon.get(cupon)
            if existente and len(existente.group("desc").strip()) >= len(m.group("desc").strip()):
                continue
            por_cupon[cupon] = m
    return list(por_cupon.values())


def total_financiacion_plan_v(texto: str) -> float:
    """Suma de las líneas de financiación Plan V (PLAN SDO.CUOTIF +
    PR.FINANCIACION) más sus INTERESES asociados, del tramo del titular
    -- esas SÍ entran en 'TOTAL TITULAR' pero nunca se itemizan en
    parsear_consumos (regla del módulo). Sólo para reconciliar sin marcar
    como error algo esperable cualquier mes que Papá tenga Plan V activo
    -- no se usa para registrar nada. ⚠️ Sin verificar (24-ago-26) contra
    un resumen real con Plan V activo bajo el formato nuevo -- si la
    reconciliación no cierra un mes que sí lo tenga, revisar esto
    primero."""
    tramo = _tramo_titular(texto)
    if not tramo:
        return 0.0
    total = 0.0
    for m in _lineas_consumo(tramo):
        if m.group("desc").strip().upper().startswith(("PLAN SDO.CUOTIF", "PR.FINANCIACION")):
            total += float(m.group("monto").replace(".", "").replace(",", "."))
    # Las líneas "INTERESES" asociadas al Plan V no tienen cupón de 5
    # dígitos (no calzan ninguno de los dos patrones, ver docstring del
    # módulo) -- se buscan aparte, directo por el texto "INTERESES"
    # seguido de un monto.
    for m in re.finditer(rf"INTERESES\s*(?:\d{{2}}/\d{{2}})?\s*({_RE_MONTO})", tramo, re.IGNORECASE):
        total += float(m.group(1).replace(".", "").replace(",", "."))
    return total


def total_descuentos_sueltos(texto: str) -> float:
    """Suma (negativa) de líneas del tramo del titular con signo negativo
    que NO forman parte de un 'par que se anula' (ver parsear_consumos) --
    descuentos/devoluciones que el banco aplica sueltos, sin una compra
    positiva que los cancele (ej. 'DTO.VER', bug real visto en el resumen
    de oct-26: SÍ entran en 'TOTAL TITULAR', pero parsear_consumos las
    descarta en vez de restarlas, descuadrando la reconciliación en el
    importe exacto del descuento). Mismo criterio que
    total_financiacion_plan_v: se usa para corregir el total declarado
    antes de reconciliar, nunca se itemiza (una línea de descuento no es
    un gasto que el usuario tenga que clasificar)."""
    tramo = _tramo_titular(texto)
    if not tramo:
        return 0.0
    crudos = []
    for m in _lineas_consumo(tramo):
        desc_upper = m.group("desc").strip().upper()
        if "USD" in desc_upper:
            continue
        if desc_upper.startswith(("PLAN SDO.CUOTIF", "PR.FINANCIACION", "INTERESES")):
            continue
        crudos.append((m.group("desc").strip(), m.group("monto")))

    pendientes_positivos: dict[tuple[str, str], int] = {}
    for desc, monto_texto in crudos:
        if not monto_texto.startswith("-"):
            clave = (desc, _monto_abs(monto_texto))
            pendientes_positivos[clave] = pendientes_positivos.get(clave, 0) + 1

    total = 0.0
    for desc, monto_texto in crudos:
        if not monto_texto.startswith("-"):
            continue
        clave = (desc, _monto_abs(monto_texto))
        if pendientes_positivos.get(clave):
            pendientes_positivos[clave] -= 1
            continue  # par que se anula -- ya excluido (ambos lados) en parsear_consumos
        total += float(monto_texto.replace(".", "").replace(",", "."))
    return total


def _monto_abs(monto_texto: str) -> str:
    """Clave de magnitud (sin signo) para emparejar 'pares que se
    anulan' -- comparación textual, no de float, para no arrastrar error
    de redondeo entre el positivo y el negativo del mismo par."""
    return monto_texto.lstrip("-")


def parsear_consumos(texto: str) -> list[dict]:
    """Consumos SOLO del titular (corta en la primera 'TOTAL TITULAR'),
    ya excluye financiación Plan V, líneas en USD sin columna de pesos, y
    'pares que se anulan' (ver docstring del módulo)."""
    tramo = _tramo_titular(texto)
    if not tramo:
        return []
    crudos = []
    for m in _lineas_consumo(tramo):
        desc = m.group("desc").strip()
        desc_upper = desc.upper()
        if "USD" in desc_upper:
            continue
        if desc_upper.startswith(("PLAN SDO.CUOTIF", "PR.FINANCIACION", "INTERESES")):
            continue
        mes_num = _MESES_NUM.get(m.group("mes").strip(".").lower()[:3])
        if not mes_num:
            continue
        cuota_n, cuota_total = m.group("cuota_n"), m.group("cuota_total")
        crudos.append({
            "cupon": m.group("cupon"),
            "dia": int(m.group("dia")), "mes": mes_num, "anio": int(m.group("anio")),
            "comercio": desc,
            "monto_texto": m.group("monto"),
            "cuota_actual": int(cuota_n) if cuota_n else None,
            "cuotas": int(cuota_total) if cuota_total else None,
        })

    # Emparejar y descartar "pares que se anulan" (mismo comercio, mismo
    # importe absoluto, signo opuesto) ANTES de filtrar créditos sueltos
    # -- si sólo se tira el negativo y se deja el positivo, la
    # reconciliación queda descuadrada en el importe del par (ver
    # docstring del módulo).
    pendientes_negativos = {}
    for c in crudos:
        if c["monto_texto"].startswith("-"):
            clave = (c["comercio"], _monto_abs(c["monto_texto"]))
            pendientes_negativos[clave] = pendientes_negativos.get(clave, 0) + 1

    salida = []
    for c in crudos:
        monto_texto = c["monto_texto"]
        if monto_texto.startswith("-"):
            continue  # crédito -- si tenía par positivo, ya se descontó abajo; si no, se descarta solo
        clave = (c["comercio"], _monto_abs(monto_texto))
        if pendientes_negativos.get(clave):
            pendientes_negativos[clave] -= 1
            continue  # este positivo se anula con un reverso -- ninguno de los dos es un consumo real
        salida.append(c)
    return salida
