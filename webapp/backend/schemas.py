# webapp/backend/schemas.py
"""Modelos Pydantic de la API -- solo forma de los datos que entran/salen
por HTTP. Nada de lógica de negocio acá (eso vive en services/*.py, ver
skill fincheck-arquitectura)."""
from typing import Optional

from pydantic import BaseModel, Field, model_validator

from finance.utils import MESES


_MES_CANONICO_PATTERN = rf"^(?:{'|'.join(MESES)})-[0-9]{{2}}$"


class GastoNuevo(BaseModel):
    mes: str = Field(..., description='Formato "mmm-aa", ej. "ago-26"')
    medio_pago: str = Field(..., description='"Efectivo", "Transferencia", etc.')
    descripcion: str = Field(..., max_length=500)
    monto: str = Field(..., description="Texto del monto, se limpia server-side (acepta '15.000', '15000', etc.)")
    categoria: Optional[str] = Field(None, description="Si no se manda, se clasifica localmente por diccionario")
    compartido: bool = False
    compartido_con: Optional[str] = Field(None, description="fincheck.users.id de la contraparte")
    compartido_tipo: Optional[str] = Field(None, description='"%" | "$" -- requerido si compartido=true')
    compartido_valor: Optional[float] = Field(None, description="Si compartido_tipo='%' es el porcentaje (0-100); si '$' es el monto fijo")
    idempotency_key: Optional[str] = Field(
        None, max_length=128,
        description="El frontend reusa la misma clave en un reintento del mismo payload -- "
                    "sin esto, un doble-submit (doble click, reintento de red) crea dos gastos.")


class GastoCreado(BaseModel):
    fila: Optional[str] = Field(None, description="UUID estable de fincheck.transactions")
    monto: int
    categoria: str
    metodo: str = Field(..., description='"local" (matcheó diccionario) | "sin_match" (no clasificado, requiere elegir categoría)')
    palabra_candidata: Optional[str] = None
    compartido_valor_final: Optional[float] = None
    advertencia: Optional[str] = Field(
        None, description="El gasto se guardó igual -- avisa si algo posterior (undo) no se pudo registrar.")


class ModificarCampo(BaseModel):
    campo: str = Field(..., description='"monto" | "categoria" | "descripcion"')
    valor: str


class ModificarCompartido(BaseModel):
    """Corrige compartido/no-compartido (o con quién/cuánto) de un gasto YA
    cargado -- ver GastoNuevo, mismos campos y misma regla de default 50%
    (_compartido_final en webapp/backend/servicios.py)."""
    compartido: bool = False
    compartido_con: Optional[str] = Field(None, description="fincheck.users.id de la contraparte")
    compartido_tipo: Optional[str] = Field(None, description='"%" | "$" -- requerido si compartido=true')
    compartido_valor: Optional[float] = Field(None, description="Si compartido_tipo='%' es el porcentaje (0-100); si '$' es el monto fijo")


class GastoFila(BaseModel):
    # Nombre conservado por compatibilidad del JSON; ya no es una posición
    # física de Sheets sino el UUID estable que el frontend reenvía opaco.
    fila: str
    hoja: str
    mes: Optional[str] = None
    medio: Optional[str] = None
    # Timestamp real (columna C de GASTOS BOT, "dd/mm/aaaa HH:MM:SS") -- solo
    # existe para gastos manuales (guardar_gasto_bot lo escribe siempre).
    # GASTOS TC no tiene fecha por fila (columna C ahí es "Nro Op", un texto,
    # no una fecha), queda None -- Movimientos.jsx lo trata como "sin dato
    # para ordenar" en vez de inventar una fecha falsa.
    timestamp: Optional[str] = None
    descripcion: str
    monto: float
    categoria: str
    compartido_tipo: Optional[str] = None
    compartido_valor: Optional[float] = None
    compartido_con: Optional[str] = None
    # Solo poblado en GET /api/papelera -- "dd/mm/aaaa HH:MM" en hora
    # argentina (24-nov-26; antes ISO UTC crudo).
    eliminado_en: Optional[str] = None
    # Solo en GET /api/papelera: mail que el PDF del resumen reemplazó por su
    # consumo de Tarjeta (ver PersonalDataStore.listar_transacciones).
    reemplazado_por_resumen: bool = False
    # Solo poblado para filas de Mails (ago-18, Fase 2) -- "BNA"/"SANTANDER",
    # derivado de qué hoja de staging vino cada fila (ver HOJA_STAGING_POR_BANCO).
    banco: Optional[str] = None
    # Día real ISO (ver servicios.fecha_fila); None si no se conoce.
    fecha: Optional[str] = None
    en_cuotas: bool = False


