"""Scheduler del poll (spec §8): una corrida por hora en horario laboral, más la corrida manual del panel.

El trabajo es siempre `procesar_cola`: los PENDIENTE siguen en la cola, así que cada corrida los re-verifica
y escala los vencidos, y al final reconcilia los casos abiertos. Una sola corrida a la vez: un flag dentro
del proceso (respuesta inmediata al panel) y el bloqueo de archivo del ciclo entre procesos (p. ej.
`correr_ciclo.py` a mano). Los feriados se saltan. Cada corrida queda en la auditoría para el panel.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from config import Config
from graph.ciclo import CicloEnCurso, ResumenCiclo, procesar_cola
from graph.nodes import Contexto

log = logging.getLogger(__name__)

JOB_POLL = "poll"
JOB_MANUAL = "poll-manual"
EVENTOS_CICLO = ("CICLO", "CICLO_OMITIDO", "CICLO_FALLIDO")


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Ejecutor:
    def __init__(self, ctx: Contexto, app):
        self.ctx = ctx
        self.app = app
        self._candado = threading.Lock()

    @property
    def en_curso(self) -> bool:
        return self._candado.locked()

    def correr(self, origen: str = "programado") -> ResumenCiclo | None:
        if origen == "programado" and self.ctx.hoy() in self.ctx.cfg.reglas.feriados:
            log.info("Feriado: no se corre el poll programado.")
            return None
        if not self._candado.acquire(blocking=False):
            self._omitida(origen)
            return None
        inicio = _ahora()
        try:
            resumen = procesar_cola(self.ctx, self.app, presupuesto_s=self.ctx.cfg.poll_presupuesto_s)
        except CicloEnCurso:
            self._omitida(origen)
            return None
        except Exception as e:  # nunca tumbar el scheduler: queda en la auditoría y se reintenta en la próxima hora
            log.exception("Fallo la corrida del poll (%s)", origen)
            self.ctx.repo.auditar(None, "CICLO_FALLIDO", {"origen": origen, "inicio": inicio,
                                                          "error": f"{type(e).__name__}: {e}"[:500]})
            return None
        finally:
            self._candado.release()
        detalle = {k: v for k, v in vars(resumen).items() if k != "por_estado"}
        self.ctx.repo.auditar(None, "CICLO", {"origen": origen, "inicio": inicio, "fin": _ahora(), **detalle,
                                              "por_estado": dict(resumen.por_estado)})
        return resumen

    def _omitida(self, origen: str) -> None:
        log.warning("Corrida %s omitida: ya hay otra en curso.", origen)
        self.ctx.repo.auditar(None, "CICLO_OMITIDO", {"origen": origen, "motivo": "otra corrida en curso"})


def crear_scheduler(cfg: Config, ejecutor: Ejecutor) -> BackgroundScheduler:
    zona = ZoneInfo(cfg.zona_horaria)
    sched = BackgroundScheduler(timezone=zona,
                                job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 600})
    sched.add_job(ejecutor.correr, CronTrigger(day_of_week=cfg.poll_dias, hour=cfg.poll_horas,
                                               minute=cfg.poll_minuto, timezone=zona),
                  id=JOB_POLL, kwargs={"origen": "programado"})
    return sched


def correr_ahora(sched: BackgroundScheduler, ejecutor: Ejecutor) -> None:
    """Corrida manual (botón del panel) en un hilo del scheduler, sin mover la programación horaria."""
    sched.add_job(ejecutor.correr, id=JOB_MANUAL, kwargs={"origen": "manual"}, replace_existing=True)


def proxima_corrida(sched: BackgroundScheduler | None) -> str | None:
    job = sched.get_job(JOB_POLL) if sched else None
    siguiente = getattr(job, "next_run_time", None)  # un job sin arrancar el scheduler aún no la tiene
    return siguiente.isoformat(timespec="minutes") if siguiente else None
