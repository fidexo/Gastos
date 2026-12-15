"""
tests/test_bna_parser.py — parsers de mails BNA (finance/bna_parser.py).

Son funciones puras (regex sobre texto), sin red ni Sheets: candidatas
ideales para test automático. Nunca tuvieron cobertura pese a ser las que
extraen montos reales de plata desde mails de banco. Los formatos usados acá
son los documentados en Skills/bna-gmail-watcher/SKILL.md como "verificados
contra mails reales", incluyendo dos regresiones ya ocurridas en producción:
- Mastercard con saltos de línea aplanados (mail reenviado) se comía todos
  los campos siguientes al comercio (arreglado, este test lo fija).
- Variante "débito automático" de Visa (no dice "consumo").

Correr: pytest tests/ -v
"""
from finance.bna_parser import (
    html_a_texto, parse_visa, parse_master, parse_transferencia,
    parse_transferencia_enviada, parse_debin, es_reversa,
    clasificar_mail, parsear,
    REMITENTE_VISA, REMITENTE_MASTER, REMITENTE_TRANSFERENCIA, REMITENTE_TRANSFERENCIA_NUEVA,
    ASUNTO_VISA, ASUNTO_MASTER, ASUNTO_TRANSFERENCIA,
    ASUNTO_TRANSFERENCIA_ENVIADA, ASUNTO_TRANSFERENCIA_ENVIADA_NUEVA, ASUNTO_DEBIN, CUIT_COCOS_CAPITAL,
)


# ─────────────────────────────────────────────────────────────
# html_a_texto
# ─────────────────────────────────────────────────────────────

class TestHtmlATexto:
    def test_vacio(self):
        assert html_a_texto("") == ""
        assert html_a_texto(None) == ""

    def test_saca_tags_y_desescapa_entidades(self):
        html = "<p>Importe:&nbsp;$&nbsp;1.000</p><br><div>Comercio: Coto &amp; Cia</div>"
        out = html_a_texto(html)
        assert "<" not in out and ">" not in out
        assert "Comercio: Coto & Cia" in out

    def test_colapsa_espacios_y_lineas_vacias(self):
        html = "<td>Fecha:</td><td>15/07/2026</td>\n\n\n<p>Hora: 10:30</p>"
        out = html_a_texto(html)
        assert "\n\n" not in out


# ─────────────────────────────────────────────────────────────
# parse_visa — formatos reales documentados en la skill bna-gmail-watcher
# ─────────────────────────────────────────────────────────────

class TestParseVisa:
    def test_consumo_normal(self):
        texto = (
            "Queremos informarte que registramos una autorización de consumo "
            "de $ 75.363,00 en el establecimiento MERPAGO*TIENDAOBJETOS , "
            "el día 18/07/2026 a las 11:56hs con la tarjeta de "
            "VALENZUELA FERREYRA finalizada en 7101"
        )
        d = parse_visa(texto)
        assert d is not None
        assert d["tipo"] == "VISA"
        assert d["monto_texto"] == "75.363,00"
        assert d["comercio"] == "MERPAGO*TIENDAOBJETOS"
        assert d["fecha"] == "18/07/2026"
        assert d["hora"] == "11:56"
        assert d["ultimos4"] == "7101"
        assert d["cuotas"] == 1

    def test_consumo_con_cuotas_inline(self):
        texto = (
            "autorización de consumo de $ 75.363,00 en 3 cuotas en el "
            "establecimiento MERPAGO*TIENDAOBJETOS , el día 18/07/2026 "
            "a las 11:56hs con la tarjeta de VALENZUELA FERREYRA "
            "finalizada en 7101"
        )
        d = parse_visa(texto)
        assert d["cuotas"] == 3
        assert d["monto_texto"] == "75.363,00"

    def test_debito_automatico_no_dice_consumo(self):
        texto = (
            "autorización del débito automático de $ 1.234,56 en el "
            "establecimiento AUTOPISTAS URBANAS , el día 05/07/2026 "
            "a las 03:00hs con la tarjeta de VALENZUELA FERREYRA "
            "finalizada en 7101"
        )
        d = parse_visa(texto)
        assert d is not None
        assert d["comercio"] == "AUTOPISTAS URBANAS"
        assert d["cuotas"] == 1

    def test_texto_no_relacionado_devuelve_none(self):
        assert parse_visa("hola como estas, este mail no tiene nada que ver") is None

    def test_ultimos4_toma_los_ultimos_4_digitos(self):
        # El grupo de la tarjeta puede venir con 3 o 4 dígitos en el mail;
        # [-4:] siempre debe devolver como máximo 4.
        texto = (
            "autorización de consumo de $ 100,00 en el establecimiento X , "
            "el día 01/01/2026 a las 10:00hs con la tarjeta de Y "
            "finalizada en 328"
        )
        d = parse_visa(texto)
        assert d["ultimos4"] == "328"