class PagoPropioNuevo(BaseModel):
    """Registrar que pagué uno de mis propios gastos fijos (Visa/Master/
    MP/UVA/Expensas) -- ver services/mis_pagos.py. Sin tipos de pago ni
    familia, a diferencia del viejo PagosService (borrado ago-26)."""
    mes: str = Field(..., description='Formato "mmm-aa"')
    concepto: str = Field(
        ..., description='Identificador de un concepto de GET /api/mis-pagos: "Visa"/"Master"/'
                          '"MP"/"Amex" para tarjeta, o el `concept` (slug estable, no el label '
                          'editable) de un concepto manual devuelto ahí.')
    monto: str = Field(..., description="Texto del monto, se limpia server-side")
    fecha_pago: str = Field(..., description='Formato "YYYY-MM-DD"')
    nota: str = Field("", max_length=500)
    idempotency_key: Optional[str] = Field(
        None, max_length=128,
        description="Mismo patrón que GastoNuevo (14-sep-26, auditoría cruzada): sin esto, "
                    "un pago registrado con éxito que después falla al anotarse en /deshacer "
                    "no se puede reintentar sin duplicarse -- source_ref antes era siempre "
                    "aleatorio, ON CONFLICT nunca podía disparar.")


class MovimientoVincular(BaseModel):
    """Vincular un movimiento detectado con un gasto fijo de Mis Pagos (ej.
    una transferencia de expensas): no crea gasto, lo marca pagado en Mis
    Pagos si todavía no lo estaba y deja el movimiento VINCULADO."""
    concepto: str = Field(..., min_length=1, max_length=100, description="`concept` (slug) del gasto fijo")
    mes: str = Field(..., description='Formato "mmm-aa"')


