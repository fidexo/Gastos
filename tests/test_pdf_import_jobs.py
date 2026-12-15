import asyncio
import json
from unittest.mock import MagicMock

from google.api_core.exceptions import NotFound, PreconditionFailed

from services.pdf_import_jobs import (
    ColisionDeUsuarioPdfJob,
    LimpiezaPdfJobError,
    PdfImportJobStore,
)


class _Blob:
    def __init__(self, objetos, nombre):
        self.objetos = objetos
        self.nombre = nombre
        self.generation = None

    def upload_from_string(self, contenido, **kwargs):
        esperado = kwargs.get("if_generation_match")
        actual = self.objetos.get(self.nombre)
        if esperado == 0 and actual is not None:
            raise PreconditionFailed("alta duplicada")
        if esperado not in (None, 0) and (actual is None or actual[1] != esperado):
            raise AssertionError("generación inesperada")
        generacion = (actual[1] + 1) if actual else 1
        datos = contenido.encode() if isinstance(contenido, str) else contenido
        self.objetos[self.nombre] = (datos, generacion)
        self.generation = generacion

    def download_as_text(self, **kwargs):
        if self.nombre not in self.objetos:
            raise NotFound(self.nombre)
        esperado = kwargs.get("if_generation_match")
        if esperado is not None and self.objetos[self.nombre][1] != esperado:
            raise AssertionError("generación inesperada al leer")
        return self.objetos[self.nombre][0].decode()

    def download_as_bytes(self):
        return self.objetos[self.nombre][0]

    def reload(self):
        # Simula el NotFound real de google-cloud-storage (antes tiraba
        # KeyError acá, distinto del comportamiento real -- ver adenda C5,
        # necesario para que _resolver_estado_del_usuario detecte marcadores
        # huérfanos igual en test que en producción).
        if self.nombre not in self.objetos:
            raise NotFound(self.nombre)
        self.generation = self.objetos[self.nombre][1]

    def delete(self):
        if self.nombre not in self.objetos:
            raise NotFound(self.nombre)
        self.objetos.pop(self.nombre, None)


class _Bucket:
    def __init__(self, objetos):
        self.objetos = objetos

    def blob(self, nombre):
        return _Blob(self.objetos, nombre)


class _Storage:
    def __init__(self):
        self.objetos = {}

    def bucket(self, _nombre):
        return _Bucket(self.objetos)

    def list_blobs(self, _bucket, prefix):
        return [_Blob(self.objetos, nombre) for nombre in self.objetos if nombre.startswith(prefix)]


class _BlobQueFalla(_Blob):
    """Simula una escritura que sí se persiste del lado del servidor pero
    devuelve un error al cliente (timeout/resultado incierto) -- para el
    patrón que sea, no solo PreconditionFailed."""
    def __init__(self, objetos, nombre, patron):
        super().__init__(objetos, nombre)
        self.patron = patron

    def upload_from_string(self, contenido, **kwargs):
        if self.patron in self.nombre:
            super().upload_from_string(contenido, **kwargs)
            raise TimeoutError("timeout simulado del cliente GCS")
        return super().upload_from_string(contenido, **kwargs)


class _StorageQueFalla(_Storage):
    def __init__(self, objetos, patron):
        self.objetos = objetos
        self.patron = patron

    def bucket(self, _nombre):
        bucket = _Bucket(self.objetos)
        bucket.blob = lambda nombre: _BlobQueFalla(self.objetos, nombre, self.patron)
        return bucket


def _store(monkeypatch):
    store = PdfImportJobStore(
        bucket="bucket", project="project", location="location", queue="queue",
        worker_url="https://worker", task_secret="secret",
    )
    storage = _Storage()
    monkeypatch.setattr(store, "_storage", lambda: storage)
    monkeypatch.setattr(store, "_encolar_sync", lambda job_id: None)
    return store, storage


