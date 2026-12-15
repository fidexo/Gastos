from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from contextlib import asynccontextmanager
import asyncio

from services.detected_movements_db import (
    DetectedMovementsStore, _es_duplicado_cross_fuente, _numero_sheets,
)


MIGRATION = Path(__file__).parents[1] / "db" / "migrations" / "0032_detected_movements.sql"


def test_migracion_movimientos_tiene_rls_auditoria_e_idempotencia():
    sql = MIGRATION.read_text(encoding="utf-8")
    assert "UNIQUE (user_id, external_id)" in sql
    assert "FORCE ROW LEVEL SECURITY" in sql
    assert "WITH CHECK (user_id = fincheck.current_user_id())" in sql
    assert "EXECUTE FUNCTION fincheck.audit_row_change()" in sql
    assert "installment_number >= 1 AND installment_number <= installments" in sql


def test_store_reutiliza_pool_postgres_compartido():
    import services.detected_movements_db as modulo
    assert modulo.AsyncConnectionPool.__module__ == "services.postgres_pool"


def _fila(**overrides):
    base = {
        "external_id": "mail-1", "source": "BNA", "movement_type": "gasto",
        "detail": "KIOSCO", "amount": Decimal("5000.00"), "status": "PENDIENTE",
        "detected_at": datetime(2026, 8, 28, 12, tzinfo=timezone.utc),
        "resolved_at": None, "occurred_on": date(2026, 8, 27),
        "suggested_period": "sep-26", "suggested_category": "Comida",
        "card": "VISA", "last4": "1234", "installments": 1,
        "installment_number": 1,
        "total_amount": None, "ledger_pending": None,
        "reconciliation_transaction_id": None,
    }
    return {**base, **overrides}


def test_numero_sheets_no_recorta_ceros_enteros():
    assert _numero_sheets(Decimal("5000.00")) == "5000"
    assert _numero_sheets(Decimal("12.50")) == "12.5"


def test_shape_pendiente_conserva_el_contrato_de_sheets():
    assert DetectedMovementsStore._shape_pendiente(_fila()) == {
        "fuente": "BNA", "id": "mail-1", "tipo": "gasto", "detalle": "KIOSCO",
        "monto": "5000", "fecha_real": "27/08/2026", "mes_sugerido": "sep-26",
        "categoria_sugerida": "Comida", "cuotas": 1, "monto_total": "",
    }


def test_shape_detalle_mantiene_cuotas_como_texto():
    ledger = {"source_ref": "movimiento:mail-1"}
    detalle = DetectedMovementsStore._shape_detalle(_fila(installments=3, ledger_pending=ledger))
    assert detalle["estado"] == "PENDIENTE"
    assert detalle["tarjeta"] == "VISA"
    assert detalle["ultimos4"] == "1234"
    assert detalle["cuotas"] == "3"
    assert detalle["ledger_pendiente"] == ledger


def test_shape_detalle_expone_transaccion_a_reconciliar():
    transaction_id = "00000000-0000-0000-0000-000000000123"
    detalle = DetectedMovementsStore._shape_detalle(
        _fila(reconciliation_transaction_id=transaction_id))
    assert detalle["reconciliation_transaction_id"] == transaction_id


def test_migracion_0065_agrega_fk_de_reconciliacion():
    # Aplicada en produccion el 15-oct-26 (autorizada por Martin) -- pasó de
    # db/pendientes a db/migrations, ver memoria del proyecto.
    migracion = (
        Path(__file__).parents[1] / "db" / "migrations"
        / "0065_detected_movements_pdf_reconciliation.sql"
    ).read_text(encoding="utf-8")
    assert "SET LOCAL lock_timeout = '5s'" in migracion
    assert "reconciliation_transaction_id uuid NULL" in migracion
    assert "REFERENCES fincheck.transactions(id)" in migracion
    assert "0065_detected_movements_pdf_reconciliation" in migracion