class MovimientoAceptar(BaseModel):
    """Aceptar un movimiento detectado (MOVIMIENTOS DETECTADOS) desde la
    pestaña Registros (jul-30, Fase C) -- monto/descripción salen del
    propio movimiento ya guardado en la hoja (no del body, para no confiar
    en un monto que el cliente podría mandar distinto al que reportó MP),
    acá solo se elige mes/categoría.

    compartido_con (Bloque 2): user_id de la contraparte del ledger
    ("Martin"/"Daniela"/"Bea"/"Tomas") -- si viene, además de GASTOS BOT se
    crea la entrada en LEDGER_COMPARTIDO. compartido_tipo/compartido_valor
    (ago-10): igual que GastoNuevo -- si compartido_con viene sin ellos,
    cae al default histórico de 50%; antes este endpoint no dejaba elegir
    otro reparto (bug real: un gasto que no fue mitad y mitad quedaba mal
    cargado sin forma de corregirlo en el momento de aceptar).

    es_compra_cuotas (9-sep-26, reemplaza el regex/hardcode del PDF -- ver
    memoria plan_cuotas_decision_explicita_al_aceptar): decisión EXPLÍCITA
    del usuario, obligatoria y sin default -- lo que el parser detectó
    (mov["cuotas"]/mov["cuota_actual"]) es apenas una sugerencia que se
    muestra en Registros, nunca la autoridad. Si es False, cuota_actual/
    cuotas_total deben venir vacíos.

    cuota_actual/cuotas_total opcionales incluso con es_compra_cuotas=true
    (10-sep-26, migración 0053, pedido de Martin): el toggle en Registros.jsx
    ya no pide tipear los números -- para el canal de mail (BNA/Santander)
    el PDF real los pisa igual cuando llega (Fase 5), y para Mercado Pago
    ahora hay reconciliación propia (ver services/pdf_estado_cuenta.py::
    _reconciliar_cuotas_mp). Ambos ausentes = "confirmado que es cuota,
    números pendientes de la fuente real" (ver
    PersonalDataStore.reemplazar_plan_cuotas). Uno solo presente sigue
    siendo un estado contradictorio, rechazado igual que antes."""
    mes: str = Field(..., description='Formato "mmm-aa"')
    categoria: str
    descripcion: Optional[str] = Field(
        None, max_length=500, description="Descripción corregida; solo se aplica a transferencias")
    compartido_con: Optional[str] = None
    compartido_tipo: Optional[str] = Field(None, description='"%" | "$" -- default "%" 50 si compartido_con viene sin esto (paridad con GastoNuevo)')
    compartido_valor: Optional[float] = Field(None, description="Si compartido_tipo='%' es el porcentaje (0-100); si '$' es el monto fijo")
    recurrencia_tipo: str = Field("unico", description='"unico" | "fija" | "mensual"; solo aplica si compartido_con viene seteado')
    recurrencia_cantidad: Optional[int] = Field(None, ge=1, description="Cantidad de cuotas cuando recurrencia_tipo='fija'")
    es_compra_cuotas: bool = Field(..., description="Decisión explícita del usuario, sin default -- ver docstring de la clase")
    cuota_actual: Optional[int] = Field(None, description="Opcional; si viene, cuotas_total también tiene que venir")
    cuotas_total: Optional[int] = Field(None, description="Opcional; si viene, debe ser >= 2 y cuota_actual también tiene que venir")

    @model_validator(mode="after")
    def _validar_cuotas(self):
        if self.es_compra_cuotas:
            ambos_ausentes = self.cuota_actual is None and self.cuotas_total is None
            ambos_presentes = self.cuota_actual is not None and self.cuotas_total is not None
            if not (ambos_ausentes or ambos_presentes):
                raise ValueError(
                    "cuota_actual y cuotas_total tienen que venir juntos o ninguno de los dos.")
            if ambos_presentes and (
                self.cuotas_total < 2 or not (1 <= self.cuota_actual <= self.cuotas_total)
            ):
                raise ValueError(
                    "Las cuotas deben cumplir: cuotas_total >= 2 y 1 <= cuota_actual <= cuotas_total.")
        elif self.cuota_actual is not None or self.cuotas_total is not None:
            raise ValueError(
                "Si no es una compra en cuotas, cuota_actual y cuotas_total deben omitirse.")
        return self


class PalabraDiccionario(BaseModel):
    palabra: str
    categoria: str
    fecha_agregada: Optional[str] = None
    veces_usada: int = 0


class PalabraNueva(BaseModel):
    palabra: str
    categoria: str


class PalabraCategoria(BaseModel):
    categoria: str


class CargaManualNueva(BaseModel):
    concepto: str
    mes: str = Field(..., pattern=_MES_CANONICO_PATTERN, description='Formato "mmm-aa"')
    monto: str
    accion: Optional[str] = None  # reemplazar | sumar, si ya había un dato


class SueldoNuevo(BaseModel):
    """Contrato legado de /api/cargas/sueldo; usa el motor genérico."""
    mes: str = Field(..., pattern=_MES_CANONICO_PATTERN, description='Formato "mmm-aa"')
    monto: str
    accion: Optional[str] = None


