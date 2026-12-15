# finance/bna_visa_pdf_parser.py
"""Parser del PDF de resumen de Visa del Banco Nación (BNA, tarjeta de
Martin), armado a partir de un resumen real (ago-4). Funciones puras
sobre texto YA extraído del PDF (services/pdf_estado_cuenta.py hace la
extracción con pypdf) -- mismo criterio que finance/santander_pdf_parser.py.

Formato real (verificado contra la salida de pypdf, que linealiza el
layout distinto a como se ve el PDF renderizado -- ojo con eso al tocar
esto, conviene volcar `pypdf.PdfReader(...).pages[i].extract_text()` de
un PDF real antes de asumir un patrón):

- El PDF trae VARIOS bloques de consumos: uno por cada tarjeta física del
  titular (puede tener más de una) y uno por cada adicional (familiar con
  tarjeta propia sobre la misma cuenta). Cada bloque termina con una
  línea "Tarjeta {N} Total Consumos de {NOMBRE} {monto} {monto_usd}" --
  todo lo ANTES de esa línea (hasta el bloque/línea "Total Consumos"
  anterior) son los consumos de esa tarjeta.
- Cada renglón de consumo: "{dia}.{mes}.{aa}  {comprobante}{flag}  {desc}
  [Cuota  N/M]  {monto}[-]". El "flag" es un solo caracter de verificación
  ("*" para compras normales, pero también letras sueltas como "K" o "Q"
  -- NETFLIX en el PDF real de prueba trae "Q", un primer intento con
  "[*K]" nada más lo perdía silenciosamente y descuadraba la
  reconciliación en ~$20.000). El "-" final indica crédito/pago (SU PAGO,
  bonificaciones) -- se excluye, nunca es un consumo nuevo.
- Devoluciones/bonificaciones con comprobante DENTRO de un bloque (bug
  real, resumen nov-26: "24.10.26  001357  WWW.COTODIGITAL.COM.AR/SU
  7.091,36-", devolución parcial de una compra de otro comprobante) SÍ
  entran restando en el "Total Consumos" de ese bloque -- verificado
  contra el PDF real: los positivos del bloque suman exactamente el total
  declarado + la devolución. Como se descartaban sin compensar, la
  reconciliación daba "no coincide" en el importe exacto de la devolución
  con un PDF perfectamente leído. Ojo: ese comprobante NO trae flag (ni
  "*" ni letra), por eso el flag es opcional en `_RE_LINEA` -- pero solo
  para créditos (una línea POSITIVA sin flag no está verificada contra
  ningún PDF real y se sigue descartando, la reconciliación la marca).
  Mismo criterio que `bna_master_pdf_parser.total_descuentos_sueltos`:
  cada bloque expone sus `creditos_sueltos` para corregir la
  reconciliación, nunca se itemizan como gasto. Un crédito con el MISMO
  comercio e importe que un positivo del bloque (reverso de esa compra,
  "par que se anula") NO cuenta como suelto: el positivo sigue
  itemizándose, así que la reconciliación lo sigue marcando como
  diferencia -- a propósito, para no esconder una compra anulada.
  "SU PAGO" (y "CR.$", el otro marcador de pago de la skill
  cargar-resumen-mati-sheets) quedan afuera aunque trajeran comprobante:
  un pago nunca forma parte del total de un bloque.
- El "Nro Op" real de `GASTOS TC`/`CUOTAS` (convención histórica, incluye
  SIEMPRE el flag pegado a la referencia, ej. "018660*", "826689K") -- por
  eso `referencia` y `flag` viajan como campos separados en el consumo
  parseado, y `services/pdf_estado_cuenta.py` los concatena al armar el id
  (`referencia+flag`, sin separador). Bug real (24-ago-26, encontrado
  auditando `CUOTAS` antes de automatizar "cuota nueva"): el id armado sin
  el flag no matcheaba contra ninguna fila existente de `CUOTAS` (su
  XLOOKUP compara exacto contra `GASTOS TC`!C, el Nro Op) -- el total real
  de cualquier plan de cuotas de Visa hubiera dado 0 para el mes cargado
  por PDF. Detectado antes de que se cargara un mes real por este camino
  (sep-26 todavía no tenía columna en `CARGAS MANUALES`).
- El nombre del titular de la cuenta NO sale de forma confiable de la
  etiqueta "TITULAR DE CUENTA:" -- pypdf separa esa etiqueta de su valor
  real (el layout del PDF los pone en columnas distintas, quedan en
  párrafos distintos del texto extraído). Sale de un patrón más confiable:
  el nombre del titular aparece DOS VECES SEGUIDAS en el bloque de
  domicilio postal ("FERREYRA VALENZUELA JU" repetido, típico de
  destinatario + encabezado de carta). `detectar_titular` solo se usa hoy
  para mostrar/verificar de quién es el PDF (`titular_coincide` en
  webapp/backend/main.py) -- YA NO decide qué bloque es del titular ni
  cuáles son de un adicional (ver nota de ago-26 abajo).

Ago-26: se borró `es_titular`/`parsear_bloques_propios` (adivinar por
nombre repetido qué bloque es del titular) -- era frágil y específica de
este layout. Ahora CADA bloque de `parsear_bloques` se resuelve contra
`fincheck.card_signatures` (identificador = número de tarjeta, ver
services/pdf_estado_cuenta.py y services/shared_ledger_db.py::
SharedLedgerStore.resolver_card_signature) -- dato tageado por el usuario
la primera vez que aparece esa tarjeta, no una heurística de texto.
"""
import re
from typing import Optional

