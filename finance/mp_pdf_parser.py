# finance/mp_pdf_parser.py
"""Parser del PDF de resumen de tarjeta de Mercado Pago (Martin), armado
a partir de un resumen real (ago-4). Funciones puras sobre texto ya
extraído con pypdf -- mismo criterio que los otros parsers de PDF de
resumen (finance/santander_pdf_parser.py, finance/bna_visa_pdf_parser.py,
finance/bna_master_pdf_parser.py).

Formato real: tabla "Fecha Descripción Cuota Operación Pesos Dólares", un
renglón por consumo: "{dia}/{mes}  {desc}  [{n} de {total}]  {operación}
$ {monto}". El número de Operación es SIEMPRE un número real de
operación (no una fecha, a diferencia de lo que documentaba una versión
vieja de la skill cargar-resumen-mati-sheets sobre un formato de MP
anterior) -- exigirlo en el patrón excluye de paso las líneas de
"Composición del saldo del período anterior" (esas no tienen columna de
Operación, así que nunca matchean).

Este PDF no imprime el año junto a las fechas de la tabla "dd/mes".
Por eso `parsear_consumos` conserva día+mes por separado y el orquestador
completa el año con la misma regla usada para el período del resumen."""
import re
from typing import Optional

from finance.utils import MESES

_MESES_NUM = {m: i + 1 for i, m in enumerate(MESES)}
_MESES_NUM["set"] = 9

_RE_MONTO = r"\d{1,3}(?:\.\d{3})*,\d{2}"
_RE_LINEA = re.compile(
    rf"^(?P<dia>\d{{1,2}})/(?P<mes>[a-zé]{{3,4}})\s+(?P<desc>.+?)"
    rf"(?:\s+(?P<cuota_n>\d+)\s+de\s+(?P<cuota_total>\d+))?"
    rf"\s+(?P<operacion>\d{{5,7}})\s+\$\s*(?P<monto>{_RE_MONTO})",
    re.IGNORECASE,
)
_RE_TITULAR = re.compile(r"Este resumen pertenece a\s+(.+?),\s*CUIT")
_RE_TOTAL_CONSUMOS = re.compile(rf"Consumos\s+\$\s*({_RE_MONTO})\s+US\$")
# "Fecha de vencimiento" / "N de mes" (nombre completo, ej. "3 de agosto") --
# pypdf puede linealizar el bloque de dos columnas ("Total a pagar" / "Fecha
# de cierre" / "Fecha de vencimiento") en cualquier orden respecto al valor
# (mismo fenómeno ya documentado en bna_master_pdf_parser.py para su propio
# header), así que se prueban los dos órdenes. Ninguno de los dos está
# verificado todavía contra un PDF real extraído con pypdf (solo contra el
# texto que Martin pegó a mano desde la app) -- ajustar si no matchea al
# probarlo con un resumen real.
_RE_VENCIMIENTO = re.compile(r"Fecha\s+de\s+vencimiento\s*\n?\s*(?P<dia>\d{1,2})\s+de\s+(?P<mes>[a-zé]+)", re.IGNORECASE)
_RE_VENCIMIENTO_INVERTIDO = re.compile(r"(?P<dia>\d{1,2})\s+de\s+(?P<mes>[a-zé]+)\s*\n?\s*Fecha\s+de\s+vencimiento", re.IGNORECASE)
# "Cierre próximo 27 de octubre Vencimiento próximo 2 de noviembre" -- una
# sola línea en pypdf, verificado (29-oct-26) contra el resumen real de sep-26.
_RE_PROXIMO_CIERRE = re.compile(r"Cierre\s+pr[oó]ximo\s+(?P<dia>\d{1,2})\s+de\s+(?P<mes>[a-zé]+)", re.IGNORECASE)
_RE_PROXIMO_VENCIMIENTO = re.compile(r"Vencimiento\s+pr[oó]ximo\s+(?P<dia>\d{1,2})\s+de\s+(?P<mes>[a-zé]+)", re.IGNORECASE)


def detectar_tipo(texto: str) -> Optional[str]:
    """'MP' | None -- "mercado pago" con espacio, para no confundir con
    comprobantes "MERPAGO*..." (comercio distinto, sin espacio) que
    aparecen seguido como líneas de consumo en los otros parsers."""
    return "MP" if re.search(r"mercado\s*pago", texto, re.IGNORECASE) else None


def detectar_titular(texto: str) -> Optional[str]:
    m = _RE_TITULAR.search(texto)
    return m.group(1).strip() if m else None


def detectar_total_consumos(texto: str) -> Optional[str]:
    """Monto en pesos que el propio PDF declara como total de consumos
    del mes (resumen 'Consolidado' de la página 1) -- para reconciliar
    contra la suma de lo parseado."""
    m = _RE_TOTAL_CONSUMOS.search(texto)
    return m.group(1) if m else None


def detectar_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes (1-12)} de "Fecha de vencimiento: N de MES" -- SIN año
    (el PDF de MP no lo imprime en ningún lado, igual que parsear_consumos
    con las fechas de consumo). Quien llama tiene que inferir el año por
    otro medio (ver services/pdf_estado_cuenta.py::procesar_pdf_mp)."""
    return _dia_mes(_RE_VENCIMIENTO.search(texto) or _RE_VENCIMIENTO_INVERTIDO.search(texto))


def detectar_proximo_cierre(texto: str) -> Optional[dict]:
    """{dia, mes (1-12)} de "Cierre próximo" -- SIN año, igual que
    detectar_vencimiento."""
    return _dia_mes(_RE_PROXIMO_CIERRE.search(texto))


def detectar_proximo_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes (1-12)} de "Vencimiento próximo" -- SIN año."""
    return _dia_mes(_RE_PROXIMO_VENCIMIENTO.search(texto))


def _dia_mes(m) -> Optional[dict]:
    if not m:
        return None
    mes_num = _MESES_NUM.get(m.group("mes").strip(".").lower()[:3])
    if not mes_num:
        return None
    return {"dia": int(m.group("dia")), "mes": mes_num}


def parsear_consumos(texto: str) -> list[dict]:
    """[{operacion, dia, mes, comercio, monto_texto, cuota_actual,
    cuotas}, ...] -- sin año (ver docstring del módulo)."""
    salida = []
    for linea in texto.splitlines():
        linea = linea.strip()
        if not linea:
            continue
        m = _RE_LINEA.match(linea)
        if not m:
            continue
        mes_num = _MESES_NUM.get(m.group("mes").strip(".").lower()[:3])
        if not mes_num:
            continue
        cuota_n, cuota_total = m.group("cuota_n"), m.group("cuota_total")
        salida.append({
            "operacion": m.group("operacion"),
            "dia": int(m.group("dia")), "mes": mes_num,
            "comercio": m.group("desc").strip(),
            "monto_texto": m.group("monto"),
            "cuota_actual": int(cuota_n) if cuota_n else None,
            "cuotas": int(cuota_total) if cuota_total else None,
        })
    return salida