class ConceptoCargaNuevo(BaseModel):
    concepto: str
    label: str
    bucket: str  # fijo | ingreso
    # Vencimiento self-service (14-sep-26, migración 0057) -- solo tiene
    # sentido para bucket "fijo"; due_day None = sin vencimiento asignado.
    due_day: Optional[int] = Field(default=None, ge=1, le=31)
    ajustar_habil: bool = False


class ConceptoCargaEdicion(BaseModel):
    label: Optional[str] = None
    bucket: Optional[str] = None  # fijo | ingreso
    # None explícito (a diferencia de omitirlo) le saca el vencimiento al
    # concepto -- ver Optional[int] + model_fields_set en cargas.py.
    due_day: Optional[int] = Field(default=None, ge=1, le=31)
    ajustar_habil: Optional[bool] = None


class CategoriaNueva(BaseModel):
    categoria: str


class CategoriaEdicion(BaseModel):
    categoria: str


class LedgerGastoNuevo(BaseModel):
    """Gasto del ledger compartido (jul-31, reemplazo de Splitwise) --
    validado server-side con finance/split_ledger.py::validar_gasto."""
    descripcion: str = Field(..., max_length=500)
    fecha: str
    monto: float
    moneda: str = "ARS"
    categoria: str = ""
    pagado_por: str = Field(..., description="fincheck.users.id del pagador")
    participantes: list[str] = Field(..., description="fincheck.users.id de cada participante")
    modo: str = "igual"  # igual | exacto | porcentaje
    splits: dict[str, float] = Field(default_factory=dict)
    version: Optional[str] = None
    alcance: str = "solo"  # solo | futuras


class LedgerRecurrenciaNueva(BaseModel):
    descripcion: str = Field(..., max_length=500)
    mes_inicio: str
    tipo: str  # fija | mensual
    cantidad: Optional[int] = None
    monto: float
    monto_tipo: str = "cuota"  # cuota | total
    moneda: str = "ARS"
    categoria: str = ""
    pagado_por: str = Field(..., description="fincheck.users.id del pagador")
    participantes: list[str] = Field(..., description="fincheck.users.id de cada participante")
    modo: str = "igual"
    splits: dict[str, float] = Field(default_factory=dict)
    origen_ref: Optional[str] = None
    numero_inicial: int = 1
    numero_total: Optional[int] = None


class LedgerCierreMes(BaseModel):
    periodo: str
    persona: str = Field(..., description="fincheck.users.id de la contraparte")
    moneda: str = "ARS"


class LedgerIntegrante(BaseModel):
    nombre: str
    expected_email: Optional[str] = None


class LedgerIntegranteEmail(BaseModel):
    expected_email: Optional[str] = None
    confirmar_conexion: bool = False


class TarjetaClasificar(BaseModel):
    """POST /api/tarjetas/clasificar -- resolver a quién pertenece un
    identificador de tarjeta sin tagear todavía (ver pendientes_clasificar
    en POST /api/pdf/resumen). persona_user_id: alguien ya conocido (de
    listar_relaciones) o el propio usuario (\"es mía\"). persona_nombre_
    nueva: alguien nuevo, se crea con crear_persona_bilateral. Exactamente
    uno de los dos, nunca ambos."""
    banco: str
    identificador: str
    persona_user_id: Optional[str] = None
    persona_nombre_nueva: Optional[str] = None


class TarjetaRenombrar(BaseModel):
    """PATCH /api/tarjetas/{card_id} -- nickname vacío/None vuelve a la
    etiqueta automática (issuer+network)."""
    nickname: Optional[str] = None


class LedgerLiquidacion(BaseModel):
    """'de' le transfirió 'monto' a 'a' -- entrada es_pago del ledger
    (ledger-native, NO va a la API de Splitwise)."""
    de: str = Field(..., description="fincheck.users.id de quien transfiere")
    a: str = Field(..., description="fincheck.users.id de quien recibe")
    monto: float
    moneda: str = "ARS"
    fecha: str
    confirmar_excedente: bool = False
    idempotency_key: Optional[str] = Field(default=None, max_length=128)
