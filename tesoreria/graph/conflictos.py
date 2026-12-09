"""Resolución de un CONFLICTO desde el panel (NOTES §15c).

Un caso queda en CONFLICTO cuando el agente marcó el Excel y una persona resolvió el ticket antes de que el
agente lo aprobara. Tesorería decide:
- mantener: el pago queda imputado a ese ticket (p. ej. se aprobó a mano). La marca sigue y otro pedido por
  el mismo pago se rechaza como duplicado.
- liberar: el pago no corresponde a ese ticket. Se borra la marca del Excel y de la base local, y el
  movimiento vuelve a quedar libre.

Corre con el mismo bloqueo que el ciclo: nunca toca el Excel mientras un poll lo está usando. Reintentar es
seguro: si la marca ya no está en el Excel, solo se limpia la base local.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from data.excel_io import liberar_marca
from graph.ciclo import corrida_exclusiva, ruta_bloqueo
from graph.nodes import Contexto
from graph.state import Status
from matching.modelos import MedioPago


class Decision(str, Enum):
    MANTENER = "mantener"
    LIBERAR = "liberar"


class ConflictoInvalido(ValueError):
    """El caso no existe o ya no está en CONFLICTO."""


@dataclass
class ResultadoConflicto:
    ticket_id: str
    decision: Decision
    fila_liberada: int | None = None


def resolver_conflicto(ctx: Contexto, ticket_id: str, decision: str, usuario: str | None = None) -> ResultadoConflicto:
    decision = Decision(decision)
    with corrida_exclusiva(ruta_bloqueo(ctx.cfg)):
        caso = ctx.repo.caso(ticket_id)
        if caso is None or caso["estado"] != Status.CONFLICTO.value:
            raise ConflictoInvalido(f"El caso {ticket_id} no está en CONFLICTO.")
        fila = None
        if decision is Decision.LIBERAR:
            if caso.get("medio_pago") == MedioPago.ECHEQ.value:
                ctx.repo.borrar_confirmacion_echeq(ticket_id)
            else:
                fila = liberar_marca(ctx.cfg, ticket_id)
                ctx.repo.borrar_confirmacion(ticket_id)
        ctx.repo.cerrar_caso(ticket_id, resuelto_por="humano", writeback_ok=decision is Decision.MANTENER)
        ctx.repo.auditar(ticket_id, "CONFLICTO_RESUELTO",
                         {"decision": decision.value, "fila_liberada": fila, "usuario": usuario}, caso["thread_id"])
    return ResultadoConflicto(ticket_id, decision, fila)
