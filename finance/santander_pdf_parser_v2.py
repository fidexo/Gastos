# finance/santander_pdf_parser_v2.py
"""Segundo formato de resumen de Santander Río (Visa/Amex) -- el banco
cambió la plantilla del PDF entre ago-26 (ver finance/santander_pdf_parser.py,
formato original, construido con los primeros PDFs reales de Daniela) y
sep-26 (este formato, verificado contra un Visa y un Amex reales de
Daniela de sep-26). Layout completamente distinto al original:

- Encabezado "Resumen Visa N° ..." / "Resumen American Express N° ..."
  (no todo en mayúsculas como en el formato viejo) en vez de un simple
  "VISA"/"AMERICAN EXPRESS" suelto en el texto.
- El titular es la primera línea después del encabezado ("Castillo
  Daniela"), no lo que sigue a "IVA: CONSUMIDOR FINAL".
- Cada renglón trae la fecha COMPLETA "dd/mm/aa" -- pero solo en el
  PRIMER consumo de cada día, los siguientes del mismo día la omiten
  (a diferencia del formato viejo, que heredaba mes/año por MES, acá se
  hereda por DÍA).
- La cuota es "N de M" (con la palabra "de"), no "C.N/M".
- Cada renglón trae un "Comprobante" de 6 dígitos SIEMPRE presente,
  justo antes del monto -- más confiable que la "referencia" alfanumérica
  del formato viejo, se usa igual como identificador único.
- El monto lleva "$ " con espacio antes del número.
- El corte del detalle de consumos es "Movimientos de {TITULAR}" ...
  "Subtotal de {TITULAR} $ {total}" (no "Total Consumos de {TITULAR}").

NO reemplaza finance/santander_pdf_parser.py -- services/pdf_estado_cuenta.py
intenta ese primero y cae a este módulo si no reconoce nada, por si el
banco vuelve a esa plantilla para alguna cuenta u algún PDF viejo se
reprocesa. Mismo criterio que el original: funciones puras sobre texto ya
extraído, regex fijo, sin IA.
"""
import re
from typing import Optional

# pypdf extrae "N°" (grado, ago-14) y "Nº" (ordinal masculino) según el
# caracter real del PDF -- se aceptan los dos.
_RE_TARJETA_TIPO = re.compile(r"Resumen\s+(Visa|American\s+Express)\s+N[°º]", re.IGNORECASE)
_RE_TITULAR = re.compile(r"Resumen\s+(?:Visa|American\s+Express)\s+N[°º]\s*\S+\s*\n(.+)", re.IGNORECASE)
_RE_ULTIMOS4 = re.compile(r"Terminada en\s+(\d{4})")

# Un monto acá siempre trae "$ " con espacio y coma de centavos -- no hace
# falta el mismo cuidado que el formato viejo con nombres de comercio que
# traen números (ver su docstring): el "Comprobante" de 6 dígitos exactos
# ANTES del "$" ya ancla el corte, y el regex de línea reintenta con una
# descripción más larga si el primer número que encuentra no es el que
# sigue inmediato al "$" (backtracking normal de `.+?` no-greedy).
_RE_MONTO = r"[\d.]+,\d{2}"
_RE_SUBTOTAL = re.compile(rf"Subtotal de\s+(.+?)\s+\$\s*({_RE_MONTO})")
_RE_FECHA = re.compile(r"^(\d{2})/(\d{2})/(\d{2})\s+(.*)$")

# El bloque "Período" del encabezado imprime cada dato en su propia línea
# ("Cierre" / "actual" / "27/08/26"), por eso "Cierre" y "Vencimiento" van
# con mayúscula y \s+ (no espacio literal) para cruzar los saltos de
# línea entre palabras -- "actual" en minúscula evita matchear
# "Próximo\ncierre"/"Próximo\nvencimiento" (van en minúscula ahí).
_RE_CIERRE_ACTUAL = re.compile(r"Cierre\s+actual\s+(\d{2})/(\d{2})/(\d{2})")
_RE_VENCIMIENTO_ACTUAL = re.compile(r"Vencimiento\s+actual\s+(\d{2})/(\d{2})/(\d{2})")
_RE_PROXIMO_CIERRE = re.compile(r"Pr[oó]ximo\s+cierre\s+(\d{2})/(\d{2})/(\d{2})")
_RE_PROXIMO_VENCIMIENTO = re.compile(r"Pr[oó]ximo\s+vencimiento\s+(\d{2})/(\d{2})/(\d{2})")

