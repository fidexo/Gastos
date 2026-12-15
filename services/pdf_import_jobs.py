"""Cola durable para resúmenes PDF sobre Cloud Storage y Cloud Tasks."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any


logger = logging.getLogger(__name__)

_TERMINALES = {"succeeded", "failed"}


class ColisionDeUsuarioPdfJob(RuntimeError):
    """El job_id ya existe con un user_id distinto al solicitado -- no
    debería ocurrir salvo colisión de hash (job_id incluye el user_id en su
    cómputo). Se falla cerrado: nunca se expone el job ajeno ni se crea un
    marcador bajo la ruta del usuario equivocado."""


class LimpiezaPdfJobError(RuntimeError):
    """Uno o más artefactos de un alta fallida no pudieron eliminarse."""


def _ahora() -> datetime:
    return datetime.now(timezone.utc)


def _iso(fecha: datetime | None = None) -> str:
    return (fecha or _ahora()).isoformat()


class PdfImportJobStore:
    """Persiste payload y estado fuera del proceso; el PDF se borra al terminar."""

    def __init__(self, *, bucket: str, project: str, location: str, queue: str,
                 worker_url: str, task_secret: str):
        if not all((bucket, project, location, queue, worker_url, task_secret)):
            raise ValueError("Configuración incompleta de la cola de importación PDF")
        self.bucket_name = bucket
        self.project = project
        self.location = location
        self.queue = queue
        self.worker_url = worker_url
        self.task_secret = task_secret

    @staticmethod
    def _payload(job_id: str) -> str:
        return f"pdf-imports/payload/{job_id}.pdf"

    @staticmethod
    def _estado(job_id: str) -> str:
        return f"pdf-imports/status/{job_id}.json"

    @staticmethod
    def _marcador(user_id: str, job_id: str) -> str:
        """Marcador de descubrimiento para listar() -- inmutable, sin
        estado mutable propio (solo el job_id como contenido). Nunca decide
        por sí solo a quién pertenece un job: status/{job_id}.json sigue
        siendo la única fuente de verdad, ver _resolver_estado_del_usuario."""
        return f"pdf-imports/status/by-user/{user_id}/{job_id}"

    def _storage(self):
        from google.cloud import storage
        return storage.Client(project=self.project)

    def _leer_sync(self, job_id: str) -> tuple[dict[str, Any], int]:
        blob = self._storage().bucket(self.bucket_name).blob(self._estado(job_id))
        blob.reload()
        generacion = int(blob.generation)
        datos = json.loads(blob.download_as_text(if_generation_match=generacion))
        return datos, generacion

    def _escribir_sync(self, job_id: str, datos: dict[str, Any], generacion: int | None) -> int:
        blob = self._storage().bucket(self.bucket_name).blob(self._estado(job_id))
        blob.upload_from_string(
            json.dumps(datos, ensure_ascii=False, separators=(",", ":")),
            content_type="application/json",
            if_generation_match=generacion if generacion is not None else 0,
        )
        blob.reload()
        return int(blob.generation)

    def _crear_marcador_sync(self, user_id: str, job_id: str) -> None:
        """Idempotente: si el marcador ya existe, no es un error."""
        from google.api_core.exceptions import PreconditionFailed
        blob = self._storage().bucket(self.bucket_name).blob(self._marcador(user_id, job_id))
        try:
            blob.upload_from_string(job_id, content_type="text/plain", if_generation_match=0)
        except PreconditionFailed:
            pass

    def _borrar_todo_sync(self, job_id: str, user_id: str) -> None:
        """Converge a "no existe ningún artefacto del job" ante cualquier
        falla o resultado incierto durante el alta -- se intenta borrar
        payload, estado y marcador; cada uno tolera no existir (NotFound
        cuenta como éxito) porque una escritura puede haberse persistido en
        el servidor aunque el cliente haya recibido timeout."""
        from google.api_core.exceptions import NotFound
        bucket = self._storage().bucket(self.bucket_name)
        errores = []
        for nombre in (self._payload(job_id), self._estado(job_id), self._marcador(user_id, job_id)):
            try:
                bucket.blob(nombre).delete()
            except NotFound:
                pass
            except Exception as exc:
                errores.append(exc)
        if errores:
            raise LimpiezaPdfJobError(
                f"No se pudieron limpiar {len(errores)} artefactos del job PDF"
            ) from errores[0]

    def _resolver_estado_del_usuario(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        """Nunca confía en el marcador por sí solo: exige que exista un
        estado autoritativo y que pertenezca al usuario antes de exponerlo.
        Un marcador huérfano (sin estado) o mal ubicado (usuario distinto,
        ej. residuo de una limpieza parcial o una colisión de job_id) se
        descarta en silencio para el llamador y se registra sin datos
        sensibles (solo el job_id)."""
        try:
            estado, _ = self._leer_sync(job_id)
        except Exception:
            logger.warning("No pude resolver el estado autoritativo del marcador: job=%s", job_id)
            return None
        if estado.get("user_id") != user_id:
            logger.warning("Marcador inconsistente (usuario distinto al esperado): job=%s", job_id)
            return None
        estado["retryable"] = False
        if estado.get("status") == "failed":
            try:
                self._storage().bucket(self.bucket_name).blob(self._payload(job_id)).reload()
                estado["retryable"] = True
            except Exception:
                pass
        return estado

    async def crear(self, *, job_id: str, user_id: str, actor_email: str,
                    filename: str, consentimiento: bool, contenido: bytes) -> dict[str, Any]:
        """Orden de alta: estado -> payload -> marcador -> tarea. Ante
        cualquier falla o resultado incierto en payload/marcador/tarea, se
        deshace todo (converge a "no existe ningún artefacto del job") antes
        de propagar la excepción -- nunca queda un job encolado y procesable
        pero invisible para listar()."""
        def crear_sync():
            from google.api_core.exceptions import PreconditionFailed
            bucket = self._storage().bucket(self.bucket_name)
            estado = {
                "id": job_id, "user_id": user_id, "actor_email": actor_email,
                "filename": filename, "consentimiento": bool(consentimiento),
                "status": "queued", "attempts": 0, "created_at": _iso(),
                "updated_at": _iso(), "result": None, "error": None, "error_code": None,
                "lease_token": None, "ack": False,
            }
            try:
                self._escribir_sync(job_id, estado, None)
            except PreconditionFailed:
                # Segundo crear() del mismo job_id: el estado ya existe.
                existente, _ = self._leer_sync(job_id)
                if existente.get("user_id") != user_id:
                    raise ColisionDeUsuarioPdfJob(job_id)
                try:
                    self._crear_marcador_sync(user_id, job_id)
                except Exception:
                    logger.exception("No pude reparar el marcador de job=%s", job_id)
                    raise
                return existente, False
            try:
                bucket.blob(self._payload(job_id)).upload_from_string(
                    contenido, content_type="application/pdf", if_generation_match=0)
            except Exception:
                self._borrar_todo_sync(job_id, user_id)
                raise
            try:
                self._crear_marcador_sync(user_id, job_id)
            except Exception:
                self._borrar_todo_sync(job_id, user_id)
                raise
            return estado, True

        estado, creado = await asyncio.to_thread(crear_sync)
        if not creado:
            return estado
        try:
            await asyncio.to_thread(self._encolar_sync, job_id)
        except Exception:
            await asyncio.to_thread(self._borrar_todo_sync, job_id, user_id)
            raise
        return estado

    async def reintentar(self, job_id: str, *, user_id: str) -> dict[str, Any] | None:
        """Reencola un fallo conservando el PDF; es CAS e idempotente."""
        from google.api_core.exceptions import NotFound, PreconditionFailed

        def preparar_sync():
            try:
                estado, generacion = self._leer_sync(job_id)
            except NotFound:
                return None, False
            if estado.get("user_id") != user_id:
                return None, False
            if estado.get("status") != "failed":
                return estado, False
            payload = self._storage().bucket(self.bucket_name).blob(self._payload(job_id))
            try:
                payload.reload()
            except NotFound:
                return estado, False
            estado.update({"status": "queued", "error": None, "updated_at": _iso()})
            try:
                self._escribir_sync(job_id, estado, generacion)
            except PreconditionFailed:
                actual, _ = self._leer_sync(job_id)
                return actual, False
            return estado, True

        estado, debe_encolar = await asyncio.to_thread(preparar_sync)
        if estado is None:
            return None
        if debe_encolar:
            try:
                await asyncio.to_thread(self._encolar_sync, job_id)
            except Exception:
                await asyncio.to_thread(self._marcar_fallo_encolado_sync, job_id)
                raise
        return estado

    async def marcar_visto(self, job_id: str, *, user_id: str) -> bool:
        """Confirma del lado del servidor que el usuario ya vio el
        resultado -- reemplaza a `localStorage` como fuente de verdad (bug
        real, 31-ago-26: Safari en modo standalone/PWA en iPhone no
        persiste `localStorage` de forma confiable entre aperturas
        completas, así que un job exitoso podía reaparecer indefinidamente
        aunque el usuario ya lo hubiera visto). CAS e idempotente; False
        solo si el job no existe o es de otro usuario."""
        from google.api_core.exceptions import NotFound, PreconditionFailed

        def marcar_sync():
            try:
                estado, generacion = self._leer_sync(job_id)
            except NotFound:
                return False
            if estado.get("user_id") != user_id:
                return False
            if estado.get("ack"):
                return True
            estado["ack"] = True
            try:
                self._escribir_sync(job_id, estado, generacion)
            except PreconditionFailed:
                actual, _ = self._leer_sync(job_id)
                return actual.get("user_id") == user_id
            return True

        return await asyncio.to_thread(marcar_sync)

    def _marcar_fallo_encolado_sync(self, job_id: str) -> None:
        estado, generacion = self._leer_sync(job_id)
        if estado.get("status") == "queued":
            estado.update({"status": "failed", "error": "No pude reencolar el trabajo.", "updated_at": _iso()})
            self._escribir_sync(job_id, estado, generacion)

    def _encolar_sync(self, job_id: str) -> None:
        from google.cloud import tasks_v2
        from google.protobuf import duration_pb2

        client = tasks_v2.CloudTasksClient()
        client.create_task(request={
            "parent": client.queue_path(self.project, self.location, self.queue),
            "task": {
                "http_request": {
                    "http_method": tasks_v2.HttpMethod.POST,
                    "url": self.worker_url,
                    "headers": {
                        "Content-Type": "application/json",
                        "X-Task-Secret": self.task_secret,
                    },
                    "body": json.dumps({"job_id": job_id}).encode(),
                },
                "dispatch_deadline": duration_pb2.Duration(seconds=900),
            },
        })

    async def obtener(self, job_id: str, *, user_id: str | None = None) -> dict[str, Any] | None:
        from google.api_core.exceptions import NotFound
        try:
            estado, _ = await asyncio.to_thread(self._leer_sync, job_id)
        except NotFound:
            return None
        if user_id is not None and estado.get("user_id") != user_id:
            return None
        return estado

    async def listar(self, *, user_id: str, limite: int = 20) -> list[dict[str, Any]]:
        """Lista estados recientes del usuario; nunca devuelve payloads.

        Recorre solo los marcadores de este usuario (status/by-user/{user_id}/),
        no todo el bucket -- cada marcador se resuelve contra su estado
        autoritativo (_resolver_estado_del_usuario) y se descarta si no
        pertenece realmente a este usuario. Jobs creados antes de este
        marcador (legacy) no aparecen acá hasta que un backfill o un nuevo
        crear() del mismo job_id los cubra -- ver limitación documentada en
        el runbook, no se implementa backfill productivo en este cambio."""
        def listar_sync():
            prefijo = f"pdf-imports/status/by-user/{user_id}/"
            estados = []
            for marcador in self._storage().list_blobs(self.bucket_name, prefix=prefijo):
                try:
                    job_id = marcador.download_as_text().strip()
                except Exception:
                    logger.warning("No pude leer un marcador de importación PDF")
                    continue
                if not re.fullmatch(r"[0-9a-f]{32}", job_id):
                    logger.warning("Descarté un marcador de importación PDF con identificador inválido")
                    continue
                estado = self._resolver_estado_del_usuario(job_id, user_id)
                if estado is not None:
                    estados.append(estado)
            estados.sort(key=lambda e: e.get("updated_at") or "", reverse=True)
            return estados[:limite]
        return await asyncio.to_thread(listar_sync)

    async def reclamar(self, job_id: str) -> tuple[dict[str, Any], str, bytes] | None:
        from google.api_core.exceptions import NotFound, PreconditionFailed

        def reclamar_sync():
            try:
                estado, generacion = self._leer_sync(job_id)
            except NotFound:
                return None
            actualizado = datetime.fromisoformat(estado["updated_at"])
            lease_vencido = (
                estado.get("status") == "processing"
                and actualizado < _ahora() - timedelta(minutes=20)
            )
            if estado.get("status") != "queued" and not lease_vencido:
                return None
            token = secrets.token_urlsafe(24)
            estado.update({
                "status": "processing", "updated_at": _iso(),
                "attempts": int(estado.get("attempts") or 0) + 1,
                "lease_token": token, "error": None,
            })
            try:
                self._escribir_sync(job_id, estado, generacion)
            except PreconditionFailed:
                return None
            payload = self._storage().bucket(self.bucket_name).blob(self._payload(job_id))
            return estado, token, payload.download_as_bytes()

        return await asyncio.to_thread(reclamar_sync)

    async def completar(self, job_id: str, lease_token: str, resultado: dict[str, Any]) -> bool:
        return await asyncio.to_thread(
            self._terminal_sync, job_id, lease_token, "succeeded", resultado, None, None)

    async def fallar(self, job_id: str, lease_token: str, error: str, *,
                     error_code: str | None = None) -> bool:
        return await asyncio.to_thread(
            self._terminal_sync, job_id, lease_token, "failed", None, error[:500], error_code)

    def _terminal_sync(self, job_id: str, lease_token: str, status: str,
                       resultado: dict[str, Any] | None, error: str | None,
                       error_code: str | None) -> bool:
        from google.api_core.exceptions import NotFound, PreconditionFailed
        try:
            estado, generacion = self._leer_sync(job_id)
        except NotFound:
            return False
        if estado.get("status") in _TERMINALES:
            return True
        if estado.get("status") != "processing" or estado.get("lease_token") != lease_token:
            return False
        estado.update({
            "status": status, "result": resultado, "error": error, "error_code": error_code,
            "updated_at": _iso(), "lease_token": None,
        })
        try:
            self._escribir_sync(job_id, estado, generacion)
        except PreconditionFailed:
            return False
        # En éxito el PDF ya no hace falta. En fallo se conserva para que el
        # usuario pueda reintentar desde otra pestaña sin volver a elegirlo.
        if status == "succeeded":
            self._borrar_sync(job_id, False)
        return True

    def _borrar_sync(self, job_id: str, incluir_estado: bool) -> None:
        from google.api_core.exceptions import NotFound
        bucket = self._storage().bucket(self.bucket_name)
        nombres = [self._payload(job_id)]
        if incluir_estado:
            nombres.append(self._estado(job_id))
        for nombre in nombres:
            try:
                bucket.blob(nombre).delete()
            except NotFound:
                pass
