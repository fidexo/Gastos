# finance/constants.py

# ==========================================
# 1. FLUIDO: CARGAS MANUALES (Fijos Mensuales)
# Mapeo de concepto exacto -> Número de fila en la hoja
# ==========================================
FILAS_CARGAS_MANUALES = {
    "depto": 18,
    "expensas": 19,
    "garage": 20,
    "sueldo": 22,
    # "reintegro dani" (fila 23) y "reintegro bea" (fila 24) NO van acá a
    # propósito: los reintegros viven 100% en el ledger de Postgres y no
    # deben cargarse ni pisarse manualmente en el espejo de Sheets.
    "otros ingresos": 27
}

# ==========================================
# 2. FLUIDO: GASTOS TC (Consumos Variables)
# Catálogo base universal de 18 categorías
# ==========================================
CATEGORIAS_BASE = [
    "Hogar",
    "Supermercado",
    "Farmacia",
    "Carnicería",
    "Servicios casa",
    "Internet",
    "Celular",
    "Servicios digitales",
    "Transportes",
    "Seguros",
    "Comidas salidas",
    "Ropa",
    "Espectáculos",
    "Regalos",
    "Viajes",
    "Trámites",
    "Desconocido",
    "Ajustes"
]

# ==========================================
# 3. OPTIMIZACIÓN LOCAL (Bypass de IA)
# Mapeo de palabras clave habituales en Argentina 
# directamente a las strings exactas del catálogo vigente
# ==========================================
DICCIONARIO_CATEGORIAS = {
    # --- Supermercado ---
    "coto": "Supermercado",
    "carrefour": "Supermercado",
    "jumbo": "Supermercado",
    "disco": "Supermercado",
    "dia%": "Supermercado",
    "supermercado dia": "Supermercado",
    "vea": "Supermercado",
    "chino": "Supermercado",
    "vital": "Supermercado",
    "makro": "Supermercado",
    "super": "Supermercado",
    "supermercado": "Supermercado",
    "changomas": "Supermercado",
    "la anonima": "Supermercado",
    "market": "Supermercado",
    "autoservicio": "Supermercado",
    "almacen": "Supermercado",
    "verduleria": "Supermercado",
    "verdu": "Supermercado",
    "fruteria": "Supermercado",
    "dietetica": "Supermercado",
    "kiosco": "Supermercado",
    "kiosko": "Supermercado",
    
    # --- Farmacia ---
    "farmacity": "Farmacia",
    "vantage": "Farmacia",
    "dr. ahorro": "Farmacia",
    "farmacia": "Farmacia",
    "simplicity": "Farmacia",
    
    # --- Carnicería ---
    "carniceria": "Carnicería",
    "granja": "Carnicería",
    "fiambreria": "Carnicería",
    "res": "Carnicería",
    "pollo": "Carnicería",
    "pescaderia": "Carnicería",
    
    # --- Comidas casa (Delivery / Al toque) ---
    "pedidosya": "Comidas casa",
    "rappi": "Comidas casa",
    "rotiseria": "Comidas casa",
    "heladeria": "Comidas casa",
    "grido": "Comidas casa",
    "daniel": "Comidas casa",
    "pizzeria": "Comidas casa",
    "delivery": "Comidas casa",
    "empanadas": "Comidas casa",
    "pizza": "Comidas casa",
    "sushi": "Comidas casa",
    "helado": "Comidas casa",

    # --- Hogar ---
    "ferreteria": "Hogar",
    "easy": "Hogar",
    "sodimac": "Hogar",
    "mercadolibre": "Hogar",
    "meli": "Hogar",
    "bazar": "Hogar",
    "muebles": "Hogar",
    "pinturería": "Hogar",
    "pintureria": "Hogar",

    # --- Ropa ---
    "zapatillas": "Ropa",
    "zara": "Ropa",
    "adidas": "Ropa",
    "nike": "Ropa",
    "indumentaria": "Ropa",
    "peluqueria": "Ropa",
    
    # --- Servicios casa ---
    "edenor": "Servicios casa",
    "edesur": "Servicios casa",
    "metrogas": "Servicios casa",
    "aysa": "Servicios casa",
    "abl": "Servicios casa",
    "rentas": "Servicios casa",
    "agip": "Servicios casa",

    # --- Farmacia ---
    "farmacia del": "Farmacia",
    "medicamentos": "Farmacia",
    "remedios": "Farmacia",
    "obra social": "Farmacia",

    # --- Espectáculos ---
    "recital": "Espectáculos",
    "entrada": "Espectáculos",
    "entradas": "Espectáculos",
    "cancha": "Espectáculos",
    
    # --- Internet ---
    "fibertel": "Internet",
    "cablevision": "Internet",
    "telecentro": "Internet",
    "iplan": "Internet",
    "personal flujo": "Internet",
    
    # --- Celular ---
    "movistar": "Celular",
    "personal celular": "Celular",
    "claro": "Celular",
    "tuenti": "Celular",

    # --- Regalos ---
    "regalo": "Regalos",
    "cumpleaños": "Regalos",
    "cumple": "Regalos",
    
    # --- Servicios digitales ---
    "netflix": "Servicios digitales",
    "spotify": "Servicios digitales",
    "youtube": "Servicios digitales",
    "icloud": "Servicios digitales",
    "google drive": "Servicios digitales",
    "disney": "Servicios digitales",
    "max": "Servicios digitales",
    "hbo": "Servicios digitales",
    "prime video": "Servicios digitales",
    "steam": "Servicios digitales",
    "openai": "Servicios digitales",
    "chatgpt": "Servicios digitales",
    "claude": "Servicios digitales",
    "anthropic": "Servicios digitales",
    "apple": "Servicios digitales",
    "google": "Servicios digitales",
    "dominio": "Servicios digitales",
    "hosting": "Servicios digitales",
    
    # --- Gimnasio / Club ---
    "sportclub": "Gimnasio",
    "megatlon": "Gimnasio",
    "gym": "Gimnasio",
    "gimnasio": "Gimnasio",
    "club": "Club",
    
    # --- Moto (Nafta, mantenimiento) ---
    "ypf": "Moto",
    "shell": "Moto",
    "axion": "Moto",
    "puma energia": "Moto",
    "nafta": "Moto",
    "estacion de servicio": "Moto",
    "taller": "Moto",
    "repuestos": "Moto",
    "combustible": "Moto",
    "gnc": "Moto",
    "cubiertas": "Moto",
    "service": "Moto",
    "seguro moto": "Moto",
    "vtv": "Moto",
    
    # --- Transportes ---
    "sube": "Transportes",
    "subte": "Transportes",
    "uber": "Transportes",
    "cabify": "Transportes",
    "didi": "Transportes",
    "tren": "Transportes",
    "colectivo": "Transportes",
    "peaje": "Transportes",
    "telepase": "Transportes",
    "taxi": "Transportes",
    "remis": "Transportes",
    "estacionamiento": "Transportes",
    "cochera": "Transportes",
    
    # --- Seguros ---
    "la caja": "Seguros",
    "federacion patronal": "Seguros",
    "sancor": "Seguros",
    "atm": "Seguros",
    "seguro": "Seguros",
    
    # --- Comidas salidas (Bares, Cafés, Restos) ---
    "mcdonalds": "Comidas salidas",
    "mcdonald's": "Comidas salidas",
    "burger king": "Comidas salidas",
    "mostaza": "Comidas salidas",
    "starbucks": "Comidas salidas",
    "cafe": "Comidas salidas",
    "cafeteria": "Comidas salidas",
    "bar": "Comidas salidas",
    "restaurante": "Comidas salidas",
    "cerveceria": "Comidas salidas",
    "parrilla": "Comidas salidas",
    
    # --- Espectáculos ---
    "cine": "Espectáculos",
    "hoyts": "Espectáculos",
    "showcase": "Espectáculos",
    "cinemark": "Espectáculos",
    "teatro": "Espectáculos",
    "entradauno": "Espectáculos",
    "ticketek": "Espectáculos",
    "movistar arena": "Espectáculos",
    "allaccess": "Espectáculos",
    
    # --- Trámites ---
    "correo argentino": "Trámites",
    "andreani": "Trámites",
    "oca": "Trámites",
    "registro": "Trámites",
    "escribano": "Trámites",
    "comisaria": "Trámites",
    
    # --- Financiaciones TC ---
    "cuotas": "Financiaciones TC",
    "plan v": "Financiaciones TC",
    "intereses": "Financiaciones TC",
}

