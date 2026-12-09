"""Nodos del grafo (spec §5). Cada nodo recibe el estado del caso y devuelve solo los campos que cambia.

Idempotencia (L13/L14):
- CONFIRMADO marca el movimiento en el Excel ANTES de aprobar el ticket. Si se corta entre la marca y la
  transición, la siguiente corrida re-verifica, encuentra la fila marcada por este mismo ticket y aprueba
  sin volver a marcar.
- Toda transición lleva candado optimista: si una persona ya resolvió el ticket, el agente no lo pisa.
- Comentarios de espera (sin comprobante, pendiente) se dejan una sola vez por caso.

Un fallo técnico en cualquier nodo no rompe el ciclo: deja el caso en ERROR para el próximo poll y,
tras `MAX_ERRORES_TECNICOS` fallos, lo escala a Tesorería. Los fallos del Excel (bloqueado, sin sincronizar,
estructura inválida) son del sistema, no del ticket: se reintentan sin contar para el escalado.

Dedup de respaldo: antes de verificar se reponen en memoria las marcas que constan en la base local pero
faltan en el Excel (marca borrada o pisada), así un pago confirmado nunca se vuelve a aprobar.

Si el Excel quedó marcado y el ticket termina sin que el agente lo apruebe (lo resolvió una persona), el caso
queda en CONFLICTO para que Tesorería decida si la marca se mantiene.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ai_agents.extractor import ExtractorComprobante
from cartera.factory import crear_cartera
from cartera.interfaz import CarteraEcheqs, CarteraNoDisponible
from config import Config
from data.db import Repositorio
from data.excel_io import (
    ExcelEstructuraInvalida,
    ExcelNoDisponible,
    FilaNoEncontrada,
    FilaYaMarcada,
    leer_movimientos,
    marcar_confirmado,
)
from graph.state import (
    AccionCaso,
    CasoState,
    Status,
    comprobante_a_dict,
    comprobante_de_dict,
    echeq_a_dict,
    echeq_de_dict,
    movimiento_a_dict,
    movimiento_de_dict,
)
from matching.dedup import aplicar_confirmaciones_registradas, ticket_de_marca
from matching.dias_habiles import distancia_habil
from matching.matcher import verificar as verificar_comprobante
from matching.matcher_echeq import verificar_echeq
from matching.modelos import MedioPago, ResultadoMatch, Veredicto
from servicedesk.connector import Accion, ServiceDeskConnector, Ticket
from servicedesk.motivos import (
    motivo_cheque_fisico,
    motivo_error_tecnico,
    motivo_imputado_en_revision,
    motivo_pendiente_vencido,
    motivo_sin_comprobante,
    redactar_motivo,
)

log = logging.getLogger(__name__)

MAX_ERRORES_TECNICOS = 5
_ERRORES_DE_SISTEMA = (ExcelNoDisponible, ExcelEstructuraInvalida, CarteraNoDisponible)

ACCION_POR_VEREDICTO = {
    Veredicto.CONFIRMADO: AccionCaso.APROBAR,
    Veredicto.NO_FIGURA: AccionCaso.RECHAZAR,
    Veredicto.YA_CONFIRMADO: AccionCaso.RECHAZAR,
    Veredicto.ILEGIBLE: AccionCaso.RECHAZAR,  # [VERIFICAR] NOTES §11b: ¿rechazar o pedir reenvío?
    Veredicto.DUDOSO: AccionCaso.ESCALAR,
    Veredicto.PENDIENTE: AccionCaso.ESPERAR,
}


@dataclass
class Contexto:
    """Dependencias de los nodos. `hoy` es inyectable para los tests."""

    cfg: Config
    conector: ServiceDeskConnector
    extractor: ExtractorComprobante
    repo: Repositorio
    cartera: CarteraEcheqs | None = None
    hoy: Callable[[], date] = field(default=date.today)

    @property
    def carpeta_comprobantes(self) -> Path:
        return self.cfg.runtime_dir / "comprobantes"


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def crear_nodos(ctx: Contexto) -> dict[str, Callable[[CasoState], dict]]:
    pendientes = ctx.conector.estados_pendientes

    def auditar(s: CasoState, evento: str, detalle: dict | None = None) -> None:
        ctx.repo.auditar(s["ticket_id"], evento, detalle, s.get("thread_id"))

    def ticket_actual(s: CasoState) -> Ticket:
        # Un ticket que no se puede leer es un fallo técnico (reintento), nunca "resuelto por una persona".
        t = ctx.conector.obtener_ticket(s["ticket_id"])
        if t is None:
            raise LookupError(f"El service desk no devolvió el ticket {s['ticket_id']}.")
        return t

    def resuelto_por_humano(s: CasoState, etapa: str) -> dict:
        auditar(s, "RESUELTO_POR_HUMANO", {"etapa": etapa})
        return {"estado": Status.CERRADO.value, "resuelto_por": "humano"}

    def conflicto(s: CasoState, etapa: str) -> dict:
        auditar(s, "CONFLICTO", {"etapa": etapa, "fila": (s.get("movimiento_match") or {}).get("fila")})
        return {"estado": Status.CONFLICTO.value, "resuelto_por": "humano",
                "detalle": "El Excel quedó marcado, pero una persona resolvió el ticket: revisar la marca."}

    def marcado_por_este_caso(s: CasoState) -> bool:
        if s.get("medio_pago") == MedioPago.ECHEQ.value:
            return bool(s.get("writeback_ok"))
        control = (s.get("movimiento_match") or {}).get("control", "")
        return bool(s.get("writeback_ok")) or ticket_de_marca(control) == s["ticket_id"]

    def tomar_pedido(s: CasoState) -> dict:
        ticket = ticket_actual(s)
        if ticket.estado not in pendientes:
            return resuelto_por_humano(s, "al tomar el pedido")
        cambios: dict = {"estado": Status.TOMADO.value}
        if not s.get("recibido_en"):
            cambios["recibido_en"] = _ahora()
            auditar(s, "TOMADO", {"solicitante": s.get("solicitante")})
        ruta = ctx.conector.descargar_comprobante(ticket, ctx.carpeta_comprobantes)
        cambios["adjunto_ref"] = str(ruta) if ruta else None
        return cambios

    def pedir_comprobante(s: CasoState) -> dict:
        motivo = motivo_sin_comprobante()
        if not s.get("aviso_sin_comprobante"):
            ctx.conector.comentar(s["ticket_id"], motivo)
            auditar(s, "COMENTARIO", {"tipo": "sin_comprobante"})
        return {"estado": Status.ESPERANDO_COMPROBANTE.value, "accion": AccionCaso.ESPERAR.value, "motivo": motivo,
                "aviso_sin_comprobante": True, "errores_tecnicos": 0}

    def extraer(s: CasoState) -> dict:
        comprobante = ctx.extractor.extraer(Path(s["adjunto_ref"]))
        auditar(s, "EXTRAIDO", {"confianza": comprobante.confianza, "medio_pago": comprobante.medio_pago.value})
        return {
            "comprobante": comprobante_a_dict(comprobante),
            "medio_pago": comprobante.medio_pago.value,
            "estado": Status.MATCHING.value,
        }

    def verificar(s: CasoState) -> dict:
        comprobante = comprobante_de_dict(s["comprobante"])
        creado = datetime.fromisoformat(s["ticket_creado_en"]).date()
        if comprobante.medio_pago is MedioPago.ECHEQ:
            cartera = ctx.cartera or crear_cartera(ctx.cfg)
            echeqs = cartera.listar_recibidos()
            actualizacion = cartera.actualizada_hasta()
            r = verificar_echeq(
                comprobante, echeqs, ctx.cfg.reglas, s["ticket_id"],
                confirmados_por_clave=ctx.repo.confirmaciones_echeq(),
                actualizada_hasta=actualizacion,
                fecha_ticket=creado,
                estados_recibido=ctx.cfg.cartera_estados_recibido,
                estados_invalidos=ctx.cfg.cartera_estados_invalidos,
            )
            cobertura = actualizacion.date() if actualizacion else None
            accion = ACCION_POR_VEREDICTO[r.veredicto]
            motivo = redactar_motivo(r, comprobante, cobertura_hasta=cobertura)
        elif comprobante.medio_pago is MedioPago.CHEQUE_FISICO:
            if comprobante.importe is None or comprobante.confianza.get("importe", 0.0) < ctx.cfg.reglas.confianza_minima:
                r = ResultadoMatch(Veredicto.ILEGIBLE, faltan=["importe"], detalle="Cheque físico sin importe legible.")
                accion = AccionCaso.RECHAZAR
                motivo = redactar_motivo(r, comprobante)
            else:
                r = ResultadoMatch(Veredicto.DUDOSO, detalle="Cheque en papel extraído por OCR: requiere revisión manual.")
                accion = AccionCaso.ESCALAR
                motivo = motivo_cheque_fisico(comprobante)
        else:
            # Siempre fresco: ve las marcas de la corrida en curso. Más las confirmaciones de la base local.
            movimientos, repuestas = aplicar_confirmaciones_registradas(leer_movimientos(ctx.cfg), ctx.repo.confirmaciones())
            r = verificar_comprobante(comprobante, movimientos, ctx.cfg.reglas, s["ticket_id"], creado)
            cobertura = max((m.fecha for m in movimientos), default=None)
            accion = ACCION_POR_VEREDICTO[r.veredicto]
            motivo = redactar_motivo(r, comprobante, cobertura_hasta=cobertura)
            filas_resultado = {m.fila for m in [r.movimiento, *r.candidatos] if m}
            if repuestas & filas_resultado:
                auditar(s, "MARCA_AUSENTE_EN_EXCEL", {"filas": sorted(repuestas & filas_resultado)})

        if r.veredicto is Veredicto.YA_CONFIRMADO and r.confirmado_en_ticket:
            previo = ctx.repo.caso(r.confirmado_en_ticket)
            if previo and previo["estado"] == Status.CONFLICTO.value:
                accion, motivo = AccionCaso.ESCALAR, motivo_imputado_en_revision()
        reintentos = s.get("reintentos", 0) + (1 if s.get("estado") == Status.PENDIENTE.value else 0)
        if r.veredicto is Veredicto.PENDIENTE:
            dias = distancia_habil(creado, ctx.hoy(), ctx.cfg.reglas.feriados)
            if dias > ctx.cfg.reglas.dias_pendiente_max:
                accion, motivo = AccionCaso.ESCALAR, motivo_pendiente_vencido(dias)
        auditar(s, "VEREDICTO", {
            "veredicto": r.veredicto.value, "accion": accion.value, "detalle": r.detalle,
            "medio_pago": comprobante.medio_pago.value,
            "fila": r.movimiento.fila if r.movimiento else None,
            "candidatos": [m.fila for m in r.candidatos],
            "echeq": r.echeq.numero if r.echeq else None,
            "candidatos_echeq": [e.numero for e in r.candidatos_echeq],
            "diferencia": str(r.diferencia) if r.diferencia is not None else None,
        })
        return {
            "medio_pago": comprobante.medio_pago.value,
            "veredicto": r.veredicto.value,
            "accion": accion.value,
            "motivo": motivo,
            "detalle": r.detalle,
            "movimiento_match": movimiento_a_dict(r.movimiento) if r.movimiento else None,
            "candidatos_match": [movimiento_a_dict(m) for m in r.candidatos],
            "echeq_match": echeq_a_dict(r.echeq) if r.echeq else None,
            "candidatos_echeq": [echeq_a_dict(e) for e in r.candidatos_echeq],
            "confirmado_en_ticket": r.confirmado_en_ticket,
            "reintentos": reintentos,
        }

    def write_back(s: CasoState) -> dict:
        if ticket_actual(s).estado not in pendientes:
            if marcado_por_este_caso(s):  # marcado en una corrida anterior que no llegó a aprobar
                return conflicto(s, "antes de aprobar")
            return resuelto_por_humano(s, "antes de marcar")
        if s.get("medio_pago") == MedioPago.ECHEQ.value:
            echeq = echeq_de_dict(s["echeq_match"])
            previo = ctx.repo.registrar_confirmacion_echeq(s["ticket_id"], echeq)
            if previo is not None:
                if s.get("revalidado"):
                    raise RuntimeError(f"El eCheq {echeq.numero} ya fue confirmado en #{previo}.")
                auditar(s, "REVALIDAR", {"motivo": f"eCheq ya confirmado en #{previo}"})
                return {"writeback_ok": False, "revalidado": True}
            auditar(s, "WRITEBACK_ECHEQ", {"numero": echeq.numero, "cuit_emisor": echeq.cuit_emisor})
            return {"writeback_ok": True}
        movimiento = movimiento_de_dict(s["movimiento_match"])
        try:
            marcado = marcar_confirmado(ctx.cfg, movimiento, s["ticket_id"], ctx.hoy())
        except (FilaYaMarcada, FilaNoEncontrada) as e:
            if s.get("revalidado"):
                raise
            auditar(s, "REVALIDAR", {"motivo": str(e)})
            return {"writeback_ok": False, "revalidado": True}
        ctx.repo.registrar_confirmacion(s["ticket_id"], marcado)
        auditar(s, "WRITEBACK", {"fila": marcado.fila, "marca": marcado.control})
        return {"writeback_ok": True, "movimiento_match": movimiento_a_dict(marcado)}

    def aprobar(s: CasoState) -> dict:
        if not ctx.conector.transicionar(s["ticket_id"], Accion.APROBAR, s["motivo"], pendientes):
            return conflicto(s, "al aprobar")
        auditar(s, "TRANSICION", {"accion": Accion.APROBAR.value})
        return {"estado": Status.CERRADO.value, "resuelto_por": "agente"}

    def rechazar(s: CasoState) -> dict:
        if not ctx.conector.transicionar(s["ticket_id"], Accion.RECHAZAR, s["motivo"], pendientes):
            return resuelto_por_humano(s, "al rechazar")
        auditar(s, "TRANSICION", {"accion": Accion.RECHAZAR.value, "veredicto": s.get("veredicto")})
        return {"estado": Status.CERRADO.value, "resuelto_por": "agente"}

    def escalar(s: CasoState) -> dict:
        ctx.conector.comentar(s["ticket_id"], s["motivo"])
        auditar(s, "ESCALADO", {"veredicto": s.get("veredicto")})
        return {"estado": Status.ESCALADO.value}

    def esperar(s: CasoState) -> dict:
        if not s.get("aviso_pendiente"):
            ctx.conector.comentar(s["ticket_id"], s["motivo"])
            auditar(s, "COMENTARIO", {"tipo": "pendiente"})
        return {"estado": Status.PENDIENTE.value, "aviso_pendiente": True, "errores_tecnicos": 0}

    def registrar_error(s: CasoState) -> dict:
        n = s.get("errores_tecnicos", 0) + (0 if s.get("error_sistemico") else 1)
        auditar(s, "ERROR", {"error": s.get("error"), "etapa": s.get("error_en"), "intento": n,
                             "sistemico": bool(s.get("error_sistemico"))})
        escalar_ya = n >= MAX_ERRORES_TECNICOS and s.get("error_en") != "escalar"
        cambios: dict = {"estado": Status.ERROR.value, "errores_tecnicos": n, "escalar_por_errores": escalar_ya}
        if escalar_ya:
            cambios |= {"accion": AccionCaso.ESCALAR.value, "motivo": motivo_error_tecnico()}
        return cambios

    nodos = {
        "tomar_pedido": tomar_pedido,
        "pedir_comprobante": pedir_comprobante,
        "extraer": extraer,
        "verificar": verificar,
        "write_back": write_back,
        "aprobar": aprobar,
        "rechazar": rechazar,
        "escalar": escalar,
        "esperar": esperar,
    }
    envueltos = {nombre: _protegido(ctx, nombre, fn) for nombre, fn in nodos.items()}
    envueltos["registrar_error"] = _espejado(ctx, registrar_error)
    return envueltos


def _espejado(ctx: Contexto, fn: Callable[[CasoState], dict]) -> Callable[[CasoState], dict]:
    def ejecutar(s: CasoState) -> dict:
        cambios = fn(s)
        ctx.repo.guardar_caso({**s, **cambios})
        return cambios

    return ejecutar


def _protegido(ctx: Contexto, nombre: str, fn: Callable[[CasoState], dict]) -> Callable[[CasoState], dict]:
    """Convierte cualquier excepción en `error` (lo enruta `registrar_error`) y espeja el caso en la DB."""

    def ejecutar(s: CasoState) -> dict:
        try:
            cambios = fn(s)
            cambios.setdefault("error", None)
            cambios.setdefault("error_en", None)
            cambios.setdefault("error_sistemico", False)
        except Exception as e:
            log.exception("Fallo en el nodo %s (ticket %s)", nombre, s.get("ticket_id"))
            cambios = {"error": f"{type(e).__name__}: {e}"[:500], "error_en": nombre,
                       "error_sistemico": isinstance(e, _ERRORES_DE_SISTEMA)}
        ctx.repo.guardar_caso({**s, **cambios})
        return cambios

    return ejecutar
