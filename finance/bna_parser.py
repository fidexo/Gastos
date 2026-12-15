# finance/bna_parser.py
"""Parsers de los mails de notificación del BNA / infomistarjetas / misconsultas.

Cada función recibe el CUERPO del mail ya convertido a texto plano (sin tags
HTML) y devuelve un dict con los campos relevantes, o None si el texto no
matchea el patrón esperado (mail con formato distinto al conocido).

No se usa IA acá: son 3 formatos fijos y conocidos, regex alcanza y sobra.
Si el banco cambia el formato del mail, esto es lo primero que hay que
revisar (los regex son bastante permisivos con espacios pero exigen las
palabras clave tal cual las mandan hoy).
"""

import re
from html import unescape
from typing import Optional, Dict, Any



def html_a_texto(html: str) -> str:
    """Convierte el HTML del mail a texto plano simplificado.

    No usa BeautifulSoup a propósito (evitar dependencia extra): alcanza con
    sacar tags y des-escapar entidades para que los regex de abajo funcionen
    tanto si Gmail entrega el body como HTML o como texto ya limpio.
    """
    if not html:
        return ""
    texto = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    texto = re.sub(r"</(p|tr|div|td)>", "\n", texto, flags=re.IGNORECASE)
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = unescape(texto)
    texto = re.sub(r"[ \t]+", " ", texto)
    texto = re.sub(r"\n\s*\n+", "\n", texto)
    return texto.strip()


# ==========================================
# VISA — alertas@infomistarjetas.com
# Asunto: "Novedades de tus transacciones"
# ==========================================
_RE_VISA = re.compile(
    r"autorizaci[oó]n\s+de\w*\s+(?:consumo|d[eé]bito\s+autom[aá]tico)\s+de\s*\$\s*([\d.,]+)"
    r"(?:\s+en\s+(\d+)\s+cuotas)?"
    r"\s+en\s+el\s+establecimiento\s+"
    r"(.+?)\s*,?\s+el\s+d[ií]a\s+(\d{2}/\d{2}/\d{4})\s+a\s+las\s+(\d{2}:\d{2})\s*hs"
    r".*?finalizada\s+en\s+(\d{3,4})",
    re.IGNORECASE | re.DOTALL,
)


def parse_visa(texto: str) -> Optional[Dict[str, Any]]:
    m = _RE_VISA.search(texto)
    if not m:
        return None
    return {
        "tipo": "VISA",
        "monto_texto": m.group(1),
        "comercio": m.group(3).strip(" ,"),
        "fecha": m.group(4),   # dd/mm/aaaa
        "hora": m.group(5),
        "ultimos4": m.group(6)[-4:],
        "cuotas": int(m.group(2)) if m.group(2) else 1,
    }


# ==========================================
# MASTERCARD — alertas@misconsultas.com.ar
# Asunto: "Aviso de consumo con tarjeta"
# ==========================================
_RE_MASTER_CAMPOS = {
    # No-greedy + corte en "Importe:" o salto de línea: en el mail directo
    # cada campo está en su propia línea, así que "Comercio: X\n" ya corta
    # bien. Pero un mail REENVIADO suele aplanar los saltos de línea (todo
    # queda en un renglón separado por espacios) — sin este corte explícito,
    # el ".+" original se comía todos los campos siguientes de yapa.
    "comercio": re.compile(r"Comercio:\s*(.+?)(?:\s+Importe:|\n|$)"),
    "monto_texto": re.compile(r"Importe:\s*([\d.,]+)"),
    "fecha": re.compile(r"Fecha:\s*(\d{2}/\d{2}/\d{4})"),
    "hora": re.compile(r"Hora:\s*(\d{2}:\d{2})"),
    "cuotas": re.compile(r"Cantidad\s+cuotas:\s*0*(\d+)"),
    "estado": re.compile(r"Estado:\s*(\w+)"),
    "ultimos4": re.compile(r"[UÚ]ltimos\s+4\s+d[ií]gitos.*?:\s*(\d{4})"),
    # Valores conocidos nada más (COMPRA / COMPRA REVERSADA) -- un \w+
    # suelto se comía el campo siguiente en mails reenviados (sin saltos
    # de línea, \s también matchea el \n real así que "\s+\w+" arrastraba
    # "Comercio" de la línea de abajo).
    "tipo_mov": re.compile(r"Tipo\s+de\s+Movimiento:\s*(COMPRA(?:\s+REVERSADA)?)", re.IGNORECASE),
}