def test_job_durable_claim_y_completion_borra_solo_el_pdf(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "a" * 32
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))

    assert asyncio.run(store.obtener(job_id, user_id="otro")) is None
    reclamado = asyncio.run(store.reclamar(job_id))
    estado, lease, contenido = reclamado
    assert estado["status"] == "processing"
    assert contenido == b"%PDF-1.4"

    assert asyncio.run(store.completar(job_id, lease, {"tipo": "VISA"})) is True
    final = asyncio.run(store.obtener(job_id, user_id="user-1"))
    assert final["status"] == "succeeded"
    assert final["result"] == {"tipo": "VISA"}
    assert store._payload(job_id) not in storage.objetos
    assert json.loads(storage.objetos[store._estado(job_id)][0])["lease_token"] is None


def test_job_fallido_conserva_payload_y_se_puede_reintentar(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "b" * 32
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=True, contenido=b"%PDF-1.4",
    ))
    _, lease, _ = asyncio.run(store.reclamar(job_id))

    assert asyncio.run(store.fallar(job_id, lease, "parser inválido")) is True
    final = asyncio.run(store.obtener(job_id, user_id="user-1"))
    assert final["status"] == "failed"
    assert final["error"] == "parser inválido"
    assert store._payload(job_id) in storage.objetos

    reintentado = asyncio.run(store.reintentar(job_id, user_id="user-1"))
    assert reintentado["status"] == "queued"
    _, lease_2, contenido = asyncio.run(store.reclamar(job_id))
    assert contenido == b"%PDF-1.4"
    assert asyncio.run(store.completar(job_id, lease_2, {"tipo": "VISA"})) is True
    assert store._payload(job_id) not in storage.objetos


def test_reintento_no_permite_otro_usuario(monkeypatch):
    store, _ = _store(monkeypatch)
    job_id = "c" * 32
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))
    _, lease, _ = asyncio.run(store.reclamar(job_id))
    asyncio.run(store.fallar(job_id, lease, "fallo"))
    assert asyncio.run(store.reintentar(job_id, user_id="otro")) is None


def test_marcar_visto_confirma_del_lado_del_servidor(monkeypatch):
    """Bug real, 31-ago-26: localStorage no persiste de forma confiable en
    Safari standalone/PWA (iPhone) -- un job exitoso reaparecía en cada
    apertura de la app pese a que el cliente ya lo había "confirmado"
    localmente. El ack real tiene que vivir del lado del servidor."""
    store, _ = _store(monkeypatch)
    job_id = "f0" * 16
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))
    _, lease, _ = asyncio.run(store.reclamar(job_id))
    asyncio.run(store.completar(job_id, lease, {"tipo": "VISA"}))
    assert asyncio.run(store.obtener(job_id, user_id="user-1"))["ack"] is False

    assert asyncio.run(store.marcar_visto(job_id, user_id="user-1")) is True

    assert asyncio.run(store.obtener(job_id, user_id="user-1"))["ack"] is True


def test_marcar_visto_es_idempotente(monkeypatch):
    store, _ = _store(monkeypatch)
    job_id = "f1" * 16
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))

    assert asyncio.run(store.marcar_visto(job_id, user_id="user-1")) is True
    assert asyncio.run(store.marcar_visto(job_id, user_id="user-1")) is True


def test_marcar_visto_false_si_no_existe_o_es_de_otro_usuario(monkeypatch):
    store, _ = _store(monkeypatch)
    job_id = "f2" * 16
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))

    assert asyncio.run(store.marcar_visto("no-existe" + "0" * 24, user_id="user-1")) is False
    assert asyncio.run(store.marcar_visto(job_id, user_id="otro")) is False


def test_lista_solo_estados_del_usuario(monkeypatch):
    store, _ = _store(monkeypatch)
    for job_id, user_id in [("d" * 32, "user-1"), ("e" * 32, "otro")]:
        asyncio.run(store.crear(
            job_id=job_id, user_id=user_id, actor_email="usuario@example.com",
            filename="resumen.pdf", consentimiento=False, contenido=b"%PDF" + job_id.encode(),
        ))
    assert [e["id"] for e in asyncio.run(store.listar(user_id="user-1"))] == ["d" * 32]


