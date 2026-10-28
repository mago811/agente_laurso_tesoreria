"""Routers del grafo: punto de entrada condicional (L8) y veredicto → acción.

El "resume" de un caso es el siguiente poll: el router de entrada mira el estado persistido del hilo
y decide por dónde re-entra (nuevo / sin comprobante → tomar; pendiente o error con comprobante →
re-verificar; escalado, cerrado o en conflicto → no se toca).
"""
from __future__ import annotations

from collections.abc import Callable

from langgraph.graph import END

from graph.state import AccionCaso, CasoState, Status

_POR_ACCION = {
    AccionCaso.APROBAR.value: "write_back",
    AccionCaso.RECHAZAR.value: "rechazar",
    AccionCaso.ESCALAR.value: "escalar",
    AccionCaso.ESPERAR.value: "esperar",
}


def entrada(s: CasoState) -> str:
    estado = s.get("estado")
    if estado in (None, Status.TOMADO.value, Status.ESPERANDO_COMPROBANTE.value):
        return "tomar_pedido"
    if estado in (Status.MATCHING.value, Status.PENDIENTE.value):
        return "verificar"
    if estado == Status.ERROR.value:
        return "verificar" if s.get("comprobante") else "tomar_pedido"
    return END


def o_error(siguiente: Callable[[CasoState], str]) -> Callable[[CasoState], str]:
    def router(s: CasoState) -> str:
        return "registrar_error" if s.get("error") else siguiente(s)

    return router


def fin(s: CasoState) -> str:
    return END


def tras_tomar(s: CasoState) -> str:
    if s.get("estado") == Status.CERRADO.value:
        return END
    return "extraer" if s.get("adjunto_ref") else "pedir_comprobante"


def tras_extraer(s: CasoState) -> str:
    return "verificar"


def tras_verificar(s: CasoState) -> str:
    return _POR_ACCION[s["accion"]]


def tras_write_back(s: CasoState) -> str:
    if s.get("estado") == Status.CERRADO.value:
        return END
    return "aprobar" if s.get("writeback_ok") else "verificar"


def tras_error(s: CasoState) -> str:
    return "escalar" if s.get("escalar_por_errores") else END