from finance.utils import MESES

_MESES_NUM = {m: i + 1 for i, m in enumerate(MESES)}
_MESES_NUM["set"] = 9  # variante vieja de septiembre (ver santander_pdf_parser)

_RE_MONTO = r"\d{1,3}(?:\.\d{3})*,\d{2}"
_RE_LINEA = re.compile(
    rf"^(?P<dia>\d{{2}})\.(?P<mes>\d{{2}})\.(?P<anio>\d{{2}})\s+"
    rf"(?P<ref>\d{{4,7}})(?P<flag>[*A-Z])?\s+(?P<desc>.+?)"
    rf"(?:\s+Cuota\s+(?P<cuota_n>\d+)/(?P<cuota_total>\d+))?"
    rf"\s+(?P<monto>{_RE_MONTO})(?P<credito>-)?\s*$"
)
_RE_BLOQUE = re.compile(
    rf"Tarjeta\s+(?P<tarjeta>\d{{3,4}})\s+Total Consumos de\s+(?P<nombre>.+?)\s+(?P<total>{_RE_MONTO})"
)
_RE_TITULAR = re.compile(r"\n([A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ ]{3,39})\n\1(?:\n|$)")
# "VENCIMIENTO SALDO $ SALDO U$S PAGO MIN.$ PAGO MIN.U$S\n02 Sep 26 1.111.222,33 ..."
# -- verificado (24-ago-26) contra un resumen PDF real de Visa del BNA. El
# grupo "saldo" es el SALDO ACTUAL real (lo que hay que pagarle al banco,
# titular+adicionales+intereses/IVA/percepciones) -- ver detectar_saldo_actual.
_RE_VENCIMIENTO = re.compile(
    rf"VENCIMIENTO\s+SALDO\s*\$[^\n]*\n\s*(?P<dia>\d{{2}})\s+(?P<mes>[A-Za-zé]{{3,4}})\.?\s+(?P<anio>\d{{2}})\s+(?P<saldo>{_RE_MONTO})"
)
# "CIERRE ACTUAL: 20 Ago 26" -- a diferencia del resto del header (label y
# valor separados en párrafos distintos por como pypdf linealiza este PDF),
# ESTE campo sale inline en una sola línea -- verificado (26-ago-26) contra
# un resumen real de Visa Signature.
_RE_CIERRE = re.compile(
    rf"CIERRE ACTUAL:\s*(?P<dia>\d{{2}})\s+(?P<mes>[A-Za-zé]{{3,4}})\.?\s+(?P<anio>\d{{2}})"
)
# "PROXIMO CIERRE"/"PROXIMO VTO." son solo etiquetas: pypdf deja los valores
# más abajo, en dos renglones que TERMINAN con el próximo cierre y el
# próximo vencimiento ("05 Ago 26 1606512,39 0,00 24 Sep 26" / "23 Jul 26
# 175348,00 07 Oct 26") -- verificado (29-oct-26) contra los resúmenes
# reales de jun, jul y ago-26.
_FECHA_VISA = r"\d{2}\s+[A-Za-zé]{3,4}\.?\s+\d{2}"
_RE_PROXIMO_CIERRE = re.compile(
    rf"^{_FECHA_VISA}\s+[\d.,-]+\s+[\d.,-]+\s+"
    rf"(?P<dia>\d{{2}})\s+(?P<mes>[A-Za-zé]{{3,4}})\.?\s+(?P<anio>\d{{2}})[ \t]*\n"
    rf"{_FECHA_VISA}\s+[\d.,-]+\s+"
    rf"(?P<vdia>\d{{2}})\s+(?P<vmes>[A-Za-zé]{{3,4}})\.?\s+(?P<vanio>\d{{2}})[ \t]*$",
    re.MULTILINE,
)
# El N° de Resumen ("RESUMEN NRO.: 0666345 - 04 - 1 - CR1002") tampoco sale
# pegado a su label (mismo problema que TITULAR DE CUENTA, ver
# detectar_titular) -- pero SIEMPRE aparece en la línea inmediatamente
# anterior al nombre repetido del titular, así que se ancla al mismo patrón
# ya verificado de _RE_TITULAR en vez de contar posiciones en el bloque de
# valores (frágil: la cantidad de líneas antes del nombre puede variar según
# el producto de tarjeta). Solo informativo para el checklist -- a
# diferencia de Mastercard, Visa arma el id de cada consumo con
# tarjeta+referencia, nunca con resumen_nro (ver docstring del módulo).
_RE_RESUMEN_NRO = re.compile(
    r"(?P<nro>[\dA-Z]{5,8}\s*-\s*\d{2}\s*-\s*\d\s*-\s*[A-Z0-9]{2,6})\n"
    r"([A-ZÁÉÍÓÚÑÜ][A-ZÁÉÍÓÚÑÜ ]{3,39})\n\2(?:\n|$)"
)


