import asyncio

from webapp.backend import cargas

FIJOS = [
    {"concept": "expensas", "label": "Expensas", "bucket": "fijo"},
    {"concept": "depto", "label": "Depto", "bucket": "fijo"},
    {"concept": "sueldo", "label": "Sueldo", "bucket": "ingreso"},
]


def _correr(movs, montos, monkeypatch):
    async def activos(_user_id):
        return FIJOS

    async def estados(_user_id, conceptos, mes):
        return {c: {"monto": montos.get(c, 0)} for c in conceptos}

    monkeypatch.setattr(cargas, "_conceptos_carga_manual_activos", activos)
    monkeypatch.setattr(cargas, "_estados_cargas_manuales_postgres", estados)
    asyncio.run(cargas.sugerir_vinculo_fijo("u", movs))
    return movs


def _mov(monto, tipo="enviada"):
    return {"id": "m1", "tipo": tipo, "monto": monto, "mes_sugerido": "oct-26"}


def test_monto_exacto_sugiere_vinculo_exacto(monkeypatch):
    (mov,) = _correr([_mov("322406")], {"expensas": 322406, "depto": 1185743}, monkeypatch)
    assert mov["vinculo_fijo"] == {
        "concepto": "expensas", "label": "Expensas", "mes": "oct-26",
        "monto_cargado": 322406, "exacto": True,
    }


def test_monto_cercano_pregunta_que_valor_dejar(monkeypatch):
    (mov,) = _correr([_mov("330000")], {"expensas": 322406}, monkeypatch)
    assert mov["vinculo_fijo"]["exacto"] is False
    assert mov["vinculo_fijo"]["monto_cargado"] == 322406


def test_monto_lejano_no_sugiere(monkeypatch):
    (mov,) = _correr([_mov("50000")], {"expensas": 322406}, monkeypatch)
    assert "vinculo_fijo" not in mov


def test_concepto_sin_cargar_o_placeholder_no_sugiere(monkeypatch):
    (mov,) = _correr([_mov("1")], {"expensas": 1}, monkeypatch)
    assert "vinculo_fijo" not in mov


def test_empate_entre_dos_conceptos_no_sugiere(monkeypatch):
    (mov,) = _correr([_mov("100000")], {"expensas": 100000, "depto": 100000}, monkeypatch)
    assert "vinculo_fijo" not in mov


def test_transferencia_recibida_se_ignora(monkeypatch):
    (mov,) = _correr([_mov("322406", tipo="recibida")], {"expensas": 322406}, monkeypatch)
    assert "vinculo_fijo" not in mov


def test_mes_de_fecha_real_dd_mm_aaaa():
    """fecha_real llega como dd/mm/aaaa (ver DetectedMovementsStore.
    _shape_pendiente -> _fecha_sheets), no serial ni mmm-aa."""
    assert cargas._mes_del_movimiento({"fecha_real": "15/03/2026"}) == "mar-26"


def test_sin_mes_sugerido_usa_el_mes_de_fecha_real_no_hoy(monkeypatch):
    """Bug real (26-oct-26): toda transferencia detectada por MP llega SIN
    mes_sugerido (mp_watcher_webapp.py nunca lo setea) -- antes esto caía
    a mes_actual() (HOY), no al mes real de la transferencia. Un mov de
    marzo revisado en octubre comparaba contra Mis Pagos de OCTUBRE,
    fallando en silencio la sugerencia."""
    mes_consultado = []

    async def activos(_user_id):
        return FIJOS

    async def estados(_user_id, conceptos, mes):
        mes_consultado.append(mes)
        return {c: {"monto": {"expensas": 322406}.get(c, 0)} for c in conceptos}

    monkeypatch.setattr(cargas, "_conceptos_carga_manual_activos", activos)
    monkeypatch.setattr(cargas, "_estados_cargas_manuales_postgres", estados)
    mov = {"id": "m1", "tipo": "enviada", "monto": "322406",
           "mes_sugerido": "", "fecha_real": "15/03/2026"}
    asyncio.run(cargas.sugerir_vinculo_fijo("u", [mov]))

    assert mes_consultado == ["mar-26"]
    assert mov["vinculo_fijo"]["mes"] == "mar-26"


def test_falla_de_base_no_rompe_la_lista(monkeypatch):
    async def roto(_user_id):
        raise RuntimeError("db caída")

    monkeypatch.setattr(cargas, "_conceptos_carga_manual_activos", roto)
    movs = [_mov("322406")]
    asyncio.run(cargas.sugerir_vinculo_fijo("u", movs))
    assert "vinculo_fijo" not in movs[0]
