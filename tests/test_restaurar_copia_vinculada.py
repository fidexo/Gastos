"""Una copia de mail vinculada al consumo del resumen (migración 0072) no se
restaura: volvería a contar el mismo gasto dos veces (Codex, 11-dic-26)."""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException


def test_restaurar_una_copia_vinculada_da_409_sin_tocar_nada():
    from webapp.backend import gastos
    store = MagicMock()
    store.obtener_transaccion = AsyncMock(return_value={
        "id": "mail-1", "replaced_by_transaction_id": "pdf-1", "shared_with_user_id": None})
    store.marcar_papelera_por_id = AsyncMock(return_value=True)
    store.close = AsyncMock()
    with patch("services.personal_data_db.PersonalDataStore", return_value=store), \
            patch.object(gastos, "_user_id_postgres", return_value="u-1"):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(gastos._papelera_transaccion_pg("martin@test", "mail-1", restaurar=True))
    assert exc.value.status_code == 409
    store.marcar_papelera_por_id.assert_not_awaited()
