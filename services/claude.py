# services/claude.py

import json
import logging
import re
import unicodedata
from typing import Dict, Any, Optional

from anthropic import AsyncAnthropic

from finance.constants import CATEGORIAS_BASE, DICCIONARIO_CATEGORIAS, PALABRAS_RELLENO
from finance.categorias import categorias_de

logger = logging.getLogger(__name__)


class ClaudeService:
    """Servicio de inteligencia artificial para el procesamiento de mensajes.

    clasificar_gasto: clasificación 100% local (diccionario fijo + aprendido), sin IA.
    extraer_campo_pdf: único fallback a IA -- un campo puntual de header de un PDF
    que el regex conocido no pudo leer (ver services/pdf_estado_cuenta.py).
    """

    def __init__(self, api_key=None, sheets_service=None):
        from config import ANTHROPIC_API_KEY
        self.api_key = api_key or ANTHROPIC_API_KEY
        self.client = AsyncAnthropic(api_key=self.api_key)
        self.sheets_service = sheets_service
        self.model = "claude-sonnet-4-6"

    @staticmethod
    def _limite_regex(caracter: str, lado: str) -> str:
        """\\b solo funciona si el caracter de ese lado de la palabra clave es
        alfanumérico: \\b requiere una transición word/no-word, y si el
        caracter límite YA es no-word (ej. 'dia%', el supermercado, termina
        en '%'), \\b nunca matchea cuando le sigue un espacio o el final del
        texto (dos lados no-word = sin transición = sin boundary).
        Bug real (jul-26): la clave 'dia%' en DICCIONARIO_CATEGORIAS no
        matcheaba NUNCA un mensaje real por este motivo. Fallback a
        '(?<!\\S)'/'(?!\\S)' (no precedido/seguido por un no-espacio) para
        cualquier clave que empiece o termine en un caracter no alfanumérico."""
        if re.match(r'\w', caracter, re.UNICODE):
            return r'\b'
        return r'(?<!\S)' if lado == "izq" else r'(?!\S)'

    @staticmethod
    def _sin_tildes(texto: str) -> str:
        return "".join(
            caracter for caracter in unicodedata.normalize("NFD", texto)
            if unicodedata.category(caracter) != "Mn"
        )

    @classmethod
    def _extraer_monto(cls, texto: str):
        return cls._MONTO_REGEX.search(texto)

    def _intentar_clasificacion_local(self, texto_usuario: str, diccionario: Dict[str, str]) -> Optional[Dict[str, Any]]:
        """Intenta machear el texto del usuario contra un diccionario de palabras clave.

        'diccionario' es la combinación de DICCIONARIO_CATEGORIAS (fijo) +
        el Diccionario Bot aprendido (dinámico, cacheado en bot_data).
        """
        texto_min = self._sin_tildes(texto_usuario.lower().strip())

        # Segunda pasada con símbolos removidos DE CADA PALABRA (jul-26, bug
        # real): extraer_palabra_clave() guarda las claves aprendidas SIN
        # símbolos (ej. "MERPAGO*BOSTONBAR" -> "merpagobostonbar"), pero acá
        # se buscaba esa clave tal cual dentro del texto CON el símbolo del
        # comercio real puesto por el banco — el asterisco partía el texto
        # en dos y la clave nunca volvía a matchear. Con esto, cualquier
        # palabra aprendida de un comercio con *, /, !, etc. en el nombre
        # (típico de Mercado Pago) se reconoce como "ya aprendida" en vez
        # de tratarse como nueva cada vez. No fusiona palabras entre sí
        # (separa por espacios primero) para no romper claves fijas que sí
        # dependen del símbolo original (ej. 'dia%').
        texto_sin_simbolos = " ".join(re.sub(r'[^\wñ]', '', p) for p in texto_min.split())
        candidatos = (texto_min,) if texto_sin_simbolos == texto_min else (texto_min, texto_sin_simbolos)

        # Claves más largas primero (jul-26, bug real): "rappi" (Comidas
        # salidas) le ganaba SIEMPRE a "rappi pro" (Servicios digitales)
        # aunque la segunda sea más específica, porque el dict se recorría
        # en orden de inserción y la primera que matcheaba cortaba la
        # búsqueda. Ordenando por longitud, la clave más específica se
        # prueba antes que la genérica que la contiene.
        items_ordenados = sorted(diccionario.items(), key=lambda kv: len(kv[0]), reverse=True)

        for candidato in candidatos:
            for palabra_clave, categoria_asignada in items_ordenados:
                clave_normalizada = self._sin_tildes(palabra_clave.lower().strip())
                if not clave_normalizada:
                    continue
                limite_izq = self._limite_regex(clave_normalizada[0], "izq")
                limite_der = self._limite_regex(clave_normalizada[-1], "der")
                if re.search(limite_izq + re.escape(clave_normalizada) + limite_der, candidato):
                    logger.info(f"[Bypass Local] Match encontrado para la clave '{palabra_clave}' -> {categoria_asignada}")

                    monto_match = self._extraer_monto(texto_usuario)
                    monto = monto_match.group(0).strip() if monto_match else None

                    descripcion_limpia = texto_usuario
                    if monto_match:
                        descripcion_limpia = texto_usuario.replace(monto_match.group(0), "").strip()
                        descripcion_limpia = re.sub(r'\s+', ' ', descripcion_limpia).replace("$", "").strip()

                    if not descripcion_limpia:
                        descripcion_limpia = palabra_clave.capitalize()

                    return {
                        "categoria": categoria_asignada,
                        "descripcion": descripcion_limpia.capitalize(),
                        "monto": monto,
                        "metodo": "local",
                        "palabra_clave": palabra_clave,
                    }
        return None

    def _limpiar_json_respuesta(self, texto_crudo: str) -> str:
        """Remueve bloques markdown (```json ... ```) si el modelo los incluye."""
        texto_limpio = texto_crudo.strip()
        if texto_limpio.startswith("```"):
            texto_limpio = re.sub(r'^```(?:json)?\n|```$', '', texto_limpio, flags=re.MULTILINE).strip()
        return texto_limpio

    # ==========================================
    # CLASIFICACIÓN DE GASTOS VARIABLES
    # ==========================================
    _MONTO_REGEX = re.compile(
        r'\$?(?:\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d+)?)\s*(?:mil|k)?\b',
        re.IGNORECASE)

    @staticmethod
    def extraer_palabra_clave(texto_usuario: str) -> Dict[str, Any]:
        """Extrae la palabra distintiva de un texto de gasto sin usar IA.

        Saca el monto (número suelto, '10mil', '25k', etc.) y las palabras
        de relleno ('gasté', 'en', 'de', ...). Lo que sobra es la candidata
        a palabra clave para el diccionario.
        """
        texto_min = texto_usuario.lower().strip()

        monto_match = ClaudeService._extraer_monto(texto_min)
        monto = monto_match.group(0).strip() if monto_match else None

        texto_sin_monto = ClaudeService._MONTO_REGEX.sub(" ", texto_min)
        palabras = [re.sub(r'[^\wáéíóúñ]', '', p) for p in texto_sin_monto.split()]
        palabras = [p for p in palabras if p and p not in PALABRAS_RELLENO]

        descripcion = " ".join(palabras).strip().capitalize() or texto_usuario.strip().capitalize()

        return {
            "descripcion": descripcion,
            "monto": monto,
            "palabra_candidata": palabras[0] if palabras else None,
            "ambiguo": len(palabras) > 1,
        }

    async def clasificar_gasto(self, texto_usuario: str, diccionario_bot: Optional[Dict[str, str]] = None,
                               sheets_service=None) -> Dict[str, Any]:
        """Clasifica un gasto variable. Ya NO usa IA acá.

        Si el diccionario (fijo + aprendido) matchea -> categoría directa, metodo='local'.
        Si no matchea -> metodo='sin_match', con la palabra candidata extraída
        localmente para que el handler arme la botonera y, si el usuario elige
        una categoría, la aprenda.
        """
        diccionario_combinado = {**DICCIONARIO_CATEGORIAS, **(diccionario_bot or {})}
        resultado_local = self._intentar_clasificacion_local(texto_usuario, diccionario_combinado)
        if resultado_local:
            sheets = sheets_service or self.sheets_service
            categorias_validas = await categorias_de(sheets) if sheets else CATEGORIAS_BASE
            if resultado_local["categoria"] not in categorias_validas:
                logger.warning(
                    "Categoría inválida en diccionario para clave %r: %r; se usa Desconocido",
                    resultado_local.get("palabra_clave"), resultado_local["categoria"],
                )
                # La original se conserva: la webapp ofrece reactivarla si está archivada.
                resultado_local["categoria_invalida"] = resultado_local["categoria"]
                resultado_local["categoria"] = "Desconocido"
            return resultado_local

        extraccion = self.extraer_palabra_clave(texto_usuario)
        return {
            "categoria": None,
            "descripcion": extraccion["descripcion"],
            "monto": extraccion["monto"],
            "metodo": "sin_match",
            "palabra_candidata": extraccion["palabra_candidata"],
            "ambiguo": extraccion["ambiguo"],
        }

    async def extraer_campo_pdf(self, texto: str, campo: str, grupos: list, instrucciones: str) -> Optional[Dict[str, Any]]:
        """Etapa 2 del checklist de completitud de PDFs (25-ago-26, ver
        services/pdf_estado_cuenta.py) -- fallback SOLO para un campo puntual
        del header (nunca para listas de consumos/adicionales, ver docstring
        de CAMPOS_APRENDIBLES_MASTER) que los regex conocidos no pudieron
        leer. Devuelve {"valor": {grupo: texto_crudo, ...}, "regex": "<patrón
        Python con esos mismos grupos nombrados>"} o None si Claude tampoco
        lo encuentra -- nunca se inventa un valor. El caller SIEMPRE valida
        el regex propuesto (corriéndolo contra el mismo texto y comparando
        contra "valor") antes de confiar en él o guardarlo."""
        lista_grupos = ", ".join(grupos)
        system_prompt = f"""Sos un extractor de datos de resúmenes de tarjeta de crédito bancarios argentinos.

        El texto que te paso fue extraído de un PDF con pypdf, que a veces linealiza el layout en un orden distinto al que se ve en el PDF renderizado (por ejemplo, todos los valores de una tabla antes que sus etiquetas, o un valor pegado sin espacio al texto de al lado). No asumas que el campo está pegado a su etiqueta.

        Campo a extraer: "{campo}".
        {instrucciones}

        Respondé EXCLUSIVAMENTE un JSON válido, sin markdown, con esta forma exacta:
        {{"valor": {{{", ".join(f'"{g}": "<texto tal cual aparece en el PDF>"' for g in grupos)}}}, "regex": "<una expresión regular Python (re.search, con re.IGNORECASE) que matchee ESTE campo en el texto dado, usando EXACTAMENTE los grupos nombrados {lista_grupos}, ej (?P<{grupos[0]}>...)>"}}

        Si no podés encontrar el campo con certeza, respondé {{"valor": null, "regex": null}}. Nunca inventes un valor."""
        try:
            response = await self.client.messages.create(
                model=self.model,
                max_tokens=800,
                system=system_prompt,
                messages=[{"role": "user", "content": texto}],
            )
            contenido = self._limpiar_json_respuesta(response.content[0].text)
            data = json.loads(contenido)
        except Exception as e:
            logger.error(f"extraer_campo_pdf: error extrayendo '{campo}': {e}")
            return None
        if not data.get("valor") or not data.get("regex"):
            return None
        return data