def detectar_tipo(texto: str) -> Optional[str]:
    """'VISA' | None -- exige el label específico de BNA ("TITULAR DE
    CUENTA") además de "VISA" para no confundirse con el Visa de otro
    banco (ej. Santander, ver finance/santander_pdf_parser.py)."""
    return "VISA" if ("TITULAR DE CUENTA" in texto and "VISA" in texto.upper()) else None


def detectar_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} de la fecha de VENCIMIENTO
    ACTUAL (no CIERRE) -- para VENCIMIENTOS (Paso 6 de la skill
    cargar-resumen-mati-sheets). None si el PDF no la muestra con
    claridad -- no se inventa una fecha de pago."""
    m = _RE_VENCIMIENTO.search(texto)
    if not m:
        return None
    mes_num = _MESES_NUM.get(m.group("mes").strip(".").lower()[:3])
    if not mes_num:
        return None
    return {"dia": int(m.group("dia")), "mes": mes_num, "anio": int(m.group("anio"))}


def detectar_saldo_actual(texto: str) -> Optional[str]:
    """Monto en pesos que el propio PDF declara como SALDO ACTUAL (header
    'VENCIMIENTO SALDO $ ...') -- lo que realmente hay que pagarle al banco
    (titular+adicionales+intereses/IVA/percepciones), a diferencia de la
    suma de 'Total Consumos' por bloque (esa no incluye los cargos que el
    banco agrega después de sumar los bloques -- bug real, ago-25: el bruto
    de CARGAS MANUALES quedaba ~$17.000 por debajo del resumen real)."""
    m = _RE_VENCIMIENTO.search(texto)
    return m.group("saldo") if m else None


def detectar_titular(texto: str) -> Optional[str]:
    m = _RE_TITULAR.search(texto)
    return m.group(1).strip() if m else None


def detectar_cierre(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} de la fecha de CIERRE de este
    resumen -- el corte real que ya se usa para decidir a qué mes de
    RESUMEN entra un gasto (fecha_cierre, Etapa 1 del checklist de
    completitud, 26-ago-26)."""
    return _fecha_de(_RE_CIERRE.search(texto))