# ─────────────────────────────────────────────────────────────
# parse_master — formato de campos etiquetados
# ─────────────────────────────────────────────────────────────

class TestParseMaster:
    def test_mail_directo_normal(self):
        texto = (
            "Comercio: Cabify\n"
            "Importe: 4.500,00\n"
            "Fecha: 15/07/2026\n"
            "Hora: 10:30\n"
            "Cantidad cuotas: 01\n"
            "Estado: APROBADA\n"
            "Últimos 4 dígitos de la tarjeta: 1234\n"
            "Tipo de Movimiento: Compra\n"
        )
        d = parse_master(texto)
        assert d is not None
        assert d["comercio"] == "Cabify"
        assert d["monto_texto"] == "4.500,00"
        assert d["fecha"] == "15/07/2026"
        assert d["cuotas"] == 1
        assert d["ultimos4"] == "1234"

    def test_regresion_mail_reenviado_lineas_aplanadas(self):
        # Bug real (julio 2026, ver Skills/bna-gmail-watcher/SKILL.md):
        # sin el corte no-greedy explícito, el comercio se comía todos los
        # campos siguientes cuando el reenvío aplana los saltos de línea.
        texto = (
            "Comercio: Cabify  Importe: 40,00  Moneda: PESOS  "
            "Fecha: 15/07/2026  Hora: 10:30  Cantidad cuotas: 01  "
            "Estado: APROBADA"
        )
        d = parse_master(texto)
        assert d is not None
        assert d["comercio"] == "Cabify"
        assert d["monto_texto"] == "40,00"
        assert d["fecha"] == "15/07/2026"

    def test_estado_no_aprobada_se_descarta(self):
        texto = (
            "Comercio: Cabify\nImporte: 40,00\nFecha: 15/07/2026\n"
            "Estado: RECHAZADA\n"
        )
        assert parse_master(texto) is None

    def test_sin_estado_no_se_descarta(self):
        # "Estado" es opcional: si no viene, no hay razón para rechazar.
        texto = "Comercio: Cabify\nImporte: 40,00\nFecha: 15/07/2026\n"
        d = parse_master(texto)
        assert d is not None

    def test_faltan_campos_obligatorios(self):
        assert parse_master("Comercio: Cabify\nFecha: 15/07/2026\n") is None
        assert parse_master("Importe: 40,00\nFecha: 15/07/2026\n") is None
        assert parse_master("texto sin nada de esto") is None

    def test_cuotas_por_defecto_uno(self):
        texto = "Comercio: Cabify\nImporte: 40,00\nFecha: 15/07/2026\n"
        assert parse_master(texto)["cuotas"] == 1

    def test_tipo_movimiento_compra_normal(self):
        texto = (
            "Comercio: Cabify\nImporte: 40,00\nFecha: 15/07/2026\n"
            "Tipo de Movimiento: COMPRA\n"
        )
        d = parse_master(texto)
        assert d["tipo_mov"] == "COMPRA"
        assert es_reversa(d) is False

    def test_tipo_movimiento_compra_reversada(self):
        # Bug real (ago-17): un \w+ suelto cortaba en el primer espacio y
        # perdía "REVERSADA" -- compra y reversa quedaban indistinguibles.
        texto = (
            "Comercio: Cabify\nImporte: 40,00\nFecha: 15/07/2026\n"
            "Tipo de Movimiento: COMPRA REVERSADA\n"
        )
        d = parse_master(texto)
        assert d["tipo_mov"] == "COMPRA REVERSADA"
        assert es_reversa(d) is True

    def test_tipo_movimiento_ausente_no_es_reversa(self):
        texto = "Comercio: Cabify\nImporte: 40,00\nFecha: 15/07/2026\n"
        assert es_reversa(parse_master(texto)) is False


