# finance/santander_parser.py
"""Parsers de los mails de aviso de Santander (consumos con tarjeta y
transferencias), para el Gmail de un usuario secundario de la webapp (ej.
Dani, ago-3) -- mismo criterio que finance/bna_parser.py: funciones puras
sobre el cuerpo YA convertido a texto plano (gmail_watcher.html_a_texto),
sin IA, regex armados a partir de mails reales que Martin reenvió.

Diferencias con BNA que motivan un parser aparte en vez de sumarlo ahí:
- El asunto de un pago incluye el monto ("Pagaste $51.230,00", varía por
  mail) -- no se puede matchear el asunto completo como con BNA, solo el
  prefijo fijo "Pagaste $".
- El asunto de transferencia es fijo ("Aviso de transferencia") pero, a
  diferencia de BNA (Acreditada/Debitada), NO distingue enviada/recibida.
  El único mail real visto hasta ahora es una transferencia ENVIADA (tiene
  "Cuenta de origen" propia y "CBU de Destino" ajeno, sin "Cuenta de
  origen" ajena) -- parse_transferencia asume ese formato. Si aparece un
  mail de una recibida con otro formato, hace falta sumar un segundo
  parser (mismo patrón que BNA con parse_transferencia vs
  parse_transferencia_enviada).
- Los labels de las tablas HTML pueden llegar pegados al valor sin espacio
  ("Monto$51.230,00", "ComercioEQUUS") según cómo Gmail/el cliente colapsa
  las celdas -- los regex usan \\s* (no espacios fijos) entre label y
  valor para tolerar tanto "Monto: $X" como "Monto$X" como "Monto\\n$X".
"""

import re
from typing import Optional, Dict, Any

REMITENTE_SANTANDER = "mensajesyavisos@mails.santander.com.ar"

ASUNTO_PAGO_PREFIJO = "pagaste $"
ASUNTO_TRANSFERENCIA = "aviso de transferencia"


# ==========================================
# PAGO (consumo con tarjeta)
# Asunto: "Pagaste $<monto>" (el monto varía, no sirve para clasificar)
# ==========================================
_RE_PAGO_TARJETA = re.compile(
    r"consumo\s+con\s+la\s+Tarjeta\s+(.+?)\s+terminada\s+en\s*(\d{3,4})", re.IGNORECASE
)
_RE_PAGO_MONTO = re.compile(r"Monto\s*:?\s*\$?\s*([\d.,]+)")
_RE_PAGO_CUOTAS = re.compile(r"Cuotas\s*:?\s*(\d+)")
_RE_PAGO_COMERCIO = re.compile(r"Comercio\s*:?\s*(.+?)(?:\s*Fecha\s*:?|\n|$)")
_RE_PAGO_FECHA = re.compile(r"Fecha\s*:?\s*(\d{2}/\d{2}/\d{4})")
_RE_PAGO_HORA = re.compile(r"Hora\s*:?\s*(\d{2}:\d{2})")


def parse_pago(texto: str) -> Optional[Dict[str, Any]]:
    m_monto = _RE_PAGO_MONTO.search(texto)
    m_comercio = _RE_PAGO_COMERCIO.search(texto)
    m_fecha = _RE_PAGO_FECHA.search(texto)
    if not m_monto or not m_comercio or not m_fecha:
        return None

    m_tarjeta = _RE_PAGO_TARJETA.search(texto)
    m_cuotas = _RE_PAGO_CUOTAS.search(texto)
    m_hora = _RE_PAGO_HORA.search(texto)

    return {
        "tipo": "PAGO",
        "monto_texto": m_monto.group(1),
        "comercio": m_comercio.group(1).strip(" ,"),
        "fecha": m_fecha.group(1),
        "hora": m_hora.group(1) if m_hora else "",
        "cuotas": int(m_cuotas.group(1)) if m_cuotas else 1,
        "ultimos4": m_tarjeta.group(2)[-4:] if m_tarjeta else "",
        "tarjeta": m_tarjeta.group(1).strip() if m_tarjeta else "",
    }


# ==========================================
# TRANSFERENCIA (asumida ENVIADA, ver nota del módulo)
# ==========================================
_RE_TRANSF_IMPORTE = re.compile(r"Importe\s*:?\s*\$?\s*([\d.,]+)")
_RE_TRANSF_DESTINATARIO = re.compile(r"Destinatario\s*:?\s*(.+?)(?:\s*Cuenta de origen|\n|$)")
_RE_TRANSF_COMPROBANTE = re.compile(r"N[uú]mero de comprobante\s*:?\s*(\w+)")


def parse_transferencia(texto: str) -> Optional[Dict[str, Any]]:
    m_importe = _RE_TRANSF_IMPORTE.search(texto)
    if not m_importe:
        return None

    m_destinatario = _RE_TRANSF_DESTINATARIO.search(texto)
    m_comprobante = _RE_TRANSF_COMPROBANTE.search(texto)

    return {
        "tipo": "TRANSFERENCIA_ENVIADA",
        "monto_texto": m_importe.group(1),
        "quien": m_destinatario.group(1).strip() if m_destinatario else "",
        "id_transferencia": m_comprobante.group(1) if m_comprobante else "",
    }


def clasificar_mail(remitente: str, asunto: str) -> Optional[str]:
    """Devuelve 'PAGO' | 'TRANSFERENCIA' | None según remitente+asunto."""
    if REMITENTE_SANTANDER not in (remitente or "").lower():
        return None
    asunto_l = (asunto or "").lower()
    if asunto_l.startswith(ASUNTO_PAGO_PREFIJO):
        return "PAGO"
    if ASUNTO_TRANSFERENCIA in asunto_l:
        return "TRANSFERENCIA"
    return None


def parsear(tipo: str, texto: str) -> Optional[Dict[str, Any]]:
    if tipo == "PAGO":
        return parse_pago(texto)
    if tipo == "TRANSFERENCIA":
        return parse_transferencia(texto)
    return None
