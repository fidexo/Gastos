# services/sheets.py
import asyncio
import copy
import json
import logging
import threading
import time
from datetime import date, datetime
from typing import Optional, Any

import gspread
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from gspread.exceptions import APIError, WorksheetNotFound

from finance.utils import (
    norm as _norm, MESES as _MESES, parse_fecha as _parse_fecha,
    mes_a_serial as _mes_a_serial, limpiar_numero as _limpiar_numero,
)

logger = logging.getLogger(__name__)
_TOKEN_PREFIX = "fc1:"

# Locks a nivel de MÓDULO (no de instancia) por spreadsheet_id -- bug real
# (ago-13): sync_gmail_secundarios_job y sync_mp_secundarios_job
# (services/scheduler.py) corren cada uno cada 5 min, con solo ~15s de
# offset, y cada corrida crea una SheetsService NUEVA por usuario (no
# reusa la instancia anterior) -- cualquier lock de instancia se pierde
# entre corridas y no protege nada entre los dos jobs. Confirmado en
# producción: los dos jobs, para un usuario con MP y Gmail conectados,
# podían llamar a registrar_movimiento_detectado casi al mismo tiempo --
# esa función terminaba en ws.append_row() sin ningún lock, y bajo una
# ráfaga de escrituras casi simultáneas la detección de "dónde sigue la
# tabla" de la API de Sheets se confundía, corriendo cada fila nueva más a
# la derecha que la anterior (terminó en 581 columnas con 34 movimientos
# duplicados en el incidente real). Desde A1 (8-sep-26, desligar Sheets)
# registrar_movimiento_detectado ya no escribe nada en Sheets -- el lock
# sigue en pie serializando el upsert a Postgres entre esos mismos dos
# jobs. Un dict module-level sobrevive entre instancias de SheetsService
# del mismo proceso, así que serializa las dos corridas del scheduler igual.
# ponytail: lock en memoria de un solo proceso -- si algún día hay más de
# un proceso escribiendo la misma hoja (ej. Cloud Run con >1 instancia,
# ver max-instances=1 ya aplicado por el mismo motivo), esto no alcanza,
# hace falta un lock distribuido.
_movimientos_detectados_locks: dict[str, asyncio.Lock] = {}
_movimientos_detectados_locks_mutex = asyncio.Lock()


async def _lock_movimientos_detectados(spreadsheet_id: str) -> asyncio.Lock:
    async with _movimientos_detectados_locks_mutex:
        if spreadsheet_id not in _movimientos_detectados_locks:
            _movimientos_detectados_locks[spreadsheet_id] = asyncio.Lock()
        return _movimientos_detectados_locks[spreadsheet_id]


def _token_cipher() -> MultiFernet:
    """Clave de Secret Manager; nunca se persiste junto al token cifrado.

    Admite varias claves separadas por coma para rotar sin cortar nada
    (rotación 4-dic-26): cifra siempre con la PRIMERA y descifra con
    cualquiera. Cada conexión se re-cifra sola la próxima vez que se guarda
    (refresh de token); después se saca la clave vieja del secreto."""
    from config import OAUTH_TOKEN_ENCRYPTION_KEY
    claves = [c.strip() for c in (OAUTH_TOKEN_ENCRYPTION_KEY or "").split(",") if c.strip()]
    if not claves:
        raise RuntimeError("Falta OAUTH_TOKEN_ENCRYPTION_KEY para cifrar tokens OAuth.")
    try:
        return MultiFernet([Fernet(c.encode()) for c in claves])
    except (TypeError, ValueError) as exc:
        raise RuntimeError("OAUTH_TOKEN_ENCRYPTION_KEY no es una clave Fernet válida.") from exc


def _cifrar_token(token: str) -> str:
    if not token:
        return ""
    return _TOKEN_PREFIX + _token_cipher().encrypt(token.encode()).decode()


def _descifrar_token(valor: str) -> str | None:
    if not valor:
        return ""
    if not valor.startswith(_TOKEN_PREFIX):
        # Nunca reutilizar secreto en texto plano: fuerza una reconexión única.
        return None
    try:
        return _token_cipher().decrypt(valor[len(_TOKEN_PREFIX):].encode()).decode()
    except (InvalidToken, UnicodeDecodeError) as exc:
        raise RuntimeError("No se pudo descifrar un token OAuth; reconectá la cuenta.") from exc


def _con_retry(fn, intentos=3, esperas=(4, 12)):
    """Reintenta ante 429 (cuota de Google). Uso: _con_retry(lambda: ws.get_all_values())

    Backoff corto (4s, 12s) en vez de 15s fijo (ago-3): esto corre dentro de
    un asyncio.to_thread, así que no congela el resto del proceso, pero SÍ
    bloquea el request puntual que lo disparó -- con 15s fijo x2 reintentos
    ese request quedaba colgado hasta 30s, sentido como "se traba la app"."""
    import time
    from gspread.exceptions import APIError
    for i in range(intentos):
        try:
            return fn()
        except APIError as e:
            if "429" in str(e) and i < intentos - 1:
                espera = esperas[min(i, len(esperas) - 1)]
                logger.warning(f"Sheets 429: reintento {i+1}/{intentos-1} en {espera}s")
                time.sleep(espera)
                continue
            raise


