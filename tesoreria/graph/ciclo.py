"""Una corrida del poll: procesa la cola del service desk y reconcilia los casos abiertos.

La llama el scheduler (Fase 6) cada hora y `scripts/correr_ciclo.py` a mano. Un bloqueo de archivo en
`runtime/` garantiza una sola corrida a la vez en la máquina (dos corridas podrían marcar la misma fila
del Excel para tickets distintos). Con `presupuesto_s` deja de tomar tickets al agotarse el tiempo; los
que quedan siguen en la cola para la próxima corrida (L14).
"""
from __future__ import annotations

import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from graph.graph import config_hilo
from graph.nodes import Contexto
from graph.state import ESTADOS_EN_REPOSO, Status
from servicedesk.motivos import motivo_reabierto_ya_aprobado

log = logging.getLogger(__name__)

# Casos que el agente considera vivos; si su ticket ya no está pendiente, lo resolvió alguien más.
_ESTADOS_A_RECONCILIAR = (Status.TOMADO, Status.ESPERANDO_COMPROBANTE, Status.MATCHING, Status.PENDIENTE,
                          Status.ESCALADO, Status.ERROR)


class CicloEnCurso(RuntimeError):
    """Ya hay otra corrida del poll en esta máquina."""


@dataclass
class ResumenCiclo:
    tickets: int = 0
    procesados: int = 0
    omitidos: int = 0
    reabiertos: int = 0
    errores: int = 0
    reconciliados: int = 0
    interrumpido: bool = False
    por_estado: Counter = field(default_factory=Counter)


@contextmanager
def corrida_exclusiva(ruta: Path) -> Iterator[None]:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            raise CicloEnCurso("Ya hay una corrida del ciclo en curso.") from e
        try:
            yield
        finally:
            f.seek(0)
            if os.name == "nt":
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def ruta_bloqueo(cfg) -> Path:
    """Archivo de bloqueo compartido por el ciclo y las acciones del panel que tocan el Excel."""
    return cfg.runtime_dir / "ciclo.lock"


def hilo(ticket_id: str, ronda: int = 0) -> str:
    return f"tesoreria:{ticket_id}" + (f"#r{ronda}" if ronda else "")


def ronda_de(ticket_id: str, thread_id: str) -> int:
    sufijo = thread_id.removeprefix(hilo(ticket_id))
    return int(sufijo[2:]) if sufijo.startswith("#r") else 0


def procesar_cola(ctx: Contexto, app, presupuesto_s: float | None = None,
                  reloj: Callable[[], float] = time.monotonic) -> ResumenCiclo:
    with corrida_exclusiva(ruta_bloqueo(ctx.cfg)):
        return _procesar(ctx, app, presupuesto_s, reloj)


def _procesar(ctx: Contexto, app, presupuesto_s: float | None, reloj: Callable[[], float]) -> ResumenCiclo:
    resumen = ResumenCiclo()
    inicio = reloj()
    tickets = sorted(ctx.conector.listar_pedidos_nuevos(), key=lambda t: t.creado_en)
    resumen.tickets = len(tickets)

    for ticket in tickets:
        if presupuesto_s is not None and reloj() - inicio > presupuesto_s:
            resumen.interrumpido = True
            log.warning("Presupuesto de tiempo agotado: quedan tickets para la próxima corrida.")
            break
        try:
            estado_final = _procesar_ticket(ctx, app, ticket, resumen)
        except Exception as e:  # los nodos ya atrapan sus errores; esto es la última red
            log.exception("Fallo inesperado procesando el ticket %s", ticket.id)
            ctx.repo.auditar(ticket.id, "ERROR", {"error": f"{type(e).__name__}: {e}"[:500], "etapa": "ciclo"})
            resumen.errores += 1
            continue
        if estado_final is None:
            continue
        resumen.procesados += 1
        resumen.por_estado[estado_final] += 1
        if estado_final == Status.ERROR.value:
            resumen.errores += 1

    resumen.reconciliados = reconciliar(ctx, {t.id for t in tickets})
    log.info("Ciclo terminado: %s", resumen)
    return resumen


def _procesar_ticket(ctx: Contexto, app, ticket, resumen: ResumenCiclo) -> str | None:
    """Procesa un ticket de la cola. Devuelve su estado final, o None si no se invocó el grafo."""
    caso = ctx.repo.caso(ticket.id)
    thread_id = caso["thread_id"] if caso else hilo(ticket.id)
    if caso and caso["estado"] in ESTADOS_EN_REPOSO:
        resumen.omitidos += 1
        return None
    if caso and caso["estado"] == Status.CERRADO.value:
        if caso["writeback_ok"] and caso["resuelto_por"] == "agente":
            # Ya aprobado por el agente y con el movimiento marcado: no se re-aprueba ni se imputa otro
            # comprobante contra la misma fila. Lo decide Tesorería.
            ctx.conector.comentar(ticket.id, motivo_reabierto_ya_aprobado())
            ctx.repo.actualizar_estado(ticket.id, Status.ESCALADO.value)
            ctx.repo.auditar(ticket.id, "REABIERTO_YA_APROBADO", {"hilo": thread_id}, thread_id)
            resumen.omitidos += 1
            return None
        anterior, thread_id = thread_id, hilo(ticket.id, ronda_de(ticket.id, thread_id) + 1)
        ctx.repo.auditar(ticket.id, "REABIERTO", {"hilo_anterior": anterior}, thread_id)
        resumen.reabiertos += 1

    entrada = {"thread_id": thread_id, "ticket_id": ticket.id, "ticket_url": ticket.url,
               "solicitante": ticket.solicitante, "ticket_creado_en": ticket.creado_en.isoformat(),
               "revalidado": False}
    final = app.invoke(entrada, config_hilo(thread_id))
    return final.get("estado")


def reconciliar(ctx: Contexto, pendientes_listados: set[str]) -> int:
    """Cierra los casos cuyo ticket ya no está pendiente (resuelto por una persona o fuera del ciclo).

    Si el agente llegó a marcar el Excel pero no aprobó, el caso pasa a CONFLICTO en vez de cerrarse.
    Los CONFLICTO no se tocan: quedan visibles hasta que Tesorería revise la marca.
    """
    cerrados = 0
    for caso in ctx.repo.casos_en_estados([s.value for s in _ESTADOS_A_RECONCILIAR]):
        if caso["ticket_id"] in pendientes_listados:
            continue
        try:
            ticket = ctx.conector.obtener_ticket(caso["ticket_id"])
            if ticket is None or ticket.estado in ctx.conector.estados_pendientes:
                continue  # ilegible ahora o todavía pendiente: se revisa en la próxima corrida
            marca_huerfana = bool(caso["writeback_ok"]) and caso["resuelto_por"] != "agente"
            nuevo = Status.CONFLICTO if marca_huerfana else Status.CERRADO
            ctx.repo.actualizar_estado(caso["ticket_id"], nuevo.value)
            ctx.repo.auditar(caso["ticket_id"], "CONFLICTO" if marca_huerfana else "RESUELTO_FUERA",
                             {"estado_previo": caso["estado"], "estado_ticket": ticket.estado}, caso["thread_id"])
            cerrados += 1
        except Exception:
            log.exception("No se pudo reconciliar el caso %s", caso["ticket_id"])
    return cerrados