# ─────────────────────────────────────────────────────────────
# parse_transferencia
# ─────────────────────────────────────────────────────────────

class TestParseTransferencia:
    def test_transferencia_normal(self):
        texto = (
            "Te informamos que recibiste una transferencia.\n"
            "Importe $ 250.000,00\n"
            "Nombre del Originante TOMAS FERREYRA\n"
            "fue recibida el día 20/07/2026 a las 14:32:10\n"
            "Identificador de Transferencia ABC123XYZ\n"
        )
        d = parse_transferencia(texto)
        assert d is not None
        assert d["tipo"] == "TRANSFERENCIA"
        assert d["monto_texto"] == "250.000,00"
        assert d["quien"] == "TOMAS FERREYRA"
        assert d["fecha"] == "20/07/2026"
        assert d["hora"] == "14:32"
        assert d["id_transferencia"] == "ABC123XYZ"

    def test_sin_originante_no_rompe(self):
        texto = "Importe $ 1.000,00\nfue recibida el día 01/01/2026 a las 09:00:00\n"
        d = parse_transferencia(texto)
        assert d is not None
        assert d["quien"] == ""
        assert d["id_transferencia"] == ""

    def test_sin_monto_o_fecha_devuelve_none(self):
        assert parse_transferencia("Nombre del Originante TOMAS\n") is None


# ─────────────────────────────────────────────────────────────
# parse_transferencia_enviada — transferencias SALIENTES (jul-24).
# "Nombre del Destinatario" viene vacío en los mails reales -> a
# propósito NO se intenta extraer "quien" acá (ver docstring del parser).
# ─────────────────────────────────────────────────────────────

class TestParseTransferenciaEnviada:
    def test_mail_real_con_destinatario_vacio(self):
        # Formato real verificado (jul-24): "Nombre del Destinatario" queda
        # en blanco, seguido directo por "CBU Crédito" — sin valor visible.
        texto = (
            "Débito de Transferencia\n"
            "Estimado FERREYRA VALENZUELA MARTIN ESTEBAN :\n"
            "Le informamos que se cursó con éxito el débito de la Transferencia "
            "generada el día 24/07/2026 a las 10:16:19 a través de Home Banking.\n"
            "Identificador de Transferencia\n"
            "1ABC00TEST000000000001\n"
            "Concepto\n"
            "VAR\n"
            "Número de Comprobante\n"
            "Importe\n"
            "$ 10000.00\n"
            "CBU Débito \n"
            "0110000000000000000001\n"
            "CUIT del Destinatario\n"
            "20222222223\n"
            "Nombre del Destinatario\n"
            "CBU Crédito \n"
            "0000003100000000000002"
        )
        d = parse_transferencia_enviada(texto)
        assert d is not None
        assert d["tipo"] == "TRANSFERENCIA_ENVIADA"
        assert d["monto_texto"] == "10000.00"
        assert d["fecha"] == "24/07/2026"
        assert d["hora"] == "10:16"
        assert d["id_transferencia"] == "1ABC00TEST000000000001"
        # A propósito: nunca intenta sacar un nombre del destinatario.
        assert d["quien"] == ""
        # Pero el CBU de destino sí está en el mail y ahora se extrae, para
        # poder mostrar al menos ESO en vez de un "Transferencia enviada"
        # sin ningún dato de a quién (pedido real de Martin, ago-17).
        assert d["cbu_destino"] == "0000003100000000000002"

    def test_sin_cbu_credito_no_rompe(self):
        texto = "Importe\n$ 5000.00\ngenerada el día 01/01/2026 a las 10:00:00\n"
        d = parse_transferencia_enviada(texto)
        assert d["cbu_destino"] == ""

    def test_sin_monto_o_fecha_devuelve_none(self):
        assert parse_transferencia_enviada("Identificador de Transferencia ABC\n") is None

    def test_formato_nuevo_bnanet_con_destinatario(self):
        # Mail real (ago-26): BNA+ mandó "Aviso de transferencia" desde un
        # remitente nuevo (bnanet, no bnainfo) -- no traía este formato
        # hasta ahora, se estaba ignorando por completo (ni se buscaba en
        # Gmail). A diferencia del formato viejo, SÍ trae el destinatario.
        texto = "Realizaste una transferencia a PEREYRA LUCIANA por $ 102.111,00."
        d = parse_transferencia_enviada(texto)
        assert d is not None
        assert d["tipo"] == "TRANSFERENCIA_ENVIADA"
        assert d["monto_texto"] == "102.111,00"
        assert d["quien"] == "PEREYRA LUCIANA"
        assert d["fecha"] == ""
        assert d["hora"] == ""
        assert d["id_transferencia"] == ""
        assert d["cbu_destino"] == ""

    def test_formato_viejo_tiene_prioridad_si_ambos_matchean(self):
        # Si algún día un mail trajera ambos patrones (poco probable, pero
        # el formato viejo es estrictamente más rico en datos) el viejo
        # gana -- fecha/hora/id reales en vez de vacíos.
        texto = (
            "Realizaste una transferencia a PEREYRA LUCIANA por $ 102.111,00.\n"
            "Importe\n$ 102111.00\n"
            "generada el día 24/07/2026 a las 10:16:19"
        )
        d = parse_transferencia_enviada(texto)
        assert d["fecha"] == "24/07/2026"