def detectar_proximo_cierre(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} del PRÓXIMO cierre -- hasta qué
    día entran consumos en el resumen que viene. None si no matchea."""
    return _fecha_de(_RE_PROXIMO_CIERRE.search(texto))


def detectar_proximo_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes (1-12), anio (2 dígitos)} del vencimiento del resumen que
    cierra en el próximo cierre, o None."""
    return _fecha_de(_RE_PROXIMO_CIERRE.search(texto), "v")


def _fecha_de(m, prefijo: str = "") -> Optional[dict]:
    if not m:
        return None
    mes_num = _MESES_NUM.get(m.group(f"{prefijo}mes").strip(".").lower()[:3])
    if not mes_num:
        return None
    return {"dia": int(m.group(f"{prefijo}dia")), "mes": mes_num, "anio": int(m.group(f"{prefijo}anio"))}


def detectar_resumen_nro(texto: str) -> Optional[str]:
    """N° de Resumen tal cual lo imprime el PDF (con guiones) -- solo para
    el checklist de completitud, Visa nunca lo usa para armar el id de un
    consumo (ver docstring del módulo)."""
    m = _RE_RESUMEN_NRO.search(texto)
    return m.group("nro").strip() if m else None


def _texto_a_centavos(monto_texto: str) -> int:
    return round(float(monto_texto.replace(".", "").replace(",", ".")) * 100)


def _centavos_a_texto(centavos: int) -> str:
    entero, dec = divmod(centavos, 100)
    return f"{entero:,}".replace(",", ".") + f",{dec:02d}"


def _es_propina(comercio: str) -> bool:
    return comercio.strip().upper().startswith("PROPINA")


def _fusionar_propinas(consumos: list[dict]) -> list[dict]:
    """Rappi cobra compra+propina juntas en un solo cargo al momento de la
    compra (así lo reporta el mail del banco, un monto único), pero el
    resumen de Visa las imprime como DOS líneas separadas que comparten
    el MISMO comprobante -- bug real (24-ago-26), confirmado por Martin
    contra el texto real del PDF: "022527K PROPINA*RAPPI 2.000,00" seguido
    de "022527K RAPPI 21.111,00", mismo día. Sin fusionarlas, las dos
    comparten Nro Op (referencia+flag) -- GASTOS TC asume Nro Op único por
    mes, así que la segunda que se procese pisa/pierde a la primera en
    silencio. Se suman en una sola línea (la del comercio real, no
    "PROPINA*X") para volver a tener un Nro Op único, con el monto total
    que ya coincide con lo que el mail reportó al momento de la compra --
    así Fase 5 puede resolverlo directo si Martin ya lo aceptó por mail.
    Una propina sin compra hermana (comprobante que no matchea ninguna
    otra línea -- no debería pasar, pero por las dudas) no se pierde,
    queda como su propio consumo."""
    propinas = [c for c in consumos if _es_propina(c["comercio"])]
    if not propinas:
        return consumos
    centavos_por_clave = {}
    for p in propinas:
        clave = (p["referencia"], p["flag"])
        centavos_por_clave[clave] = centavos_por_clave.get(clave, 0) + _texto_a_centavos(p["monto_texto"])
    resultado = []
    aplicadas = set()
    for c in consumos:
        if _es_propina(c["comercio"]):
            continue
        clave = (c["referencia"], c["flag"])
        extra = centavos_por_clave.get(clave)
        if extra:
            c = {**c, "monto_texto": _centavos_a_texto(_texto_a_centavos(c["monto_texto"]) + extra)}
            aplicadas.add(clave)
        resultado.append(c)
    for p in propinas:
        if (p["referencia"], p["flag"]) not in aplicadas:
            resultado.append(p)
    return resultado