# ==========================================
# 4. PALABRAS DE RELLENO
# Se descartan al extraer la palabra clave de un gasto nuevo
# (ver ClaudeService.extraer_palabra_clave)
# ==========================================
PALABRAS_RELLENO = {
    "gaste", "gasté", "compre", "compré", "cargue", "cargué",
    "de", "del", "en", "el", "la", "los", "las", "un", "una", "unos", "unas",
    "por", "con", "para", "al", "a", "mi", "me",
}

# ==========================================
# 5. RESUMEN: mapeo de indicadores -> fila en la hoja RESUMEN
# (portado de v1; usado por mostrar_resumen en handlers/messages.py)
# ==========================================
RESUMEN_ETIQUETAS = {
    "subtotal_tarjeta_mia": "Subtotal tarjeta mía",
    "total_mio": "TOTAL MÍO",
    "ingresos": "INGRESOS",
    "saldo": "SALDO",
    "total_familia": "Total familia",
    "saldo_estructural": "Saldo estructural (saldo + cuotas pend.)",
    # jul-30, Fase E (rediseño de conexiones de Dani): solo existe en su
    # Sheet (RESUMEN fila 23) -- en el de Martin (sin esta fila) queda en 0
    # con un warning en el log, mismo comportamiento ya aceptado para
    # etiquetas que no aplican a todos los usuarios (ver "total_familia").
    "saldo_total_splitwise": "Saldo total (incl. Splitwise)",
}
# Se busca cada fila por el TEXTO exacto de columna A (ver
# finance/utils.py::resolver_filas_por_etiqueta), no por número fijo —
# antes (RESUMEN_FILAS, con números hardcodeados) se rompió en julio 2026
# cuando se agregaron filas de "Reintegro Papá/Tomas" arriba de INGRESOS
# y SALDO, y el código siguió leyendo las filas viejas sin darse cuenta.

# ==========================================
# 6. PROYECCIÓN: filas ancla (el resto se ubica por texto)
# ==========================================
# "total_egresos" y "saldo" migraron a búsqueda por etiqueta (jul-26, mismo
# principio que RESUMEN_ETIQUETAS): con número fijo se rompía en cualquier
# Sheet con otra cantidad de filas (ej. el de Dani, 2do usuario de la webapp).
# 4. Familia en lump-sum (GASTOS TC, Fase 2 del import de PDF): ago-26,
# el mapeo de "cómo imprime el PDF a cada adicional -> persona real" ya
# NO vive acá hardcodeado -- sale de fincheck.card_signatures (dato que
# tagea el propio usuario en la webapp la primera vez que aparece un
# identificador nuevo, ver services/pdf_estado_cuenta.py y
# services/shared_ledger_db.py::SharedLedgerStore).