def _comercio_matchea(comercio_mail_norm: str, comercio_pdf_norm: str) -> bool:
    """True si el comercio de MAILS_BNA (ya normalizado con _norm) matchea
    contra el del PDF (también normalizado) -- usado por buscar_resuelto_
    mail_bna (Fase 5) para decidir si dos consumos son el mismo gasto.
    Simétrico a propósito: no hay forma
    de saber de antemano cuál lado (mail o PDF) trae el nombre más
    completo -- ver los dos bugs reales de abajo, cada uno en una
    dirección distinta.

    Bug real "Federación Patronal" (24-ago-26): el PDF puede traer el
    comercio pegado a un código de referencia sin espacio (el mail decía
    "FEDERACION PATRONAL", el PDF real trajo "FEDERACION PAT0001234567890-
    044-000") -- exigir el string completo del mail como substring del PDF
    nunca matcheaba. Se relaja a aceptar también que matchee solo la
    PRIMERA palabra de cualquiera de los dos lados: para comercios de un
    solo token (la inmensa mayoría -- "MERPAGO*XXX", "PAYU*AR*XXX",
    "DLO*XXX") la primera palabra ES el string completo, así que no hay
    relajación real ahí; solo afloja para nombres de banco genuinos de
    varias palabras, donde la primera ya alcanza para identificar al
    comercio sin ambigüedad. `len >= 4` evita que una palabra corta/
    genérica ("DE", "LA") dispare un match de casualidad.

    Bug real "Rappi" (24-ago-26, mismo día): acá fue el mail el que trajo
    el nombre MÁS largo ("DLO*Rappi", con el prefijo del agregador de
    pago) contra el PDF con el nombre bare ("RAPPI", sin "DLO*") -- la
    dirección contraria al caso de arriba. El substring completo SÍ
    matchea ("rappi" está dentro de "dlo*rappi"), pero antes esta función
    solo probaba mail-en-pdf, nunca pdf-en-mail."""
    if not comercio_mail_norm or not comercio_pdf_norm:
        return False
    if comercio_mail_norm in comercio_pdf_norm or comercio_pdf_norm in comercio_mail_norm:
        return True
    palabra_mail = comercio_mail_norm.split()[0]
    palabra_pdf = comercio_pdf_norm.split()[0]
    if len(palabra_mail) >= 4 and palabra_mail in comercio_pdf_norm:
        return True
    if len(palabra_pdf) >= 4 and palabra_pdf in comercio_mail_norm:
        return True
    return False