def parse_master(texto: str) -> Optional[Dict[str, Any]]:
    out: Dict[str, Any] = {"tipo": "MASTER"}
    for campo, rx in _RE_MASTER_CAMPOS.items():
        m = rx.search(texto)
        if not m:
            # comercio, monto, fecha son obligatorios; el resto es opcional
            if campo in ("comercio", "monto_texto", "fecha"):
                return None
            continue
        out[campo] = m.group(1).strip()

    if "comercio" not in out or "monto_texto" not in out or "fecha" not in out:
        return None

    out["cuotas"] = int(out.get("cuotas", 1) or 1)
    out.setdefault("ultimos4", "")
    out.setdefault("hora", "")

    # Si vino "Estado" y no es APROBADA, no es un consumo real (rechazado, etc.)
    if out.get("estado") and out["estado"].strip().upper() != "APROBADA":
        return None

    return out


def es_reversa(datos: Dict[str, Any]) -> bool:
    """True si el mail es la reversa/anulación de un consumo (BNA manda un
    mail aparte, mismo comercio/importe/fecha que la compra original) --
    ver gmail_watcher_webapp.py: compra + reversa del mismo consumo se
    anulan entre sí, no se cargan como dos gastos."""
    return "REVERSADA" in (datos.get("tipo_mov") or "").upper()


# ==========================================
# TRANSFERENCIAS — noreply@bnainfo.bna.com.ar
# Asunto: "Transferencia Acreditada - dd/mm/aaaa hh:mm"
# ==========================================
_RE_TRANSF_MONTO = re.compile(r"Importe\s*\$?\s*([\d.,]+)")
_RE_TRANSF_ORIGEN = re.compile(r"Nombre\s+del\s+Originante\s*(.+)")
_RE_TRANSF_FECHA = re.compile(
    r"recibida\s+el\s+d[ií]a\s+(\d{2}/\d{2}/\d{4})\s+a\s+las\s+(\d{2}:\d{2}):\d{2}"
)
_RE_TRANSF_ID = re.compile(r"Identificador\s+de\s+Transferencia\s*([A-Z0-9]+)")


def parse_transferencia(texto: str) -> Optional[Dict[str, Any]]:
    m_monto = _RE_TRANSF_MONTO.search(texto)
    m_origen = _RE_TRANSF_ORIGEN.search(texto)
    m_fecha = _RE_TRANSF_FECHA.search(texto)
    m_id = _RE_TRANSF_ID.search(texto)
    if not m_monto or not m_fecha:
        return None

    return {
        "tipo": "TRANSFERENCIA",
        "monto_texto": m_monto.group(1),
        "quien": (m_origen.group(1).strip() if m_origen else ""),
        "fecha": m_fecha.group(1),
        "hora": m_fecha.group(2),
        "id_transferencia": (m_id.group(1) if m_id else ""),
    }


# ==========================================
# TRANSFERENCIAS SALIENTES — mismo remitente, asunto "Transferencia Debitada"
# Martin envía la plata (no la recibe) -> se carga como gasto normal
# (positivo), al revés que parse_transferencia (recibida = negativo).
#
# "Nombre del Destinatario" viene casi siempre VACÍO en los mails reales
# (el campo queda en blanco, seguido directo por "CBU Crédito") — por eso
# NO se intenta extraer un nombre acá, a diferencia de parse_transferencia:
# un regex posicional sobre una etiqueta vacía terminaría capturando la
# etiqueta siguiente entera como si fuera el nombre.
# ==========================================
_RE_TRANSF_ENVIADA_MONTO = re.compile(r"Importe\s*\n?\s*\$?\s*([\d.,]+)")
_RE_TRANSF_ENVIADA_FECHA = re.compile(
    r"generada\s+el\s+d[ií]a\s+(\d{2}/\d{2}/\d{4})\s+a\s+las\s+(\d{2}:\d{2}):\d{2}"
)
_RE_TRANSF_ENVIADA_ID = re.compile(r"Identificador\s+de\s+Transferencia\s*\n?\s*([A-Z0-9]+)")
# El nombre nunca viene (ver arriba), pero el CBU de destino sí -- mismo
# fallback que ya usa Santander cuando no hay nombre ("Transferencia
# enviada a <CUIT/CBU>", ver finance/santander_parser.py) en vez de un
# genérico "Transferencia enviada" sin ningún dato de a quién.
_RE_TRANSF_ENVIADA_CBU_CREDITO = re.compile(r"CBU\s+Cr[eé]dito\s*\n?\s*(\d+)")

