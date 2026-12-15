# finance/santander_pdf_parser.py
"""Parser del PDF de resumen de tarjeta de Santander Río (Visa/Amex),
armado a partir de resúmenes reales (ago-3, Daniela). Funciones puras
sobre texto YA extraído del PDF (services/pdf_estado_cuenta.py hace la
extracción con pypdf, ya dependencia del proyecto -- no hizo falta sumar
ninguna nueva) -- mismo criterio que finance/bna_parser.py y
finance/santander_parser.py: sin IA, regex fijo, verificado contra texto
real.

Formato real (Visa y Amex comparten la misma plantilla de Santander Río,
solo cambia el encabezado con la marca):
- Cada renglón de consumo: "{dia} {referencia} {*|K} {comercio}
  [C.{n}/{total}] {monto}[ {monto_usd}]".
- El año+mes ("25 Noviem.", "26 Mayo") aparece solo en el PRIMER renglón
  de cada mes -- los siguientes lo heredan hasta el próximo encabezado.
  Se distingue porque el token después del día es alfabético (nombre de
  mes) en vez de numérico (número de comprobante) -- una línea de
  continuación nunca puede matchear el patrón de encabezado.
- El monto de una cuota (C.n/total) YA es el importe de ESA cuota, no el
  total de la compra -- a diferencia del mail de Santander (ago-3, mismo
  banco pero notificación por Gmail, ver santander_parser.py), acá no hay
  que dividir por nada, el PDF ya lo hace.
- Todo lo que sigue a "Total Consumos de {TITULAR}" es intereses/Plan V/
  legales, nunca un consumo nuevo -- se corta ahí antes de parsear
  renglones, así el texto legal de las páginas siguientes (varias, largo)
  no tiene chance de matchear el patrón de línea por coincidencia.
"""
import re
from typing import Optional

_MESES_PREFIJOS = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "set": 9, "sep": 9, "oct": 10, "nov": 11, "dic": 12,
}

_RE_TITULAR = re.compile(r"IVA:\s*CONSUMIDOR FINAL\s*\n\s*(.+)")
# pypdf a veces separa "AMERICAN  EXPRESS" con doble espacio (letter-spacing
# del PDF original) -- \s+ en vez de un espacio literal.
_RE_TARJETA_TIPO = re.compile(r"\b(VISA|AMERICAN\s+EXPRESS)\b")

# Un monto real SIEMPRE trae ",XX" de centavos (formato AR) -- un [\d.,]+
# genérico matcheaba de más "366" de "DIA TIENDA 366" (nombre de sucursal
# con número) como si fuera el importe, dejando el importe real verdadero
# como el "monto_usd" descartado. Exigir el patrón completo de plata evita
# que la descripción no-greedy corte demasiado pronto.
_RE_MONTO = r"\d{1,3}(?:\.\d{3})*,\d{2}"
_RE_TOTAL_CONSUMOS = re.compile(
    rf"Tarjeta\s+(\d{{3,4}})\s+Total Consumos de\s+(.+?)\s+({_RE_MONTO})"
)
_RE_MES_HEADER = re.compile(r"^(\d{2})\s+([A-Za-zÁÉÍÓÚáéíóúñÑ]+\.?)\s+(.*)$")
_RE_LINEA = re.compile(
    r"^(?P<dia>\d{2})\s+(?P<ref>\w+)\s+(?P<flag>[*K])\s+(?P<desc>.+?)"
    r"(?:\s+C\.(?P<cuota_n>\d+)/(?P<cuota_total>\d+))?"
    rf"\s+(?P<monto>{_RE_MONTO})(?:\s+{_RE_MONTO})?\s*$"
)


def _mes_numero(texto: str) -> Optional[int]:
    return _MESES_PREFIJOS.get(texto.strip(".").lower()[:3])


def detectar_tipo(texto: str) -> Optional[str]:
    """'VISA' | 'AMEX' | None."""
    m = _RE_TARJETA_TIPO.search(texto)
    if not m:
        return None
    return "AMEX" if m.group(1).upper().startswith("AMERICAN") else "VISA"


def detectar_titular(texto: str) -> Optional[str]:
    m = _RE_TITULAR.search(texto)
    return m.group(1).strip() if m else None


def detectar_ultimos4(texto: str) -> Optional[str]:
    m = _RE_TOTAL_CONSUMOS.search(texto)
    return m.group(1)[-4:] if m else None


def detectar_total_consumos(texto: str) -> Optional[str]:
    """Monto en pesos que el propio PDF declara como total de consumos --
    permite reconciliar contra la suma de lo parseado (ver
    cargar-resumen-dani-sheets: "la suma de los consumos itemizados debe
    dar EXACTAMENTE el Total Consumos del PDF, si no cierra hay que
    revisar el parseo" -- mismo criterio acá, no confiar ciegamente en
    que el regex de línea atrapó todo)."""
    m = _RE_TOTAL_CONSUMOS.search(texto)
    return m.group(3) if m else None


def parsear_consumos(texto: str) -> list[dict]:
    """[{referencia, dia, mes, anio, comercio, monto_texto, cuota_actual,
    cuotas}, ...] -- solo los renglones ANTES de "Total Consumos de"."""
    detalle = texto.split("Total Consumos de", 1)[0]
    anio = mes = None
    salida = []
    for linea in detalle.splitlines():
        linea = linea.strip()
        if not linea:
            continue
        resto = linea
        m_mes = _RE_MES_HEADER.match(linea)
        if m_mes:
            anio_txt, mes_txt, resto_txt = m_mes.groups()
            numero_mes = _mes_numero(mes_txt)
            if numero_mes:
                anio, mes = int(anio_txt), numero_mes
                resto = resto_txt
        m = _RE_LINEA.match(resto)
        if not m or anio is None:
            continue
        cuota_n, cuota_total = m.group("cuota_n"), m.group("cuota_total")
        salida.append({
            "referencia": m.group("ref"),
            "dia": int(m.group("dia")), "mes": mes, "anio": anio,
            "comercio": m.group("desc").strip(),
            "monto_texto": m.group("monto"),
            "cuota_actual": int(cuota_n) if cuota_n else None,
            "cuotas": int(cuota_total) if cuota_total else None,
        })
    return salida