class SheetsService:
    """Servicio de integración con Google Sheets.

    Abstrae toda la interacción con la API de Google de forma asincrónica,
    evitando congelar el hilo principal del bot de Telegram.
    """

    def __init__(
        self,
        spreadsheet_id: str,
        credentials_path: Optional[str] = None,
        client: Optional[gspread.Client] = None,
        database_url: Optional[str] = None,
        detected_movements_user_id: Optional[str] = None,
        detected_movements_store=None,
    ):
        self.spreadsheet_id = spreadsheet_id
        self._database_url = database_url
        self._client = client
        self._credentials_path = credentials_path
        self._spreadsheet = None
        self._detected_movements_user_id = detected_movements_user_id
        if detected_movements_store is not None:
            self._detected_movements_store = detected_movements_store
        elif database_url and detected_movements_user_id:
            from services.detected_movements_db import DetectedMovementsStore
            self._detected_movements_store = DetectedMovementsStore(database_url)
        else:
            self._detected_movements_store = None
        # gspread vuelve a pedir TODOS los metadatos del libro cada vez que
        # Spreadsheet.worksheet(nombre) se invoca. La webapp dispara varias
        # lecturas en paralelo al abrir una pantalla; sin este cache se llega
        # muy fácil a la cuota de lectura por minuto de Google Sheets (429).
        # Cacheamos objetos Worksheet, no valores: los datos siguen leyéndose
        # frescos en cada operación.
        self._worksheet_cache: dict[str, gspread.Worksheet] = {}
        self._lecturas_cache: dict[tuple, tuple[float, Any]] = {}
        self._lecturas_locks: dict[tuple, threading.Lock] = {}
        self._sheets_lock = threading.RLock()
        # Import de PDF de resumen (24-ago-26, bug real): un resumen con
        # muchos consumos tarda bastante (todo lo que procesar_pdf_bna_*
        # hace por request), y con --max-instances=1 igual pueden correr
        # DOS requests concurrentes en el mismo proceso (containerConcurrency
        # 80) si el usuario reintenta/recarga antes de que la primera
        # termine. Un lock más fino por id_mov debería alcanzar en teoría,
        # pero un resumen real terminó con varios Nro Op
        # duplicados 4-8 veces -- este lock GRUESO (una sola importación de
        # PDF a la vez por spreadsheet, sea cual sea la causa exacta de la
        # concurrencia) es la red de seguridad simple y robusta: mucho más
        # fácil de confiar que sincronizar perfectamente cada chequeo
        # puntual de existencia.
        self._lock_import_pdf = asyncio.Lock()

    def invalidar_cache_lecturas(self) -> None:
        """Descarta valores cacheados; conserva solo objetos Worksheet."""
        with self._sheets_lock:
            self._lecturas_cache.clear()

    def _leer_cacheado(self, clave: tuple, lector, ttl: int = 60, stale: int = 600):
        """Una lectura remota por clave, compartida y recuperable ante 429."""
        with self._sheets_lock:
            lock_clave = self._lecturas_locks.setdefault(clave, threading.Lock())

        # Solo serializa solicitudes idénticas. Lecturas de hojas/rangos
        # distintos pueden avanzar en paralelo y no alargan la carga inicial.
        with lock_clave:
            ahora = time.monotonic()
            with self._sheets_lock:
                previo = self._lecturas_cache.get(clave)
            if previo and ahora - previo[0] <= ttl:
                return copy.deepcopy(previo[1])
            try:
                valor = lector()
            except APIError as exc:
                if "429" in str(exc) and previo and ahora - previo[0] <= stale:
                    logger.warning("Sheets 429: usando cache stale para %s", clave)
                    return copy.deepcopy(previo[1])
                raise
            with self._sheets_lock:
                self._lecturas_cache[clave] = (ahora, copy.deepcopy(valor))
            return copy.deepcopy(valor)

    def leer_valores_cacheados(self, hoja: str, rango: str | None = None,
                                value_render_option: str | None = None):
        clave = ("values", hoja, rango, value_render_option)

        def cargar():
            ws = self._get_worksheet(hoja)
            kwargs = ({"value_render_option": value_render_option}
                      if value_render_option else {})
            return ws.get(rango, **kwargs) if rango else ws.get_all_values(**kwargs)

        return self._leer_cacheado(clave, cargar)

    @staticmethod
    def mes_a_serial(mes_str: str) -> int:
        """Wrapper de compatibilidad para callers legacy (bot, scripts) --
        implementación real en finance/utils.py (onboarding Fase 1, lote 2,
        tajada B1, 9-sep-26: era puro cálculo, no necesitaba vivir acá)."""
        return _mes_a_serial(mes_str)

    def _get_spreadsheet(self) -> gspread.Spreadsheet:
        """Obtiene la instancia de la planilla de forma perezosa (Lazy loading)."""
        with self._sheets_lock:
            if not self._spreadsheet:
                if not self._client:
                    if not self._credentials_path:
                        raise ValueError(
                            "Se requiere credentials_path o una instancia válida de gspread.Client."
                        )
                    self._client = gspread.service_account(
                        filename=self._credentials_path
                    )
                self._spreadsheet = self._client.open_by_key(self.spreadsheet_id)
            return self._spreadsheet

    def _get_worksheet(self, nombre: str) -> gspread.Worksheet:
        """Devuelve una hoja cacheada, serializando el único lookup remoto inicial.

        ``Spreadsheet.worksheet`` consulta metadatos remotos incluso si ya se
        abrió el libro. Centralizarlo evita picos de decenas de requests al
        cargar la UI y, por lo tanto, errores 429 de Sheets.
        """
        with self._sheets_lock:
            ws = self._worksheet_cache.get(nombre)
            if ws is None:
                ws = _con_retry(
                    lambda: self._get_spreadsheet().worksheet(nombre),
                    intentos=3,
                    esperas=(3, 8),
                )
                self._worksheet_cache[nombre] = ws
            return ws

    def _recordar_worksheet(self, ws: gspread.Worksheet) -> gspread.Worksheet:
        """Incorpora al cache una hoja creada en esta misma operación."""
        with self._sheets_lock:
            self._worksheet_cache[ws.title] = ws
        return ws

    def limpiar_numero(self, texto: str) -> int:
        """Wrapper de compatibilidad para callers legacy (bot, scripts) --
        implementación real en finance/utils.py (onboarding Fase 1, lote 2,
        tajada B1, 9-sep-26: no usaba self, no necesitaba vivir acá)."""
        return _limpiar_numero(texto)


    # ==========================================
    # LOGICA SÍNCRONA DE INTERACCIÓN (Ejecutada en hilos de asyncio)
    # ==========================================

    # ==========================================
    # INTERFAZ ASÍNCRONA PÚBLICA (Llamada desde Handlers)
    # ==========================================

    # Filas fijas de "TARJETAS BRUTO (referencia)" en CARGAS MANUALES --
    # SALDO ACTUAL completo de cada tarjeta (titular + adicionales), no solo
    # lo propio (23-ago-26, fase 1 de automatizar el cierre de resumen
    # desde el import de PDF -- ver services/pdf_estado_cuenta.py). Martin
    # confirmó (24-ago-26) que dejar esto 100% manual era el plan original
    # (ver docstring de pdf_estado_cuenta.py), pero el primer mes real
    # mostró que el paso manual simplemente no se corre -- CARGAS MANUALES/
    # GASTOS TC quedaron sin la columna del mes nuevo y `pagos.py` (deuda
    # real) quedó desactualizado. MP usa el mes de vencimiento impreso en
    # el resumen como período de Pagos.
    _FILAS_TARJETAS_BRUTO = {"visa": 3, "mastercard": 4, "mp": 5}
    _ETIQUETAS_TARJETAS_BRUTO = {3: "Visa", 4: "Mastercard", 5: "Tarjeta MP"}

    def _sync_actualizar_bruto_tarjeta(self, tarjeta: str, monto: float, columna: int, hoja_nombre: str) -> None:
        ws = self._get_worksheet(hoja_nombre)
        fila = self._FILAS_TARJETAS_BRUTO[tarjeta.lower()]
        esperado = self._ETIQUETAS_TARJETAS_BRUTO[fila]
        real = str(ws.cell(fila, 1).value or "").strip()
        if _norm(esperado) not in _norm(real):
            raise RuntimeError(
                f"CARGAS MANUALES cambió de estructura: la fila {fila} debería decir "
                f"'{esperado}' pero dice '{real}'. Revisar _FILAS_TARJETAS_BRUTO en services/sheets.py."
            )
        ws.update_cell(fila, columna, round(monto))

    async def actualizar_bruto_tarjeta(self, tarjeta: str, monto: float, mes_anio: str, hoja_nombre: str = "CARGAS MANUALES") -> None:
        """SALDO ACTUAL completo (titular + adicionales) de Visa/Mastercard
        para `mes_anio` -- pisa el valor si ya existe (un mismo PDF no
        debería subirse dos veces para el mismo mes/tarjeta; si pasa, el
        último gana, igual que un re-upload de la skill manual)."""
        if not self._database_url or not self._detected_movements_user_id:
            raise RuntimeError(
                "El bruto de tarjeta requiere DATABASE_URL y un user_id explicito.")
        from services.manual_charges_db import ManualChargesStore
        store = ManualChargesStore(self._database_url)
        try:
            await store.upsert_reemplazar(
                user_id=self._detected_movements_user_id,
                concept=tarjeta.lower(), period=mes_anio,
                amount=float(monto), confirmed=True)
        finally:
            await store.close()
        # _FILAS_TARJETAS_BRUTO es la sección "TARJETAS BRUTO (referencia)"
        # de CARGAS MANUALES -- existe SOLO en el Sheet de Martín. El nombre
        # de tarjeta no alcanza para decidir si el espejo aplica (bug real,
        # 3-sep-26: "visa" es una clave real de este mapa -- Dani también
        # tiene una tarjeta Visa, pero su Sheet no tiene hoja CARGAS
        # MANUALES en absoluto, así que "Visa" matcheaba por coincidencia de
        # nombre e intentaba escribir en una hoja ajena). Comparar contra
        # SHEET_ID (el Sheet master de Martín) en vez del nombre de tarjeta.
        from config import SHEET_ID
        if tarjeta.lower() not in self._FILAS_TARJETAS_BRUTO or self.spreadsheet_id != SHEET_ID:
            logger.info(
                "Bruto %s confirmado en Postgres; sin fila configurada para espejo Sheets.",
                tarjeta,
            )
            return
        try:
            columna = await self.verificar_mes_columna(hoja_nombre, mes_anio)
            if not columna:
                columna = await self.crear_columna_mes(hoja_nombre, mes_anio)
            await asyncio.to_thread(
                self._sync_actualizar_bruto_tarjeta, tarjeta, monto, columna, hoja_nombre)
        except Exception as exc:
            logger.warning(
                "Bruto %s confirmado en Postgres pero no reflejado en Sheets: %s",
                tarjeta, exc)

    def _sync_buscar_resuelto_mail_bna(
        self, comercio: str, monto, mes_str: str, cuotas: Optional[int] = None,
        tarjeta: Optional[str] = None, hoja_nombre: str = "MAILS_BNA",
    ) -> Optional[dict]:
        """Fase 5 (24-ago-26): busca en MAILS_BNA (o su equivalente por
        banco, MAILS_SANTANDER) un consumo YA resuelto durante el mes --
        categoría y compartido que Martin ya eligió al aceptar el mail --
        que matchee contra lo que trae el PDF, para escribirlo directo en
        GASTOS TC sin volver a pasar por Registros (evita el hueco real:
        hoy un consumo ya cargado por mail nunca llegaba a GASTOS TC, solo
        se descartaba del pendiente -- ver memoria feature-resumen-pdf-vs-
        compartido-diario). Match base (comercio substring normalizado +
        monto ±1 peso + mes imputado), afinado con dos señales más para
        bajar la ambigüedad a casi cero:
        Cuotas (siempre comparable, MAILS_BNA guarda 1 para pago único) y
        Últimos4 de tarjeta (solo Visa -- Mastercard no imprime la tarjeta
        por consumo en el PDF, `tarjeta=None` no filtra por eso). Sin
        categoría en la fila candidata, o 0 / 2+ candidatos: None, no se
        adivina cuál es (mismo criterio "no inventar datos" de siempre) --
        el consumo sigue el flujo normal (clasificar + pendiente).

        Bug real (24-ago-26): esto se llama una vez POR CONSUMO del PDF
        (`_resolver_contra_mails_bna`, services/pdf_estado_cuenta.py) -- un
        resumen de 47 consumos disparaba 47 lecturas separadas de MAILS_BNA
        y agotaba la cuota de lectura de Sheets a mitad de un import real
        (confirmado con Martin: "Quota exceeded for... Read requests").
        `leer_valores_cacheados` comparte una sola lectura remota por
        (hoja, rango, value_render_option) durante 60s -- los 47 consumos
        de la misma request quedan atrás de UNA lectura real, no 47, y si
        Sheets igual devuelve 429, sirve la última copia cacheada (hasta
        600s) en vez de fallar la request entera."""
        try:
            filas = self.leer_valores_cacheados(hoja_nombre, value_render_option="UNFORMATTED_VALUE")
        except WorksheetNotFound:
            return None
        mes_norm = mes_str.strip().lower()
        comercio_norm = _norm(comercio).strip()
        try:
            monto_obj = round(self.limpiar_numero(str(monto)))
        except Exception:
            return None
        candidatos = []
        for fila in filas[1:]:
            if len(fila) < 12:
                continue
            if len(fila) > 12 and str(fila[12]).strip().lower() == "papelera":
                continue
            f = _parse_fecha(fila[6])  # Mes Imputado
            if not f or f"{_MESES[f.month - 1]}-{str(f.year)[2:]}" != mes_norm:
                continue
            comercio_fila = _norm(str(fila[2])).strip()
            if not _comercio_matchea(comercio_fila, comercio_norm):
                continue
            try:
                monto_fila = round(self.limpiar_numero(str(fila[3])))
            except Exception:
                continue
            if abs(monto_fila - monto_obj) > 1:
                continue
            if cuotas is not None:
                try:
                    cuotas_fila = int(float(fila[5]))
                except (TypeError, ValueError):
                    cuotas_fila = 1
                if cuotas_fila != cuotas:
                    continue
            if tarjeta:
                ultimos4_fila = str(fila[4]).strip()
                if ultimos4_fila and ultimos4_fila != str(tarjeta).strip():
                    continue
            categoria_fila = str(fila[7]).strip()
            if not categoria_fila:
                continue
            compartido_tipo = str(fila[9]).strip()
            compartido_valor = None
            if compartido_tipo and compartido_tipo.upper() != "NO":
                try:
                    compartido_valor = self.limpiar_numero(str(fila[10]))
                except Exception:
                    compartido_valor = None
            candidatos.append({"categoria": categoria_fila, "compartido_valor": compartido_valor})
        return candidatos[0] if len(candidatos) == 1 else None

    async def buscar_resuelto_mail_bna(
        self, comercio: str, monto, mes_str: str, cuotas: Optional[int] = None,
        tarjeta: Optional[str] = None, hoja_nombre: str = "MAILS_BNA",
    ) -> Optional[dict]:
        return await asyncio.to_thread(
            self._sync_buscar_resuelto_mail_bna, comercio, monto, mes_str, cuotas, tarjeta, hoja_nombre)

    def _sync_buscar_categoria_cuota_historica(
        self, tarjeta: str, nro_op: str, hoja_nombre: str = "GASTOS TC",
    ) -> Optional[dict]:
        """Fase 6 (24-ago-26): para una cuota que es CONTINUACIÓN de un plan
        ya trackeado (cuota_actual > 1 -- la primera cuota ya se cargó algún
        mes anterior, con categoría ya elegida por Martin en su momento,
        directo o vía Fase 5), busca ese mismo Nro Op en el propio historial
        de GASTOS TC (cualquier mes, no solo el actual) y reusa su
        categoría/Compartido($). El Nro Op identifica al MISMO plan siempre
        (es la clave que usa el XLOOKUP de CUOTAS para todos los meses) --
        no hay ambigüedad que resolver, no es "inventar" un dato, es
        repetir uno que ya existe.

        Martin, 24-ago-26, real: tras aceptar los pendientes genuinamente
        nuevos de un resumen, notó que TODAS las cuotas en curso (2/18,
        23/24, 11/12, etc.) seguían quedando pendientes -- Fase 5 (mail) no
        las resuelve porque el banco no manda un mail nuevo por cada cuota
        del mes, solo al momento de la compra original. Esto cierra ese
        hueco con la misma idea de Fase 5 pero otra fuente."""
        filas = self.leer_valores_cacheados(hoja_nombre)
        tarjeta_norm = tarjeta.strip().upper()
        nro_op_norm = str(nro_op).strip()
        for idx in range(len(filas), 1, -1):
            fila = filas[idx - 1]
            if len(fila) < 6:
                continue
            if str(fila[2]).strip() != nro_op_norm:
                continue
            if str(fila[1]).strip().upper() != tarjeta_norm:
                continue
            categoria = str(fila[5]).strip()
            if not categoria:
                continue
            compartido_valor = None
            if len(fila) > 7 and str(fila[7]).strip():
                try:
                    compartido_valor = self.limpiar_numero(str(fila[7]))
                except Exception:
                    compartido_valor = None
            return {"categoria": categoria, "compartido_valor": compartido_valor}
        return None

    async def buscar_categoria_cuota_historica(
        self, tarjeta: str, nro_op: str, hoja_nombre: str = "GASTOS TC", *,
        comercio: str = "", monto=None, cuotas: Optional[int] = None,
    ) -> Optional[dict]:
        if not self._database_url or not self._detected_movements_user_id:
            raise RuntimeError(
                "La lectura historica de cuotas requiere DATABASE_URL y un user_id explicito.")
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.buscar_categoria_cuota_historica(
                self._detected_movements_user_id, tarjeta, nro_op,
                comercio=comercio, monto=monto, cuotas=cuotas)
        finally:
            await store.close()

    async def existe_instalment_cubierto(
        self, tarjeta: str, *, comercio: str, monto, due_period, cuotas: Optional[int],
    ) -> bool:
        if not self._database_url or not self._detected_movements_user_id:
            raise RuntimeError(
                "El chequeo de cobertura de cuotas requiere DATABASE_URL y un user_id explicito.")
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.existe_instalment_cubierto(
                self._detected_movements_user_id, tarjeta, comercio, float(monto),
                due_period, int(cuotas) if cuotas else 0)
        finally:
            await store.close()

    # ==========================================
    # DICCIONARIO BOT (aprendizaje de categorías)
    # ==========================================
    # Postgres-first desde antes del corte del 29-ago-26 (fincheck.
    # merchant_category_rules) -- el espejo de escritura a la hoja
    # "DICCIONARIO BOT" se retiró el 8-sep-26 (desligar Sheets, ver
    # servicios.personal_data_mirror). Solo queda la lectura productiva
    # (cargar_diccionario_bot, 100% Postgres) acá abajo.

    # ── Interfaz asíncrona pública ──

    async def cargar_diccionario_bot(self, hoja_nombre: str = "DICCIONARIO BOT") -> dict:
        """Devuelve el diccionario activo desde la fuente productiva Postgres.

        ``hoja_nombre`` queda por compatibilidad de firma; ya no se usa (el
        espejo de escritura a la hoja se retiró el 8-sep-26).
        """
        if not self._database_url or not self._detected_movements_user_id:
            raise RuntimeError("El diccionario requiere DATABASE_URL y un user_id explícito.")
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            filas = await store.listar_reglas_categoria(self._detected_movements_user_id)
            return {
                str(fila["pattern"]).strip().lower(): str(fila["category"]).strip()
                for fila in filas if str(fila.get("pattern") or "").strip()
            }
        finally:
            await store.close()

    async def agregar_palabra_diccionario_bot(self, palabra_clave: str, categoria: str, actor_email: str) -> None:
        from services.personal_data_mirror import agregar_palabra_diccionario
        await agregar_palabra_diccionario(palabra_clave, categoria, actor_email)

    async def actualizar_categoria_diccionario_bot(
        self, palabra_clave: str, categoria_nueva: str, actor_email: str,
    ) -> bool:
        from services.personal_data_mirror import actualizar_categoria_diccionario
        return await actualizar_categoria_diccionario(palabra_clave, categoria_nueva, actor_email)

    async def borrar_palabra_diccionario_bot(self, palabra_clave: str, actor_email: str) -> bool:
        from services.personal_data_mirror import borrar_palabra_diccionario
        return await borrar_palabra_diccionario(palabra_clave, actor_email)

    async def sync_contadores_diccionario_bot(self, contadores: dict, actor_email: str) -> None:
        from services.personal_data_mirror import sync_contadores_diccionario
        await sync_contadores_diccionario(contadores, actor_email)

    # ==========================================
    # MOVIMIENTOS DETECTADOS (bitácora de todo lo que ven los watchers de
    # BNA/MP, con estado PENDIENTE/CARGADO/IGNORADO)
    #
    # Antes, "pendientes" (los consumos/transferencias con botones Cargar/
    # Ignorar en Telegram) vivía SOLO en bot_data — cualquier reinicio del
    # bot los perdía para siempre, aunque el mail/pago ya estuviera marcado
    # "visto" (bug real, jul-26: varios consumos quedaron sin cargar cuando
    # el bot se reinició en el medio, y no había forma de recuperarlos salvo
    # sacándolos a mano de bna_vistos.json). Esta hoja es la fuente de
    # verdad de qué se detectó y qué se hizo con eso; al arrancar, main.py
    # relee lo que sigue en PENDIENTE y le "hace olvidar" esos IDs a los
    # watchers para que los vuelvan a ofrecer solos.
    # ==========================================
    HOJA_MOVIMIENTOS_DETECTADOS = "MOVIMIENTOS DETECTADOS"
    _CABECERA_MOVIMIENTOS_DETECTADOS = [
        "fecha_deteccion", "fuente", "id", "tipo", "detalle", "monto", "estado", "fecha_resolucion", "fecha_real",
        "mes_sugerido", "categoria_sugerida", "ledger_pendiente_json",
        "tarjeta", "ultimos4", "cuotas", "telegram_notificado_en", "monto_total",
    ]

    def _sync_asegurar_hoja_movimientos(self) -> None:
        if getattr(self, "_hoja_movimientos_lista", False):
            return
        try:
            ws = self._get_worksheet(self.HOJA_MOVIMIENTOS_DETECTADOS)
            # Migración de esquema (ago-26, ronda 3 -> ronda 4): esa ronda
            # agregó la columna L ledger_pendiente_json a la cabecera, pero
            # las hojas que ya existían (creadas con 11 columnas) se
            # quedaron angostas -- escribir en L fallaba en Sheets real con
            # "range exceeds grid limits", aceptar_movimiento capturaba esa
            # excepción y devolvía éxito igual (bug real: "Emova subte"
            # quedó PENDIENTE para siempre y se cargó 4 veces en GASTOS BOT
            # porque cada aceptar volvía a pasar el chequeo de estado).
            columnas_necesarias = len(self._CABECERA_MOVIMIENTOS_DETECTADOS)
            if ws.col_count < columnas_necesarias:
                _con_retry(lambda: ws.resize(cols=columnas_necesarias))
            cabecera = _con_retry(lambda: ws.row_values(1))
            if len(cabecera) < columnas_necesarias or cabecera[columnas_necesarias - 1] != "monto_total":
                _con_retry(lambda: ws.update(
                    values=[["ledger_pendiente_json", "tarjeta", "ultimos4", "cuotas", "telegram_notificado_en", "monto_total"]],
                    range_name="L1:Q1"))
        except WorksheetNotFound:
            ws = self._get_spreadsheet().add_worksheet(title=self.HOJA_MOVIMIENTOS_DETECTADOS, rows=2000,
                                                        cols=len(self._CABECERA_MOVIMIENTOS_DETECTADOS))
            _con_retry(lambda: ws.append_row(self._CABECERA_MOVIMIENTOS_DETECTADOS))
            self._recordar_worksheet(ws)
        self._hoja_movimientos_lista = True

    async def existe_movimiento_por_monto_fecha(self, monto, fecha_real: str, comercio: str = "") -> bool:
        store, user_id = self._detected_movements_context()
        return await store.existe_monto_fecha(
            user_id, self.limpiar_numero(str(monto)), fecha_real, comercio)

    async def existe_en_gastos_bot(
        self, monto, comercio: str, hoja_nombre: str = "GASTOS BOT",
        periodo: date | None = None,
    ) -> bool:
        if not self._database_url or not self._detected_movements_user_id:
            raise RuntimeError("El chequeo de gastos requiere DATABASE_URL y un user_id explícito.")
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            return await store.existe_gasto_por_monto_comercio(
                self._detected_movements_user_id, self.limpiar_numero(str(monto)),
                comercio, periodo=periodo)
        finally:
            await store.close()

    async def existen_en_gastos_bot(self, consumos: list[dict]) -> list[bool]:
        """Chequea todo un resumen con una sola conexión Postgres."""
        if not self._database_url or not self._detected_movements_user_id:
            raise RuntimeError("El chequeo de gastos requiere DATABASE_URL y un user_id explícito.")
        from services.personal_data_db import PersonalDataStore
        store = PersonalDataStore(self._database_url)
        try:
            normalizados = [{
                "occurred_on": c.get("periodo") or c.get("occurred_on"),
                "monto": self.limpiar_numero(str(c["monto_texto"])),
                "comercio": c.get("comercio") or "",
            } for c in consumos]
            return await store.existen_gastos_por_monto_comercio(
                self._detected_movements_user_id, normalizados)
        finally:
            await store.close()

    def _sync_cancelar_movimiento_pendiente(self, fuente: str, detalle: str, monto) -> bool:
        """IGNORADO al consumo PENDIENTE que matchea fuente+detalle+monto --
        usado cuando llega la reversa de una compra (finance/bna_parser.py::
        es_reversa): compra + reversa del mismo consumo se anulan entre sí,
        ninguna de las dos queda como gasto real. Si la compra ya se cargó
        (no está más PENDIENTE) o todavía no llegó, no encuentra nada y
        devuelve False -- el llamador decide qué loguear."""
        self._sync_asegurar_hoja_movimientos()
        ws = self._get_worksheet(self.HOJA_MOVIMIENTOS_DETECTADOS)
        filas = _con_retry(lambda: ws.get_all_values())
        fuente_norm = str(fuente).strip().upper()
        detalle_norm = str(detalle).strip().upper()
        monto_limpio = self.limpiar_numero(str(monto))
        for idx in range(2, len(filas) + 1):
            fila = filas[idx - 1]
            if len(fila) <= 6 or fila[6].strip().upper() != "PENDIENTE":
                continue
            if str(fila[1]).strip().upper() != fuente_norm:
                continue
            if str(fila[4]).strip().upper() != detalle_norm:
                continue
            try:
                if self.limpiar_numero(fila[5]) != monto_limpio:
                    continue
            except (ValueError, IndexError):
                continue
            fecha = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            _con_retry(lambda: ws.update(values=[["IGNORADO", fecha]], range_name=f"G{idx}:H{idx}"))
            self.invalidar_cache_lecturas()
            return True
        return False

    async def cancelar_movimiento_pendiente(
        self, fuente: str, detalle: str, monto, tarjeta: str = "", ultimos4: str = "",
    ) -> bool:
        store, user_id = self._detected_movements_context()
        resultado = await store.cancelar_pendiente(
            user_id, fuente, detalle, self.limpiar_numero(str(monto)), tarjeta, ultimos4)
        if resultado:
            try:
                await asyncio.to_thread(self._sync_cancelar_movimiento_pendiente, fuente, detalle, monto)
            except Exception as exc:
                logger.warning("MOVIMIENTOS DETECTADOS: fallo el espejo de cancelacion a Sheets: %s", exc)
        return resultado

    async def buscar_transferencia_enviada_reciente(self, fuente: str, tipo: str, monto,
                                                      minutos_ventana: int = 10) -> bool:
        store, user_id = self._detected_movements_context()
        return await store.transferencia_reciente(
            user_id, fuente, tipo, self.limpiar_numero(str(monto)), minutos_ventana)

    async def registrar_movimiento_detectado(self, fuente: str, id_mov, tipo: str, detalle: str, monto,
                                              fecha_real: str = "", mes_sugerido: str = "",
                                              categoria_sugerida: str = "", tarjeta: str = "",
                                              ultimos4: str = "", cuotas: int = 1,
                                              avisar_telegram: bool = False, monto_total=None,
                                              cuota_actual: int = 1,
                                              reconciliation_transaction_id: str | None = None) -> None:
        # Lock por spreadsheet (ago-13, ver _movimientos_detectados_locks
        # arriba): Postgres resuelve duplicados por su propia constraint,
        # pero el lock evita que dos SheetsService concurrentes (jobs de
        # Gmail/MP secundarios) pisen la misma fila a la vez mientras
        # ambos resuelven el alta.
        lock = await _lock_movimientos_detectados(self.spreadsheet_id)
        async with lock:
            store, user_id = self._detected_movements_context()
            await store.registrar(
                user_id=user_id, fuente=fuente, external_id=str(id_mov), tipo=tipo,
                detalle=detalle, monto=self.limpiar_numero(str(monto)), fecha_real=fecha_real,
                mes_sugerido=mes_sugerido, categoria_sugerida=categoria_sugerida,
                tarjeta=tarjeta, ultimos4=ultimos4, cuotas=cuotas,
                avisar_telegram=avisar_telegram, monto_total=monto_total,
                cuota_actual=cuota_actual,
                reconciliation_transaction_id=reconciliation_transaction_id)

    async def actualizar_estado_movimiento(self, id_mov, nuevo_estado: str, ledger_pendiente: dict | None = None) -> bool:
        store, user_id = self._detected_movements_context()
        return await store.actualizar_estado(user_id, str(id_mov), nuevo_estado, ledger_pendiente)

    async def estado_movimiento(self, id_mov) -> Optional[str]:
        store, user_id = self._detected_movements_context()
        return await store.estado(user_id, str(id_mov))

    async def leer_movimientos_pendientes(self) -> list:
        store, user_id = self._detected_movements_context()
        return await store.pendientes(user_id)

    async def leer_movimiento(self, id_mov) -> Optional[dict]:
        store, user_id = self._detected_movements_context()
        return await store.leer(user_id, str(id_mov))

    async def leer_avisos_telegram_pendientes(self) -> list:
        store, user_id = self._detected_movements_context()
        return await store.avisos_telegram_pendientes(user_id)

    async def marcar_aviso_telegram(self, id_mov) -> bool:
        store, user_id = self._detected_movements_context()
        return await store.marcar_aviso_telegram(user_id, str(id_mov))

    def _detected_movements_context(self):
        if not self._detected_movements_store or not self._detected_movements_user_id:
            raise RuntimeError(
                "MOVIMIENTOS DETECTADOS requiere DATABASE_URL y un user_id explicito.")
        return self._detected_movements_store, self._detected_movements_user_id

    # ==========================================
    # LEDGER_COMPARTIDO (legado): el ledger compartido vive en Postgres
    # (services/shared_ledger_db.py). Quedan SOLO las constantes y el parser de
    # fila que usan scripts/reconciliar_ledger_compartido.py y
    # scripts/exportar_delta_rollback.py (herramientas de reconciliación /
    # rollback contra el Sheet congelado). Sin lectura/escritura de producción.
    # ==========================================
    HOJA_LEDGER = "LEDGER_COMPARTIDO"
    _CABECERA_LEDGER = ["id", "fecha", "descripcion", "categoria", "monto", "moneda",
                        "pagado_por", "participantes", "modo", "splits_json",
                        "es_pago", "origen", "creado_por", "timestamp", "estado",
                        "actualizado_en", "eliminado_en", "periodo", "serie_id",
                        "ocurrencia_n", "ocurrencias_total", "recurrencia_tipo", "origen_ref"]
    HOJA_LEDGER_RECURRENCIAS = "LEDGER_RECURRENCIAS"
    HOJA_LEDGER_CIERRES = "LEDGER_CIERRES"
    _CABECERA_LEDGER_RECURRENCIAS = [
        "id", "tipo", "descripcion_base", "mes_inicio", "cantidad", "monto",
        "monto_tipo", "moneda", "categoria", "pagado_por", "participantes",
        "modo", "splits_json", "estado", "creado_por", "actualizado_en",
        "numero_inicial", "numero_total", "origen_ref",
    ]
    _CABECERA_LEDGER_CIERRES = [
        "clave", "periodo", "persona_a", "persona_b", "moneda", "cerrado_por", "timestamp", "estado",
    ]

    @staticmethod
    def _fila_a_movimiento_ledger(fila: list) -> Optional[dict]:
        if len(fila) < 11 or not str(fila[0] or "").strip():
            return None
        try:
            splits = json.loads(fila[9]) if str(fila[9] or "").strip() else {}
        except (ValueError, TypeError):
            splits = {}
        try:
            fecha_serial = int(fila[1])
        except (TypeError, ValueError):
            fecha_serial = 0
        return {
            "id": str(fila[0]),
            "fecha_serial": fecha_serial,
            "descripcion": str(fila[2] or ""),
            "categoria": str(fila[3] or ""),
            "monto": float(fila[4] or 0),
            "moneda": str(fila[5] or "ARS").upper(),
            "pagado_por": str(fila[6] or ""),
            "participantes": [p.strip() for p in str(fila[7] or "").split(",") if p.strip()],
            "modo": str(fila[8] or "igual"),
            "splits": splits,
            "es_pago": str(fila[10]).strip().upper() == "SI",
            "origen": str(fila[11]) if len(fila) > 11 else "",
            "creado_por": str(fila[12]) if len(fila) > 12 else "",
            # Las filas históricas sin esta columna son nativas y activas.
            "estado": str(fila[14] or "activo").lower() if len(fila) > 14 else "activo",
            "actualizado_en": str(fila[15] or "") if len(fila) > 15 else "",
            "eliminado_en": str(fila[16] or "") if len(fila) > 16 else "",
            "periodo": str(fila[17] or "") if len(fila) > 17 else "",
            "serie_id": str(fila[18] or "") if len(fila) > 18 else "",
            "ocurrencia_n": int(fila[19]) if len(fila) > 19 and str(fila[19] or "").strip() else None,
            "ocurrencias_total": int(fila[20]) if len(fila) > 20 and str(fila[20] or "").strip() else None,
            "recurrencia_tipo": str(fila[21] or "") if len(fila) > 21 else "",
            "origen_ref": str(fila[22] or "") if len(fila) > 22 else "",
        }

    # Columnas AB-AF de CUOTAS (índice 0-based desde A), verificadas contra
    # la hoja real en jul-26: fila de encabezado = CUOTAS!A2:AF2.
    _ENCABEZADO_ESPERADO_CUOTAS = {
        27: "Total pend.",  # AB
        28: "N",            # AC
        29: "Monto",        # AD
        30: "Mes fin",      # AE
        31: "Inicio",       # AF
    }

    def _verificar_encabezado_cuotas(self, encabezado):
        """Confirma que las columnas AB-AF de CUOTAS todavía dicen lo que
        _sync_leer_cuotas espera, antes de confiar en esos índices fijos.
        Prefiere frenar con un error claro a devolver montos/fechas de
        cuotas equivocados en silencio si la hoja cambió de estructura."""
        for idx, esperado in self._ENCABEZADO_ESPERADO_CUOTAS.items():
            real = str(encabezado[idx]).strip() if len(encabezado) > idx else ""
            if _norm(esperado) not in _norm(real):
                raise RuntimeError(
                    f"CUOTAS cambió de estructura: la columna {idx + 1} (1-indexada "
                    f"desde A) debería decir '{esperado}' pero dice '{real}'. Revisar "
                    f"_sync_leer_cuotas en services/sheets.py antes de confiar en los montos."
                )

    def _sync_leer_cuotas(self) -> list:
        """Lee CUOTAS!A2:AF (encabezado + todas las filas de datos con cuotas
        cargadas). Estructura verificada contra la hoja real en jul-26:
        A = nombre del ítem (formato 'COMERCIO /N'), meses en E:AA (no se
        leen acá), AB = total pendiente, AC = N (cantidad total de cuotas,
        coincide con el '/N' del nombre), AD = monto por cuota, AE = mes fin
        (serial), AF = inicio (serial).
        """
        try:
            filas = self.leer_valores_cacheados(
                "CUOTAS", "A2:AF1000", value_render_option="UNFORMATTED_VALUE")
        except WorksheetNotFound:
            return []
        if not filas:
            return []

        self._verificar_encabezado_cuotas(filas[0])

        def _num(fila, idx):
            if len(fila) <= idx:
                return None
            try:
                return float(fila[idx])
            except (ValueError, TypeError):
                return None

        out = []
        for fila in filas[1:]:
            if not fila or not str(fila[0]).strip():
                continue
            n_total = _num(fila, 28)   # AC
            monto = _num(fila, 29)     # AD
            mes_fin = _num(fila, 30)   # AE
            inicio = _num(fila, 31)    # AF
            if n_total is None or monto is None or mes_fin is None:
                continue
            out.append({
                "nombre": str(fila[0]).strip(),
                "n_total": int(n_total),
                "monto": monto,
                "mes_fin": int(mes_fin),
                "inicio": int(inicio) if inicio is not None else None,
            })
        return out

    async def leer_cuotas(self) -> list:
        return await asyncio.to_thread(self._sync_leer_cuotas)

    def _sync_leer_indicador_bcra(self, etiqueta: str) -> dict:
        """Lee todo lo ya cargado para ese indicador (etiqueta = 'Dólar
        oficial' / 'Dólar blue' / 'Dólar MEP' / 'Inflación mensual') a lo
        largo de RESUMEN. Devuelve {mes_str: valor} solo con los meses que
        ya tienen dato. UNFORMATTED_VALUE explícito (ver gotcha de es_AR en
        skill dashboard-visual) — estos valores tienen decimales (ej.
        inflación "2.1"), _limpiar/limpiar_numero redondea a entero y los
        rompería."""
        ws = self._get_worksheet("RESUMEN")
        columna_a = ws.col_values(1)
        fila = None
        for idx, valor_col in enumerate(columna_a, start=1):
            if str(valor_col).strip().lower() == etiqueta.lower():
                fila = idx
                break
        if fila is None:
            return {}

        hdr = ws.get("A2:ZZ2", value_render_option="UNFORMATTED_VALUE")
        datos = ws.get(f"A{fila}:ZZ{fila}", value_render_option="UNFORMATTED_VALUE")
        hdr_row = hdr[0] if hdr else []
        datos_row = datos[0] if datos else []

        out = {}
        for j, h in enumerate(hdr_row):
            f = _parse_fecha(h)
            if not f or j >= len(datos_row):
                continue
            crudo = datos_row[j]
            if crudo in (None, ""):
                continue
            try:
                valor_num = float(crudo)
            except (ValueError, TypeError):
                continue
            mes_str = f"{_MESES[f.month - 1]}-{str(f.year)[2:]}"
            out[mes_str] = valor_num
        return out

    async def leer_indicador_bcra(self, etiqueta: str) -> dict:
        return await asyncio.to_thread(self._sync_leer_indicador_bcra, etiqueta)