# ==========================================
# TRANSFERENCIAS SALIENTES, formato nuevo de BNA+ -- noresponder@bnanet.bna.com.ar
# Asunto: "Aviso de transferencia" (ago-26, mail real de Martin: BNA
# reemplazó/sumó este formato más simple sobre "Transferencia Debitada").
# Cuerpo: "Realizaste una transferencia a <DESTINATARIO> por $ <MONTO>."
# -- sin fecha/hora/id, pero SÍ trae el nombre del destinatario, mejor que
# el formato viejo (ver comentario arriba). El resto del flujo ya tolera
# fecha/hora/id vacíos (gmail_watcher.py::_notificar_transferencia usa
# .get(..., "") en todos lados), así que no hace falta inventar nada.
#
# El asunto es genérico ("Aviso de transferencia", sin "enviada"/"recibida")
# -- mismo caso ya documentado en finance/santander_parser.py: el único mail
# real visto hasta ahora es una ENVIADA ("Realizaste"), se asume esa
# dirección. Si aparece una recibida ("Recibiste una transferencia..."),
# hace falta un segundo parser que la distinga por el cuerpo, no por el
# asunto (mismo patrón que Santander ya tiene documentado para este caso).
# ==========================================
_RE_TRANSF_ENVIADA_NUEVA = re.compile(
    # ",\d{2}" fijo al final (siempre 2 decimales) en vez de "[\d.,]+"
    # -- greedy sobre el punto final de la oración ("...$ 102.111,00.")
    # si no, capturaba el punto de cierre como si fuera parte del monto.
    r"Realizaste\s+una\s+transferencia\s+a\s+(.+?)\s+por\s*\$\s*([\d.]+,\d{2})", re.IGNORECASE
)


def parse_transferencia_enviada(texto: str) -> Optional[Dict[str, Any]]:
    m_monto = _RE_TRANSF_ENVIADA_MONTO.search(texto)
    m_fecha = _RE_TRANSF_ENVIADA_FECHA.search(texto)
    if m_monto and m_fecha:
        m_id = _RE_TRANSF_ENVIADA_ID.search(texto)
        m_cbu = _RE_TRANSF_ENVIADA_CBU_CREDITO.search(texto)
        return {
            "tipo": "TRANSFERENCIA_ENVIADA",
            "monto_texto": m_monto.group(1),
            "quien": "",
            "cbu_destino": (m_cbu.group(1) if m_cbu else ""),
            "fecha": m_fecha.group(1),
            "hora": m_fecha.group(2),
            "id_transferencia": (m_id.group(1) if m_id else ""),
        }

    m_nueva = _RE_TRANSF_ENVIADA_NUEVA.search(texto)
    if m_nueva:
        return {
            "tipo": "TRANSFERENCIA_ENVIADA",
            "monto_texto": m_nueva.group(2),
            "quien": m_nueva.group(1).strip(),
            "cbu_destino": "",
            "fecha": "",
            "hora": "",
            "id_transferencia": "",
        }

    return None


# ==========================================
# DEBIN — mismo remitente que transferencias, asunto "Debin Acreditado".
# Un Debin de un tercero (ej. MercadoLibre devolviendo un reembolso) es
# indistinguible por asunto de la cuenta de inversión propia (Cocos
# Capital) devolviendo plata invertida -- la única forma de distinguirlos
# es el CUIT del pagador, que está en el CUERPO del mail, no en el asunto.
# Por eso clasificar_mail ya no decide acá "ignorar": siempre clasifica
# como DEBIN, y quien la llama (GmailBNAWatcher/gmail_watcher_webapp)
# parsea el cuerpo y compara cuit_pagador contra CUIT_COCOS_CAPITAL recién
# ahí (ago-5, pedido real de Martin: un Debin de MercadoLibre nunca se
# notificaba porque el asunto solo alcanzaba para "es un Debin", no para
# "es MI plata volviendo").
# ==========================================
CUIT_COCOS_CAPITAL = "30708424478"