# ─────────────────────────────────────────────────────────────
# parse_debin — mails reales mandados por Martin (ago-5): uno de
# MercadoLibre (tercero, debe notificarse) y uno de Cocos Capital (cuenta
# de inversión propia, debe seguir ignorándose por CUIT).
# ─────────────────────────────────────────────────────────────

class TestParseDebin:
    def test_debin_de_tercero_mercadolibre(self):
        texto = (
            "Confirmación de acreditación de DEBIN\n"
            "Estimado FERREYRA VALENZUELA MARTIN ESTEBAN :\n"
            "Le informamos que se cursó con éxito la acreditación de Debin "
            "recibida el día 05/08/2026 a las 14:58:42.\n"
            "Identificador del Debin\tRD00TEST0000000000000X\n"
            "Concepto\tVAR\n"
            "Número de Comprobante\t\n"
            "Importe\t$ 10000.00\n"
            "Fecha de Expiración\t\n"
            "CBU Crédito\t0110000000000000000001\n"
            "CUIT del Pagador\t30703088534\n"
            "Nombre del Pagador\tMERCADOLIBRE S.R.L.\n"
            "Puede consultar los DEBINes desde su Home Banking/Banca "
            "Electrónica para Empresas del Banco Nación.\n"
            "Saludos cordiales.\n"
        )
        d = parse_debin(texto)
        assert d is not None
        assert d["tipo"] == "DEBIN"
        assert d["monto_texto"] == "10000.00"
        assert d["quien"] == "MERCADOLIBRE S.R.L."
        assert d["cuit_pagador"] == "30703088534"
        assert d["cuit_pagador"] != CUIT_COCOS_CAPITAL
        assert d["fecha"] == "05/08/2026"
        assert d["hora"] == "14:58"
        assert d["id_debin"] == "RD00TEST0000000000000X"

    def test_debin_de_cocos_capital_se_reconoce_por_cuit(self):
        texto = (
            "Confirmación de acreditación de DEBIN\n"
            "Estimado FERREYRA VALENZUELA MARTIN ESTEBAN :\n"
            "Le informamos que se cursó con éxito la acreditación de Debin "
            "recibida el día 05/08/2026 a las 13:04:53.\n"
            "Identificador del Debin\t3D5W612EWW11GZ6O2GXYVR\n"
            "Concepto\tVAR\n"
            "Número de Comprobante\t\n"
            "Importe\t$ 2000000.80\n"
            "Fecha de Expiración\t\n"
            "CBU Crédito\t0110000000000000000001\n"
            "CUIT del Pagador\t30708424478\n"
            "Nombre del Pagador\tCocos Capital S.A.\n"
            "Puede consultar los DEBINes desde su Home Banking/Banca "
            "Electrónica para Empresas del Banco Nación.\n"
            "Saludos cordiales.\n"
        )
        d = parse_debin(texto)
        assert d is not None
        assert d["cuit_pagador"] == CUIT_COCOS_CAPITAL
        assert d["quien"] == "Cocos Capital S.A."

    def test_sin_monto_o_fecha_devuelve_none(self):
        assert parse_debin("Identificador del Debin ABC\n") is None


