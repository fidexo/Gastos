"""
tests/test_servicios_webapp_logging.py — httpx/httpcore no deben loguear en
INFO en el proceso real que manda Telegram en producción.

Auditoría de cobertura (21-oct-26): tests/test_main_logging.py protegía este
mismo invariante pero atado a main.py, que ya es código muerto en
producción tras la reducción del bot a único avisador de consumos (20-oct).
Quien hoy construye el `Bot` y llama a la API de Telegram es
webapp/backend/servicios.py::telegram_bot() (invocado desde
webapp/backend/cron.py) -- el guard tiene que vivir ahí, no depender de que
nadie suba el logger raíz a INFO en la webapp.

No lee ni imprime TELEGRAM_TOKEN en ningún momento, solo verifica el nivel
configurado para esos dos loggers.
"""
import logging

import webapp.backend.servicios  # noqa: F401 — el import aplica el guard


def test_httpx_y_httpcore_quedan_en_warning():
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


def test_httpx_no_emite_en_info():
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert not logging.getLogger("httpcore").isEnabledFor(logging.INFO)
