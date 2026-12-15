# services/vistos_store.py
"""Persistencia de IDs "ya vistos/notificados" — mismo patrón copiado igual
en los watchers headless (mp_watcher_webapp.py / gmail_watcher_webapp.py;
antes también el MPWatcher local). Funciones puras de I/O, sin estado propio: cada watcher
sigue siendo dueño de su propia lista self.vistos y su self._primera_corrida
— esto solo evita tener dos copias idénticas de la lectura/escritura del
archivo.
"""
import json
import logging
import os

logger = logging.getLogger(__name__)


def cargar_vistos(path: str, primera_corrida: bool) -> list:
    """primera_corrida: si el archivo no existía cuando arrancó el watcher,
    no hay nada que cargar todavía (se establece el baseline aparte)."""
    if primera_corrida:
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"No se pudo leer {path}, arranco de cero: {e}")
        return []


def guardar_vistos(path: str, vistos: list, max_vistos: int = 500) -> None:
    """Persiste solo los últimos max_vistos para que el archivo no crezca
    infinito."""
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(vistos[-max_vistos:], f)
    except Exception as e:
        logger.error(f"No se pudo escribir {path}: {e}")


def es_primera_corrida(path: str) -> bool:
    return not os.path.exists(path)