# ─────────────────────────────────────────────────────────────
# clasificar_mail / parsear (dispatcher)
# ─────────────────────────────────────────────────────────────

class TestClasificarMail:
    def test_visa(self):
        assert clasificar_mail(REMITENTE_VISA, ASUNTO_VISA) == "VISA"

    def test_master(self):
        assert clasificar_mail(REMITENTE_MASTER, ASUNTO_MASTER) == "MASTER"

    def test_transferencia(self):
        assert clasificar_mail(
            REMITENTE_TRANSFERENCIA, f"{ASUNTO_TRANSFERENCIA} - 20/07/2026 14:32"
        ) == "TRANSFERENCIA"

    def test_transferencia_enviada_no_se_confunde_con_recibida(self):
        # "Transferencia Debitada" no debe matchear como "Transferencia
        # Acreditada" (jul-24) — plata que Martin manda, no que recibe.
        assert clasificar_mail(
            REMITENTE_TRANSFERENCIA, f"{ASUNTO_TRANSFERENCIA_ENVIADA} -  24/07/2026 10:16"
        ) == "TRANSFERENCIA_ENVIADA"

    def test_transferencia_enviada_formato_nuevo_bnanet(self):
        assert clasificar_mail(
            REMITENTE_TRANSFERENCIA_NUEVA, ASUNTO_TRANSFERENCIA_ENVIADA_NUEVA
        ) == "TRANSFERENCIA_ENVIADA"

    def test_remitente_nuevo_no_se_confunde_con_el_viejo(self):
        # bnanet no es bnainfo -- si algún día bnainfo también manda un
        # "Aviso de transferencia" genérico, no debería clasificar nada
        # (ambigüedad real, mismo caso ya documentado en santander_parser.py).
        assert clasificar_mail(REMITENTE_TRANSFERENCIA, ASUNTO_TRANSFERENCIA_ENVIADA_NUEVA) is None

    def test_debin_se_clasifica_como_debin(self):
        # "Debin Acreditado" puede ser un tercero (MercadoLibre) o la cuenta
        # de inversión propia (Cocos Capital) -- el asunto solo alcanza para
        # saber que ES un Debin, distinguir de quién viene requiere el CUIT
        # del cuerpo (ago-5, ver parse_debin/CUIT_COCOS_CAPITAL).
        assert clasificar_mail(
            REMITENTE_TRANSFERENCIA, f"{ASUNTO_DEBIN} -  17/07/2026 17:22"
        ) == "DEBIN"

    def test_case_insensitive(self):
        assert clasificar_mail(REMITENTE_VISA.upper(), ASUNTO_VISA.upper()) == "VISA"

    def test_prefijo_re_no_rompe_asunto(self):
        # Reenviado a mano conserva "RE:"/"RV:" adelante (ver gotcha #5 de
        # la skill bna-gmail-watcher) — el chequeo es "contiene", no exacto.
        assert clasificar_mail(REMITENTE_MASTER, f"RV: {ASUNTO_MASTER}") == "MASTER"

    def test_remitente_no_reconocido(self):
        assert clasificar_mail("otro@banco.com", ASUNTO_VISA) is None

    def test_asunto_no_coincide(self):
        assert clasificar_mail(REMITENTE_VISA, "Un asunto cualquiera") is None

    def test_vacios_no_rompen(self):
        assert clasificar_mail(None, None) is None
        assert clasificar_mail("", "") is None


class TestParsearDispatcher:
    def test_tipo_desconocido(self):
        assert parsear("OTRO", "cualquier texto") is None

    def test_transferencia_enviada_dispatch(self):
        texto = "Importe\n$ 5000.00\ngenerada el día 01/01/2026 a las 10:00:00\n"
        d = parsear("TRANSFERENCIA_ENVIADA", texto)
        assert d is not None
        assert d["tipo"] == "TRANSFERENCIA_ENVIADA"

    def test_debin_dispatch(self):
        texto = (
            "recibida el día 05/08/2026 a las 14:58:42.\n"
            "Importe\t$ 10000.00\n"
            "CUIT del Pagador\t30703088534\n"
            "Nombre del Pagador\tMERCADOLIBRE S.R.L.\n"
        )
        d = parsear("DEBIN", texto)
        assert d is not None
        assert d["tipo"] == "DEBIN"
