# finance/utils.py
import re
import unicodedata
from datetime import date, datetime, timedelta

MESES = ["ene", "feb", "mar", "abr", "may", "jun",
         "jul", "ago", "sep", "oct", "nov", "dic"]


def mes_actual() -> str:
    n = datetime.now()
    return f"{MESES[n.month - 1]}-{str(n.year)[2:]}"


def meses_recientes(cantidad: int = 4) -> list:
    """Meses ofrecidos para imputar un consumo/transferencia, en formato
    'mmm-aa'. Ventana: mes anterior, mes actual, mes siguiente, mes+2.

    Motivo: los consumos con tarjeta se imputan al mes de VENCIMIENTO, que
    suele ser el actual o el siguiente. El anterior queda por si se carga
    algo con retraso.

    Extraída (jul-24) de handlers/mp_callbacks.py y handlers/bna_callbacks.py,
    que tenían la misma función copiada dos veces con nombre idéntico
    (_meses_recientes)."""
    now = datetime.now()
    out = []
    for offset in (-1, 0, 1, 2):
        total = (now.year * 12 + (now.month - 1)) + offset
        a, m = divmod(total, 12)
        out.append(f"{MESES[m]}-{str(a)[2:]}")
    return out[:cantidad]


def mes_anterior(mes_str: str) -> str:
    nombre, anio = mes_str.split("-")
    idx = MESES.index(nombre.lower().strip())
    anio_num = int(anio)
    if idx == 0:
        idx, anio_num = 11, anio_num - 1
    else:
        idx -= 1
    return f"{MESES[idx]}-{str(anio_num).zfill(2)}"


def esc_md(texto) -> str:
    """Escapa Markdown legacy de Telegram (_ * ` [). Tolera None/vacío
    (pasa tal cual) para poder usarse directo sobre campos opcionales."""
    if not texto:
        return texto
    s = str(texto)
    for ch in ("_", "*", "`", "["):
        s = s.replace(ch, "\\" + ch)
    return s