def test_mismo_job_no_se_encola_dos_veces(monkeypatch):
    store, _ = _store(monkeypatch)
    encolar = MagicMock()
    monkeypatch.setattr(store, "_encolar_sync", encolar)
    datos = dict(
        job_id="f" * 32, user_id="user-1", actor_email="usuario@example.com",
        filename="resumen.pdf", consentimiento=False, contenido=b"%PDF-igual",
    )

    primero = asyncio.run(store.crear(**datos))
    segundo = asyncio.run(store.crear(**datos))

    assert primero["id"] == segundo["id"]
    encolar.assert_called_once_with("f" * 32)


def test_alta_exitosa_crea_marcador(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "1" * 32
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="uno@example.com",
        filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))
    assert store._marcador("user-1", job_id) in storage.objetos
    # el marcador es inmutable/sin estado propio: solo el job_id
    assert storage.objetos[store._marcador("user-1", job_id)][0].decode() == job_id


def test_falla_al_escribir_payload_deshace_estado(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "2" * 32
    falla = _StorageQueFalla(storage.objetos, "payload")
    monkeypatch.setattr(store, "_storage", lambda: falla)

    try:
        asyncio.run(store.crear(
            job_id=job_id, user_id="user-1", actor_email="x@example.com",
            filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
        ))
        assert False, "debería haber propagado la excepción"
    except TimeoutError:
        pass
    assert store._estado(job_id) not in storage.objetos
    assert store._payload(job_id) not in storage.objetos
    assert store._marcador("user-1", job_id) not in storage.objetos


def test_falla_incierta_al_escribir_marcador_deshace_todo(monkeypatch):
    """El marcador puede haberse persistido del lado del servidor aunque el
    cliente reciba un error -- el rollback debe converger a "nada existe"
    igual, no solo cuando la escritura falló de verdad."""
    store, storage = _store(monkeypatch)
    job_id = "3" * 32
    original = store._crear_marcador_sync

    def _marcador_incierto(user_id, jid):
        original(user_id, jid)
        raise TimeoutError("timeout simulado del cliente GCS")

    monkeypatch.setattr(store, "_crear_marcador_sync", _marcador_incierto)

    try:
        asyncio.run(store.crear(
            job_id=job_id, user_id="user-1", actor_email="x@example.com",
            filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
        ))
        assert False, "debería haber propagado la excepción"
    except TimeoutError:
        pass
    assert store._estado(job_id) not in storage.objetos
    assert store._payload(job_id) not in storage.objetos
    assert store._marcador("user-1", job_id) not in storage.objetos, (
        "el marcador se había persistido igual del lado del servidor; "
        "el rollback debe borrarlo aunque el cliente haya visto un error")


def test_falla_al_encolar_deshace_todo_incluido_marcador(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "4" * 32
    monkeypatch.setattr(store, "_encolar_sync", MagicMock(side_effect=TimeoutError("timeout")))

    try:
        asyncio.run(store.crear(
            job_id=job_id, user_id="user-1", actor_email="x@example.com",
            filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
        ))
        assert False, "debería haber propagado la excepción"
    except TimeoutError:
        pass
    assert store._estado(job_id) not in storage.objetos
    assert store._payload(job_id) not in storage.objetos
    assert store._marcador("user-1", job_id) not in storage.objetos


def test_limpieza_intenta_todos_los_artefactos_aunque_haya_fallas(monkeypatch):
    store, _ = _store(monkeypatch)
    job_id = "0" * 32
    nombres = [
        store._payload(job_id), store._estado(job_id), store._marcador("user-1", job_id),
    ]
    borrados = []
    blobs = {}
    for nombre in nombres:
        blob = MagicMock()
        blobs[nombre] = blob
    bucket = MagicMock()
    bucket.blob.side_effect = lambda nombre: blobs[nombre]
    storage = MagicMock()
    storage.bucket.return_value = bucket
    monkeypatch.setattr(store, "_storage", lambda: storage)

    def borrar_con(resultado, blob):
        def borrar():
            borrados.append(blob)
            raise resultado
        return borrar

    blobs[nombres[0]].delete.side_effect = borrar_con(TimeoutError("payload"), blobs[nombres[0]])
    blobs[nombres[1]].delete.side_effect = borrar_con(NotFound(nombres[1]), blobs[nombres[1]])
    blobs[nombres[2]].delete.side_effect = borrar_con(TimeoutError("marcador"), blobs[nombres[2]])

    try:
        store._borrar_todo_sync(job_id, "user-1")
        assert False, "debería informar las fallas después de intentar todos los borrados"
    except LimpiezaPdfJobError as exc:
        assert "2 artefactos" in str(exc)

    assert borrados == [blobs[nombre] for nombre in nombres]


def test_colision_de_usuario_falla_cerrado(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "5" * 32
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="uno@example.com",
        filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))

    try:
        asyncio.run(store.crear(
            job_id=job_id, user_id="user-2", actor_email="dos@example.com",
            filename="otro.pdf", consentimiento=False, contenido=b"%PDF-otro",
        ))
        assert False, "debería fallar cerrado ante la colisión de usuario"
    except ColisionDeUsuarioPdfJob:
        pass
    # no se crea ni expone nada bajo la ruta del usuario equivocado
    assert store._marcador("user-2", job_id) not in storage.objetos
    assert asyncio.run(store.listar(user_id="user-2")) == []
    # el job original de user-1 sigue intacto y accesible por su dueño real
    estado = asyncio.run(store.obtener(job_id, user_id="user-1"))
    assert estado["actor_email"] == "uno@example.com"


def test_repara_marcador_faltante_sin_reencolar(monkeypatch):
    store, storage = _store(monkeypatch)
    encolar = MagicMock()
    monkeypatch.setattr(store, "_encolar_sync", encolar)
    job_id = "6" * 32
    datos = dict(
        job_id=job_id, user_id="user-1", actor_email="x@example.com",
        filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    )
    asyncio.run(store.crear(**datos))
    encolar.assert_called_once_with(job_id)

    # Simula un marcador perdido (ej. el primer intento falló entre la
    # escritura del estado y la del marcador, antes de esta corrección).
    storage.objetos.pop(store._marcador("user-1", job_id), None)
    assert asyncio.run(store.listar(user_id="user-1")) == []

    asyncio.run(store.crear(**datos))
    encolar.assert_called_once_with(job_id)  # sigue siendo una sola vez -- no reencoló
    assert [e["id"] for e in asyncio.run(store.listar(user_id="user-1"))] == [job_id]


def test_falla_al_reparar_marcador_preserva_job_y_propaga_error(monkeypatch):
    store, storage = _store(monkeypatch)
    encolar = MagicMock()
    monkeypatch.setattr(store, "_encolar_sync", encolar)
    job_id = "d" * 32
    datos = dict(
        job_id=job_id, user_id="user-1", actor_email="x@example.com",
        filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    )
    asyncio.run(store.crear(**datos))
    storage.objetos.pop(store._marcador("user-1", job_id), None)
    original = store._crear_marcador_sync
    monkeypatch.setattr(
        store, "_crear_marcador_sync",
        MagicMock(side_effect=TimeoutError("marcador no reparado")),
    )

    try:
        asyncio.run(store.crear(**datos))
        assert False, "no debe devolver falso éxito si la reparación falla"
    except TimeoutError:
        pass

    assert store._estado(job_id) in storage.objetos
    assert store._payload(job_id) in storage.objetos
    encolar.assert_called_once_with(job_id)

    monkeypatch.setattr(store, "_crear_marcador_sync", original)
    asyncio.run(store.crear(**datos))
    assert store._marcador("user-1", job_id) in storage.objetos
    encolar.assert_called_once_with(job_id)


def test_marcador_huerfano_se_excluye_de_listar(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "7" * 32
    storage.objetos[store._marcador("user-1", job_id)] = (job_id.encode(), 1)
    assert asyncio.run(store.listar(user_id="user-1")) == []


def test_marcador_bajo_usuario_incorrecto_se_excluye(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "8" * 32
    asyncio.run(store.crear(
        job_id=job_id, user_id="user-1", actor_email="x@example.com",
        filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))
    # Marcador corrupto/mal ubicado: apunta a un job real de OTRO usuario.
    storage.objetos[store._marcador("intruso", job_id)] = (job_id.encode(), 1)

    assert asyncio.run(store.listar(user_id="intruso")) == []
    # el dueño real sigue viendo su propio job sin problema
    assert [e["id"] for e in asyncio.run(store.listar(user_id="user-1"))] == [job_id]


def test_marcadores_corruptos_no_ocultan_un_job_valido(monkeypatch):
    store, storage = _store(monkeypatch)
    valido = "e" * 32
    asyncio.run(store.crear(
        job_id=valido, user_id="user-1", actor_email="x@example.com",
        filename="r.pdf", consentimiento=False, contenido=b"%PDF-1.4",
    ))
    storage.objetos[store._marcador("user-1", "f" * 32)] = (b"../../contenido-invalido", 1)
    estado_corrupto = "1" * 32
    storage.objetos[store._marcador("user-1", estado_corrupto)] = (estado_corrupto.encode(), 1)
    storage.objetos[store._estado(estado_corrupto)] = (b"{json-invalido", 1)

    resultado = asyncio.run(store.listar(user_id="user-1"))

    assert [estado["id"] for estado in resultado] == [valido]


def test_listar_no_lee_ni_devuelve_estados_de_otro_usuario(monkeypatch):
    store, storage = _store(monkeypatch)
    for job_id, user_id in [("9" * 32, "user-a"), ("a" * 32, "user-b")]:
        asyncio.run(store.crear(
            job_id=job_id, user_id=user_id, actor_email="x@example.com",
            filename="r.pdf", consentimiento=False, contenido=b"%PDF" + job_id.encode(),
        ))
    resultado = asyncio.run(store.listar(user_id="user-a"))
    assert [e["id"] for e in resultado] == ["9" * 32]
    assert all(e["user_id"] == "user-a" for e in resultado)


def test_job_legacy_sin_marcador_sigue_operando(monkeypatch):
    """Jobs creados antes de este cambio (sin marcador) no aparecen en
    listar(), pero obtener/reclamar/completar/reintentar/fallar siguen
    funcionando -- ninguno depende del marcador."""
    store, storage = _store(monkeypatch)
    job_id = "b" * 32
    estado = {
        "id": job_id, "user_id": "user-1", "actor_email": "x@example.com",
        "filename": "r.pdf", "consentimiento": False,
        "status": "queued", "attempts": 0, "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00", "result": None, "error": None,
        "error_code": None, "lease_token": None,
    }
    storage.objetos[store._estado(job_id)] = (json.dumps(estado).encode(), 1)
    storage.objetos[store._payload(job_id)] = (b"%PDF-legacy", 1)

    assert asyncio.run(store.obtener(job_id, user_id="user-1"))["id"] == job_id
    assert asyncio.run(store.listar(user_id="user-1")) == []

    reclamado = asyncio.run(store.reclamar(job_id))
    assert reclamado is not None
    _, lease, contenido = reclamado
    assert contenido == b"%PDF-legacy"

    job_id_2 = "c" * 32
    estado2 = dict(estado, id=job_id_2)
    storage.objetos[store._estado(job_id_2)] = (json.dumps(estado2).encode(), 1)
    storage.objetos[store._payload(job_id_2)] = (b"%PDF-legacy2", 1)
    _, lease2, _ = asyncio.run(store.reclamar(job_id_2))
    asyncio.run(store.fallar(job_id_2, lease2, "fallo simulado"))
    reintentado = asyncio.run(store.reintentar(job_id_2, user_id="user-1"))
    assert reintentado["status"] == "queued"

    assert asyncio.run(store.completar(job_id, lease, {"tipo": "VISA"})) is True


def test_borrar_todo_es_idempotente_ante_notfound(monkeypatch):
    store, storage = _store(monkeypatch)
    job_id = "d" * 32
    # Nada existe todavía -- no debería lanzar.
    store._borrar_todo_sync(job_id, "user-1")
    assert store._estado(job_id) not in storage.objetos
    # Reejecutarlo (ej. limpieza interrumpida y reanudada) tampoco debería
    # lanzar, tanto si algo quedó a medio borrar como si ya no queda nada.
    store._borrar_todo_sync(job_id, "user-1")
