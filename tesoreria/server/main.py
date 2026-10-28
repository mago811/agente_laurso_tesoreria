"""Servidor del agente: panel de operación, su API y el scheduler del poll (spec §7-§8 y §11).

Arranque: `python scripts/iniciar_servidor.py` (host y puerto del .env). Por defecto escucha solo en
127.0.0.1; exponerlo en la red interna es una decisión de despliegue (NOTES §8).

Las acciones que modifican algo (corrida manual, resolver un CONFLICTO, chat) exigen `Content-Type:
application/json`: un formulario de otro sitio no puede enviarlo sin una consulta previa CORS, que este
servidor no autoriza (defensa CSRF, también en el modo abierto de desarrollo).
"""
from __future__ import annotations

import html
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from data.excel_io import ExcelError, ExcelNoDisponible
from graph.ciclo import CicloEnCurso
from graph.conflictos import ConflictoInvalido, Decision, resolver_conflicto
from graph.nodes import Contexto
from server import auth, consultas
from server.chat import responder
from server.scheduler import EVENTOS_CICLO, Ejecutor, correr_ahora, crear_scheduler, proxima_corrida

log = logging.getLogger(__name__)

_DASHBOARD = Path(__file__).resolve().parent / "dashboard.html"


class PeticionChat(BaseModel):
    mensaje: str = Field(max_length=500)


class PeticionConflicto(BaseModel):
    decision: Decision


def solo_json(request: Request) -> None:
    if not request.headers.get("content-type", "").lower().startswith("application/json"):
        raise HTTPException(status_code=415, detail="Se espera application/json.")


def _contexto_desde_config() -> tuple[Contexto, object]:
    from ai_agents.extractor import crear_extractor
    from config import cargar_config
    from data.db import Repositorio
    from graph.graph import abrir_checkpointer, construir_grafo, ruta_checkpoints
    from servicedesk.factory import crear_conector

    cfg = cargar_config()
    ctx = Contexto(cfg=cfg, conector=crear_conector(cfg), extractor=crear_extractor(cfg), repo=Repositorio(cfg.db_path))
    return ctx, construir_grafo(ctx, abrir_checkpointer(ruta_checkpoints(cfg.db_path)))


def _html_panel(ctx: Contexto) -> str:
    portal = ctx.cfg.portal_url if ctx.cfg.portal_url.startswith(("https://", "http://")) else ""
    return (_DASHBOARD.read_text(encoding="utf-8")
            .replace("{{PORTAL_URL}}", html.escape(portal or "#", quote=True))
            .replace("{{PORTAL_DISPLAY}}", "inline" if portal else "none")
            .replace("{{TENANT}}", html.escape(ctx.cfg.tenant_nombre)))


def crear_app(ctx: Contexto | None = None, grafo=None, con_scheduler: bool = True) -> FastAPI:
    """Fábrica de la app. Sin argumentos arma todo desde el .env; los tests inyectan el contexto."""
    if ctx is None:
        ctx, grafo = _contexto_desde_config()
    ejecutor = Ejecutor(ctx, grafo)
    sched = crear_scheduler(ctx.cfg, ejecutor) if con_scheduler else None

    @asynccontextmanager
    async def ciclo_de_vida(_app: FastAPI):
        if not auth.gate_activo() and not auth.acceso_abierto():
            log.warning("WF_SSO_SECRET vacío: el panel queda cerrado (solo acceso con DASHBOARD_TOKEN).")
        if sched:
            sched.start()
            log.info("Scheduler activo: próxima corrida %s", proxima_corrida(sched))
        yield
        if sched:
            sched.shutdown(wait=False)

    app = FastAPI(title="Agente de Tesorería", lifespan=ciclo_de_vida, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.ctx, app.state.ejecutor, app.state.scheduler = ctx, ejecutor, sched
    app.include_router(auth.router)

    def estado_ciclo() -> dict:
        ultimo = ctx.repo.ultimo_evento(*EVENTOS_CICLO)
        if ultimo:
            ultimo = {"evento": ultimo["evento"], "ts": ultimo["ts"],
                      "detalle": json.loads(ultimo["detalle_json"]) if ultimo["detalle_json"] else {}}
        return {"ultimo_ciclo": ultimo, "proxima_corrida": proxima_corrida(sched), "en_curso": ejecutor.en_curso}

    @app.get("/", include_in_schema=False)
    def raiz():
        return RedirectResponse("/dashboard", status_code=303)

    @app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
    def dashboard(request: Request):
        if auth.autorizado(request) is None:
            return RedirectResponse("/acceso-denegado", status_code=303)
        return HTMLResponse(_html_panel(ctx), headers={"Cache-Control": "no-store"})

    @app.get("/health")
    def health(deep: int = 0):
        if not deep:
            return {"ok": True}
        try:
            ctx.repo.conteos()
            db = True
        except Exception:
            db = False
        checks = {"db": db, "excel": ctx.cfg.excel_path.exists(), "scheduler": bool(sched and sched.running)}
        return JSONResponse({"ok": all(checks.values()), **checks}, status_code=200 if all(checks.values()) else 503)

    api = APIRouter(prefix="/api", dependencies=[Depends(auth.exigir_sesion)])

    @api.get("/kpis")
    def api_kpis():
        return consultas.kpis(ctx.repo)

    @api.get("/casos")
    def api_casos(vista: str = "todos"):
        try:
            return consultas.casos(ctx.repo, vista)
        except KeyError:
            raise HTTPException(status_code=422, detail="Vista desconocida.") from None

    @api.get("/casos/{ticket_id}")
    def api_caso(ticket_id: str):
        caso = consultas.detalle(ctx.repo, ticket_id)
        if caso is None:
            raise HTTPException(status_code=404, detail="No existe ese caso.")
        return caso

    @api.get("/estado")
    def api_estado():
        return {**estado_ciclo(), "tenant": ctx.cfg.tenant_nombre, "servicedesk": ctx.cfg.servicedesk_kind,
                "extractor": ctx.cfg.extractor_kind, "acceso_abierto": auth.acceso_abierto()}

    @api.post("/ciclo", status_code=202, dependencies=[Depends(solo_json)])
    def api_ciclo():
        if sched is None or not sched.running:
            raise HTTPException(status_code=503, detail="El scheduler no está activo.")
        if ejecutor.en_curso:
            raise HTTPException(status_code=409, detail="Ya hay una corrida en curso.")
        correr_ahora(sched, ejecutor)
        return {"solicitada": True}

    @api.post("/casos/{ticket_id}/conflicto", dependencies=[Depends(solo_json)])
    def api_conflicto(ticket_id: str, peticion: PeticionConflicto, identidad: dict = Depends(auth.exigir_sesion)):
        try:
            r = resolver_conflicto(ctx, ticket_id, peticion.decision, usuario=identidad.get("user"))
        except ConflictoInvalido as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
        except CicloEnCurso:
            raise HTTPException(status_code=409, detail="Hay una corrida del ciclo en curso: reinténtelo en unos minutos.") from None
        except ExcelNoDisponible:
            raise HTTPException(status_code=503, detail="El Excel no está disponible (¿abierto en otra aplicación?).") from None
        except ExcelError as e:
            raise HTTPException(status_code=409, detail=str(e)) from None
        return {"ticket_id": r.ticket_id, "decision": r.decision.value, "fila_liberada": r.fila_liberada}

    app.include_router(api)

    @app.post("/chat", dependencies=[Depends(auth.exigir_sesion), Depends(solo_json)])
    def chat(peticion: PeticionChat):
        return {"respuesta": responder(ctx.repo, peticion.mensaje, estado_ciclo())}

    return app