def test_registrar_persiste_fk_de_reconciliacion():
    transaction_id = "00000000-0000-0000-0000-000000000123"

    class Cursor:
        rowcount = 1
        llamadas = []

        async def execute(self, sql, params):
            self.llamadas.append((sql, params))

        async def fetchall(self):
            return []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Conn:
        def __init__(self):
            self.cur = Cursor()

        def cursor(self):
            return self.cur

        @asynccontextmanager
        async def transaction(self):
            yield

    class Pool:
        closed = False

        def __init__(self):
            self.conn = Conn()

        @asynccontextmanager
        async def connection(self):
            yield self.conn

    store = DetectedMovementsStore("postgresql://no-se-usa")
    store._pool = Pool()

    assert asyncio.run(store.registrar(
        user_id="user-id", fuente="BNA_VISA", external_id="pdf-1",
        tipo="gasto", detalle="FARMACIA", monto=2000,
        reconciliation_transaction_id=transaction_id,
    )) is True
    sql, params = store._pool.conn.cur.llamadas[-1]
    assert "reconciliation_transaction_id" in sql
    assert params[-1] == transaction_id


def test_dedup_cross_fuente_misma_tarjeta_es_duplicado():
    candidatos = [{"detail": "MERPAGO*OPEN25", "last4": "4242"}]
    assert _es_duplicado_cross_fuente(candidatos, "MERPAGO*OPEN25 [Desconocido]", "4242")


def test_dedup_cross_fuente_tarjetas_distintas_conocidas_no_es_duplicado():
    # Mismo monto+fecha por casualidad, pero last4 distinto conocido en
    # ambos lados -- no puede ser el mismo movimiento aunque el texto
    # coincida (ej. un comercio que factura desde dos tarjetas distintas
    # el mismo día por error de tipeo del banco).
    candidatos = [{"detail": "MERPAGO*OPEN25", "last4": "9999"}]
    assert not _es_duplicado_cross_fuente(candidatos, "MERPAGO*OPEN25", "4242")


def test_dedup_cross_fuente_tarjeta_conocida_de_un_solo_lado_no_asume_igual():
    # Aunque monto, fecha y detalle coincidan, un last4 conocido de un solo
    # lado impide deduplicar por texto. Se cubren ambas direcciones posibles:
    # BNA ya registrado y MP entrante, o MP ya registrado y BNA entrante.
    assert not _es_duplicado_cross_fuente(
        [{"detail": "MERPAGO*OPEN25", "last4": "4242"}],
        "MERPAGO*OPEN25", "",
    )
    assert not _es_duplicado_cross_fuente(
        [{"detail": "MERPAGO*OPEN25", "last4": None}],
        "MERPAGO*OPEN25", "4242",
    )


def test_dedup_cross_fuente_detalle_solapado_sin_tarjeta_es_duplicado():
    candidatos = [{"detail": "PAGOTIC * CASLA /6", "last4": None}]
    assert _es_duplicado_cross_fuente(candidatos, "PagoTIC * casla", "")


def test_dedup_cross_fuente_sin_señal_en_comun_no_es_duplicado():
    # El caso real que motivó H3: dos compras legítimas distintas, mismo
    # monto y fecha, sin tarjeta ni comercio en común -- antes se perdía la
    # segunda en silencio, ahora se registran las dos.
    candidatos = [{"detail": "KIOSCO ESQUINA", "last4": None}]
    assert not _es_duplicado_cross_fuente(candidatos, "FARMACIA CENTRO", "")


def test_dedup_cross_fuente_sin_candidatos_no_es_duplicado():
    assert not _es_duplicado_cross_fuente([], "cualquier cosa", "1234")


def test_existe_monto_fecha_no_cuenta_los_ignorados():
    """10-dic-26: Tienda La Rosa, Gráfica y MELI+ de MP los detectó el watcher,
    Martin los ignoró y el resumen de MP los salteaba como "ya cargados"."""
    from datetime import date

    class Cursor:
        def __init__(self):
            self.llamadas = []

        async def execute(self, sql, params):
            self.llamadas.append((sql, params))

        async def fetchall(self):
            return [{"occurred_on": date(2026, 11, 13), "detail": "Vinilo"}]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class Conn:
        def __init__(self):
            self.cur = Cursor()

        def cursor(self):
            return self.cur

        @asynccontextmanager
        async def transaction(self):
            yield

    class Pool:
        closed = False

        def __init__(self):
            self.conn = Conn()

        @asynccontextmanager
        async def connection(self):
            yield self.conn

    store = DetectedMovementsStore("postgresql://no-se-usa")
    store._pool = Pool()

    assert asyncio.run(store.existe_monto_fecha("user-id", 77613, "13/11/2026")) is True
    sql, _ = store._pool.conn.cur.llamadas[-1]
    assert "status <> 'IGNORADO'" in sql