# "Total a pagar" aparece dos veces en el PDF: acá (encabezado, en 3
# líneas separadas -- "Total a pagar" / "En pesos" / "$ X") y de nuevo al
# final junto a "Impuestos, intereses y percepciones", en una sola línea
# ("Total a pagar $ X U$S 0,00"). Exigir "En pesos" en el medio ancla acá
# la del encabezado -- la del final no tiene esa palabra en el medio, no
# matchea por casualidad. Es el SALDO ACTUAL completo (consumos +
# impuestos + saldo remanente del resumen anterior), no la suma de
# consumos nuevos (eso es detectar_total_consumos/"Subtotal de") -- mismo
# concepto que el "SALDO ACTUAL" que ya usan los importadores de Visa/
# Mastercard del BNA para el bruto de CARGAS MANUALES.
_RE_TOTAL_A_PAGAR = re.compile(rf"Total a pagar\s+En pesos\s+\$\s*({_RE_MONTO})")
_RE_LINEA = re.compile(
    r"^(?P<desc>.+?)"
    r"(?:\s+(?P<cuota_n>\d+)\s+de\s+(?P<cuota_total>\d+))?"
    rf"\s+(?P<comprobante>\d{{6}})\s+\$\s*(?P<monto>{_RE_MONTO})\s*$"
)


def detectar_tipo(texto: str) -> Optional[str]:
    """'VISA' | 'AMEX' | None."""
    m = _RE_TARJETA_TIPO.search(texto)
    if not m:
        return None
    return "AMEX" if m.group(1).upper().replace(" ", "").startswith("AMERICAN") else "VISA"


def detectar_titular(texto: str) -> Optional[str]:
    m = _RE_TITULAR.search(texto)
    return m.group(1).strip() if m else None


def detectar_ultimos4(texto: str) -> Optional[str]:
    m = _RE_ULTIMOS4.search(texto)
    return m.group(1) if m else None


def detectar_cierre(texto: str) -> Optional[dict]:
    """{dia, mes, anio} del "Cierre actual" del encabezado, o None."""
    m = _RE_CIERRE_ACTUAL.search(texto)
    if not m:
        return None
    return {"dia": int(m.group(1)), "mes": int(m.group(2)), "anio": int(m.group(3))}


def detectar_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes, anio} del "Vencimiento actual" del encabezado, o None."""
    m = _RE_VENCIMIENTO_ACTUAL.search(texto)
    if not m:
        return None
    return {"dia": int(m.group(1)), "mes": int(m.group(2)), "anio": int(m.group(3))}


def detectar_proximo_cierre(texto: str) -> Optional[dict]:
    """{dia, mes, anio} del "Próximo cierre" del encabezado, o None."""
    m = _RE_PROXIMO_CIERRE.search(texto)
    if not m:
        return None
    return {"dia": int(m.group(1)), "mes": int(m.group(2)), "anio": int(m.group(3))}


def detectar_proximo_vencimiento(texto: str) -> Optional[dict]:
    """{dia, mes, anio} del "Próximo vencimiento" del encabezado, o None."""
    m = _RE_PROXIMO_VENCIMIENTO.search(texto)
    if not m:
        return None
    return {"dia": int(m.group(1)), "mes": int(m.group(2)), "anio": int(m.group(3))}


def detectar_saldo_actual(texto: str) -> Optional[str]:
    """Monto de "Total a pagar" del encabezado -- el SALDO ACTUAL completo
    de la tarjeta (bruto), no la suma de consumos nuevos."""
    m = _RE_TOTAL_A_PAGAR.search(texto)
    return m.group(1) if m else None


def detectar_total_consumos(texto: str) -> Optional[str]:
    """Monto que el propio PDF declara en "Subtotal de {TITULAR}" --
    equivalente al "Total Consumos de {TITULAR}" del formato viejo, sirve
    para la misma reconciliación (ver services/pdf_estado_cuenta.py)."""
    m = _RE_SUBTOTAL.search(texto)
    return m.group(2) if m else None


def parsear_consumos(texto: str) -> list[dict]:
    """[{referencia, dia, mes, anio, comercio, monto_texto, cuota_actual,
    cuotas}, ...] -- solo los renglones entre "Movimientos de {TITULAR}"
    y "Subtotal de {TITULAR}" (antes de eso están el saldo anterior y los
    pagos, no son consumos nuevos; después son impuestos/legales)."""
    m_inicio = re.search(r"Movimientos de .+", texto)
    if not m_inicio:
        return []
    m_fin = _RE_SUBTOTAL.search(texto, m_inicio.end())
    detalle = texto[m_inicio.end():m_fin.start() if m_fin else None]

    dia = mes = anio = None
    salida = []
    for linea in detalle.splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("Fecha ") or linea.startswith("Copia fiel"):
            continue
        if "terminada en" in linea.lower():
            continue  # subtítulo de la tarjeta dentro del bloque ("Visa crédito terminada en NNNN")
        resto = linea
        m_fecha = _RE_FECHA.match(linea)
        if m_fecha:
            dia, mes, anio, resto = m_fecha.group(1), m_fecha.group(2), m_fecha.group(3), m_fecha.group(4)
        if dia is None:
            continue
        m = _RE_LINEA.match(resto)
        if not m:
            continue
        cuota_n, cuota_total = m.group("cuota_n"), m.group("cuota_total")
        salida.append({
            "referencia": m.group("comprobante"),
            "dia": int(dia), "mes": int(mes), "anio": int(anio),
            "comercio": m.group("desc").strip(),
            "monto_texto": m.group("monto"),
            "cuota_actual": int(cuota_n) if cuota_n else None,
            "cuotas": int(cuota_total) if cuota_total else None,
        })
    return salida