def _es_pago(comercio: str) -> bool:
    comercio = comercio.strip().upper()
    return "SU PAGO" in comercio or comercio.startswith("CR.$")


def _creditos_sueltos(consumos: list[dict], creditos: list[dict]) -> list[dict]:
    """Créditos del bloque que NO son el reverso de un consumo positivo del
    mismo bloque (mismo comercio y mismo importe) -- ver docstring del
    módulo. Comparación textual del importe (sin pasar por float), mismo
    criterio que bna_master_pdf_parser._monto_abs."""
    positivos: dict[tuple[str, str], int] = {}
    for c in consumos:
        clave = (c["comercio"], c["monto_texto"])
        positivos[clave] = positivos.get(clave, 0) + 1
    sueltos = []
    for cr in creditos:
        clave = (cr["comercio"], cr["monto_texto"])
        if positivos.get(clave):
            positivos[clave] -= 1
            continue
        sueltos.append(cr)
    return sueltos


def parsear_bloques(texto: str) -> list[dict]:
    """[{tarjeta, nombre, total_texto, consumos, creditos_sueltos}, ...] --
    un bloque por 'Tarjeta N Total Consumos de NOMBRE'. consumos =
    [{referencia, dia, mes, anio, comercio, monto_texto, cuota_actual,
    cuotas}, ...] (créditos/pagos ya excluidos, y las líneas "PROPINA*X" ya
    fusionadas con su compra hermana -- ver _fusionar_propinas).
    creditos_sueltos = [{referencia, flag, comercio, monto_texto}, ...]
    (monto sin el "-"): devoluciones con comprobante que el banco ya restó
    en `total_texto` -- solo para reconciliar, nunca se itemizan (ver
    docstring del módulo)."""
    bloques = []
    consumos_actuales = []
    creditos_actuales = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea:
            continue
        m_bloque = _RE_BLOQUE.search(linea)
        if m_bloque:
            bloques.append({
                "tarjeta": m_bloque.group("tarjeta"),
                "nombre": m_bloque.group("nombre").strip(),
                "total_texto": m_bloque.group("total"),
                "consumos": _fusionar_propinas(consumos_actuales),
                "creditos_sueltos": _creditos_sueltos(consumos_actuales, creditos_actuales),
            })
            consumos_actuales = []
            creditos_actuales = []
            continue
        m = _RE_LINEA.match(linea)
        if not m:
            continue
        if m.group("credito"):
            if not _es_pago(m.group("desc")):
                creditos_actuales.append({
                    "referencia": m.group("ref"),
                    "flag": m.group("flag") or "",
                    "comercio": m.group("desc").strip(),
                    "monto_texto": m.group("monto"),
                })
            continue
        if not m.group("flag"):
            continue  # positivo sin flag: formato no verificado, ver docstring del módulo
        cuota_n, cuota_total = m.group("cuota_n"), m.group("cuota_total")
        consumos_actuales.append({
            "referencia": m.group("ref"),
            "flag": m.group("flag"),
            "dia": int(m.group("dia")), "mes": int(m.group("mes")), "anio": int(m.group("anio")),
            "comercio": m.group("desc").strip(),
            "monto_texto": m.group("monto"),
            "cuota_actual": int(cuota_n) if cuota_n else None,
            "cuotas": int(cuota_total) if cuota_total else None,
        })
    return bloques