_RE_DEBIN_FECHA = re.compile(
    r"recibida\s+el\s+d[ií]a\s+(\d{2}/\d{2}/\d{4})\s+a\s+las\s+(\d{2}:\d{2}):\d{2}"
)
_RE_DEBIN_MONTO = re.compile(r"Importe\s*\$?\s*([\d.,]+)")
_RE_DEBIN_CUIT = re.compile(r"CUIT\s+del\s+Pagador\s*(\d+)")
_RE_DEBIN_NOMBRE = re.compile(r"Nombre\s+del\s+Pagador\s*(.+?)(?:\s+Puede\s+consultar|\n|$)")
_RE_DEBIN_ID = re.compile(r"Identificador\s+del\s+Debin\s*([A-Za-z0-9]+)")


def parse_debin(texto: str) -> Optional[Dict[str, Any]]:
    m_fecha = _RE_DEBIN_FECHA.search(texto)
    m_monto = _RE_DEBIN_MONTO.search(texto)
    if not m_fecha or not m_monto:
        return None
    m_cuit = _RE_DEBIN_CUIT.search(texto)
    m_nombre = _RE_DEBIN_NOMBRE.search(texto)
    m_id = _RE_DEBIN_ID.search(texto)
    return {
        "tipo": "DEBIN",
        "monto_texto": m_monto.group(1),
        "quien": (m_nombre.group(1).strip() if m_nombre else ""),
        "cuit_pagador": (m_cuit.group(1) if m_cuit else ""),
        "fecha": m_fecha.group(1),
        "hora": m_fecha.group(2),
        "id_debin": (m_id.group(1) if m_id else ""),
    }


# ==========================================
# Dispatcher según remitente/asunto (lo usa GmailBNAWatcher)
# ==========================================
REMITENTE_VISA = "alertas@infomistarjetas.com"
REMITENTE_MASTER = "alertas@misconsultas.com.ar"
REMITENTE_TRANSFERENCIA = "noreply@bnainfo.bna.com.ar"
# BNA+ (ago-26), formato nuevo de aviso de transferencia enviada -- ver
# parse_transferencia_enviada más arriba. Remitente y dominio distintos de
# REMITENTE_TRANSFERENCIA (bnanet vs bnainfo), no reemplaza al viejo, se
# suma.
REMITENTE_TRANSFERENCIA_NUEVA = "noresponder@bnanet.bna.com.ar"

ASUNTO_VISA = "Novedades de tus transacciones"
ASUNTO_MASTER = "Aviso de consumo con tarjeta"
ASUNTO_TRANSFERENCIA = "Transferencia Acreditada"
ASUNTO_TRANSFERENCIA_ENVIADA = "Transferencia Debitada"
ASUNTO_TRANSFERENCIA_ENVIADA_NUEVA = "Aviso de transferencia"
ASUNTO_DEBIN = "Debin Acreditado"


def clasificar_mail(remitente: str, asunto: str) -> Optional[str]:
    """Devuelve 'VISA' | 'MASTER' | 'TRANSFERENCIA' | 'TRANSFERENCIA_ENVIADA' |
    'DEBIN' | None según remitente+asunto. DEBIN todavía puede ser plata
    propia (Cocos Capital) -- eso se filtra después de parsear el cuerpo,
    ver CUIT_COCOS_CAPITAL."""
    remitente = (remitente or "").lower()
    asunto = (asunto or "")
    asunto_l = asunto.lower()
    if REMITENTE_VISA in remitente and ASUNTO_VISA.lower() in asunto_l:
        return "VISA"
    if REMITENTE_MASTER in remitente and ASUNTO_MASTER.lower() in asunto_l:
        return "MASTER"
    if REMITENTE_TRANSFERENCIA in remitente:
        if ASUNTO_TRANSFERENCIA_ENVIADA.lower() in asunto_l:
            return "TRANSFERENCIA_ENVIADA"
        if ASUNTO_TRANSFERENCIA.lower() in asunto_l:
            return "TRANSFERENCIA"
        if ASUNTO_DEBIN.lower() in asunto_l:
            return "DEBIN"
    if REMITENTE_TRANSFERENCIA_NUEVA in remitente and ASUNTO_TRANSFERENCIA_ENVIADA_NUEVA.lower() in asunto_l:
        return "TRANSFERENCIA_ENVIADA"
    return None


def parsear(tipo: str, texto: str) -> Optional[Dict[str, Any]]:
    if tipo == "VISA":
        return parse_visa(texto)
    if tipo == "MASTER":
        return parse_master(texto)
    if tipo == "TRANSFERENCIA":
        return parse_transferencia(texto)
    if tipo == "TRANSFERENCIA_ENVIADA":
        return parse_transferencia_enviada(texto)
    if tipo == "DEBIN":
        return parse_debin(texto)
    return None