def norm(s: str) -> str:
    """minúsculas + sin tildes."""
    s = unicodedata.normalize("NFD", str(s).lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def fmt_pesos(v) -> str:
    return f"${v:,.0f}".replace(",", ".")


def enmascarar_email(email: str) -> str:
    """H8 (auditoría 7-sep-26): para logs -- deja identificar de quién es
    la línea sin dejar el email completo en texto plano. "martin@gmail.com"
    -> "m***@gmail.com"."""
    if not email or "@" not in email:
        return "***"
    local, _, dominio = email.partition("@")
    return f"{local[:1]}***@{dominio}"


def parse_fecha(v):
    """Fecha desde lo que devuelva gspread: 'jul-26', ISO, dd/mm/aaaa, serial."""
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    # {3,4} y no solo {3}: bug real (jul-29) -- Google Sheets con locale
    # es_AR/es_MX formatea septiembre como "sept" (4 letras), no "sep" como
    # el resto de los meses (todos naturalmente de 3). Con el regex viejo
    # (exactamente 3 letras), "sept-26" no matcheaba nada y la columna se
    # descartaba en silencio en cualquier lugar que lea headers formateados
    # (DashboardService, RESUMEN_PROYECTADO, etc.) -- confirmado en vivo
    # contra el Sheet real de Dani.
    m = re.match(r"^([a-zA-ZáéíóúÁÉÍÓÚ]{3,4})\.?[-/ ](\d{2}|\d{4})$", s)
    if m:
        t = norm(m.group(1))
        if t not in MESES and len(t) == 4:
            t = t[:3]
        if t in MESES:
            a = int(m.group(2))
            return date(a + 2000 if a < 100 else a, MESES.index(t) + 1, 1)
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    try:
        n = int(float(s))
        if 30000 < n < 60000:
            return date(1899, 12, 30) + timedelta(days=n)
    except (ValueError, TypeError):
        pass
    return None


def factor_deflactor(inflacion_por_mes: dict, mes_historico: str, mes_base: str):
    """Factor para llevar un monto nominal de 'mes_historico' a "pesos
    constantes" de 'mes_base' (mismo poder adquisitivo) — multiplicar el
    monto nominal por este factor para comparar meses distintos sin el
    sesgo de la inflación.

    inflacion_por_mes: {mes_str ('jul-26'): valor_pct (ej. 2.1)}.
    Acumula la inflación de cada mes ENTRE mes_historico (exclusive) y
    mes_base (inclusive) — el propio mes_historico no se cuenta, porque su
    inflación ya pasó antes de que ese peso "naciera" en ese mes.

    Devuelve None si falta el dato de inflación de algún mes en el medio
    (más vale no mostrar una comparación con un hueco silencioso que
    inventar un número), o si mes_historico no es igual/anterior a mes_base.
    """
    if mes_historico == mes_base:
        return 1.0
    factor = 1.0
    mes_iter = mes_base
    for _ in range(1200):  # guard: ~100 años, nunca debería iterar tanto
        if mes_iter == mes_historico:
            return factor
        pct = inflacion_por_mes.get(mes_iter)
        if pct is None:
            return None
        factor *= (1 + pct / 100)
        mes_iter = mes_anterior(mes_iter)
    return None


def mes_a_serial(mes_str: str) -> int:
    """Convierte un string de mes corto (ej: 'jul-26') al serial numérico
    de Excel correspondiente al 1° de ese mes.

    Onboarding Fase 1, lote 2, tajada B1 (9-sep-26): movida acá desde
    SheetsService.mes_a_serial (era @staticmethod, puro cálculo sin
    gspread) -- SheetsService la sigue exponiendo como wrapper de
    compatibilidad para sus callers legacy (bot, scripts)."""
    partes = mes_str.split("-")
    try:
        mes_num = MESES.index(partes[0].lower().strip()) + 1
        anio = 2000 + int(partes[1].strip())
        d = date(anio, mes_num, 1)
        return (d - date(1899, 12, 30)).days
    except (ValueError, IndexError) as e:
        raise ValueError(f"Formato de mes inválido '{mes_str}'. Debe ser 'mmm-aa' (ej: 'jul-26').") from e


def limpiar_numero(texto: str) -> int:
    """Formatea y limpia strings numéricos complejos enviados por el usuario.

    Convierte el resultado final estrictamente a ENTEROS (int).

    FIX: faltaba la rama de "solo puntos". Antes:
      "15.000"    -> 15        (¡mal! interpretaba el punto como decimal)
      "858.249"   -> 858       (¡mal!)
      "2.083.590" -> ValueError
    Ahora se trata igual que la rama de "solo comas": si hay más de un
    separador, o el último grupo tiene exactamente 3 dígitos, es separador
    de miles. Si el último grupo tiene 1 o 2 dígitos, es decimal.

    Onboarding Fase 1, lote 2, tajada B1 (9-sep-26): movida acá desde
    SheetsService.limpiar_numero (método de instancia que no usaba self,
    puro cálculo) -- SheetsService la sigue exponiendo como wrapper de
    compatibilidad para sus callers legacy (bot, scripts)."""
    if not texto:
        raise ValueError("El monto de texto provisto está vacío.")

    texto_limpio = str(texto).strip().replace(" ", "").replace("$", "")
    es_negativo = False

    if texto_limpio.startswith("(") and texto_limpio.endswith(")"):
        es_negativo = True
        texto_limpio = texto_limpio[1:-1]
    elif texto_limpio.startswith("-"):
        es_negativo = True
        texto_limpio = texto_limpio[1:]

    # Notación informal de miles ("2mil", "25k", "1.5mil")
    multiplicador = 1
    texto_lower = texto_limpio.lower()
    if texto_lower.endswith("mil"):
        multiplicador = 1000
        texto_limpio = texto_limpio[:-3]
    elif texto_lower.endswith("k"):
        multiplicador = 1000
        texto_limpio = texto_limpio[:-1]

    if not texto_limpio:
        raise ValueError(f"No se pudo convertir el texto '{texto}' en un número entero válido.")

    if "," in texto_limpio and "." in texto_limpio:
        # El último separador manda: el otro es de miles.
        if texto_limpio.rfind(",") > texto_limpio.rfind("."):
            texto_limpio = texto_limpio.replace(".", "").replace(",", ".")
        else:
            texto_limpio = texto_limpio.replace(",", "")
    elif "," in texto_limpio:
        partes = texto_limpio.split(",")
        if len(partes) == 2 and len(partes[-1]) <= 2:
            texto_limpio = texto_limpio.replace(",", ".")   # decimal: 1,50
        else:
            texto_limpio = texto_limpio.replace(",", "")    # miles: 2,083,590
    elif "." in texto_limpio:
        partes = texto_limpio.split(".")
        if len(partes) == 2 and len(partes[-1]) <= 2:
            pass                                            # decimal: 1.50
        else:
            texto_limpio = texto_limpio.replace(".", "")    # miles: 15.000 / 2.083.590

    try:
        valor = int(round(float(texto_limpio) * multiplicador))
        return -valor if es_negativo else valor
    except ValueError:
        raise ValueError(f"No se pudo convertir el texto '{texto}' en un número entero válido.")


def resolver_filas_por_etiqueta(columna_a: list, etiquetas: dict) -> dict:
    """Dado el contenido de una columna (lista de valores de arriba a abajo,
    índice 0 = fila 1) y un dict {clave: 'Texto exacto de la etiqueta'},
    devuelve {clave: numero_de_fila} buscando cada etiqueta por texto
    (insensible a mayúsculas/espacios de sobra) EN VEZ de asumir un número
    de fila fijo — inmune a que alguien inserte filas nuevas arriba.

    Si una etiqueta no aparece en la columna, esa clave simplemente no
    queda en el resultado (el caller decide si eso es un error o no).
    Bug real que esto reemplaza (julio 2026): RESUMEN_FILAS tenía números
    de fila hardcodeados para "ingresos"/"saldo" que quedaron mal cuando
    se agregaron filas de "Reintegro Papá/Tomas" arriba — el código seguía
    leyendo esas filas viejas sin darse cuenta, mostrando datos de OTRO
    concepto como si fueran ingresos/saldo.
    """
    resultado = {}
    pendientes = {k: str(v).strip().lower() for k, v in etiquetas.items()}
    for idx, valor in enumerate(columna_a, start=1):
        if not pendientes:
            break
        v_norm = str(valor).strip().lower()
        encontradas = [k for k, etq in pendientes.items() if v_norm == etq]
        for k in encontradas:
            resultado[k] = idx
            del pendientes[k]
    return resultado


def agregar_anual(datos_por_mes: dict, inflacion_por_mes: dict, dolar_por_mes: dict, mes_base: str) -> dict:
    """Suma una métrica (ej. 'saldo') a lo largo de un año, en 3 vistas:
    nominal (siempre), pesos constantes de mes_base (usa factor_deflactor)
    y equivalente USD (tasa del propio mes de cada monto). datos_por_mes:
    {mes_str ('jul-26'): monto_nominal} de UN año.

    'constantes'/'usd' quedan en None si falta el dato de ALGÚN mes del año
    (mejor mostrar "sin datos" que un total mezclando meses ajustados y sin
    ajustar) — los meses que faltan quedan en *_faltan para poder avisar
    cuáles. Movido de handlers/consultas.py (20-oct-26, reducción del bot a
    único avisador de consumos): /resumen_anual del bot se borró, pero esta
    agregación la sigue usando la webapp (webapp/backend/main.py, dashboard
    por año)."""
    nominal = sum(datos_por_mes.values())

    constantes, constantes_faltan = 0.0, []
    for mes, monto in datos_por_mes.items():
        f = factor_deflactor(inflacion_por_mes, mes, mes_base)
        if f is None:
            constantes_faltan.append(mes)
        else:
            constantes += monto * f

    usd, usd_faltan = 0.0, []
    for mes, monto in datos_por_mes.items():
        tasa = dolar_por_mes.get(mes)
        if not tasa:
            usd_faltan.append(mes)
        else:
            usd += monto / tasa

    return {
        "nominal": nominal,
        "constantes": constantes if not constantes_faltan else None,
        "constantes_faltan": sorted(constantes_faltan),
        "usd": usd if not usd_faltan else None,
        "usd_faltan": sorted(usd_faltan),
    }