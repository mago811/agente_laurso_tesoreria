"""Lecturas del panel sobre la base local: indicadores, vistas de la tabla y detalle de un caso."""
from __future__ import annotations

import json

from data.db import Repositorio
from graph.state import Status

ETIQUETA_ESTADO = {
    Status.TOMADO.value: "en proceso",
    Status.ESPERANDO_COMPROBANTE.value: "esperando comprobante",
    Status.MATCHING.value: "en proceso",
    Status.PENDIENTE.value: "pendiente de actualización",
    Status.ESCALADO.value: "escalado a Tesorería",
    Status.CERRADO.value: "cerrado",
    Status.CONFLICTO.value: "conflicto: revisar la marca",
    Status.ERROR.value: "error técnico (se reintenta)",
}

ETIQUETA_MEDIO = {
    "TRANSFERENCIA": "Transferencia",
    "ECHEQ": "eCheq",
    "CHEQUE_FISICO": "Cheque físico",
    "DESCONOCIDO": "Transferencia / otro",
}

# Pestañas de la tabla del panel → estados que muestran (None = todos).
VISTAS: dict[str, tuple[str, ...] | None] = {
    "todos": None,
    "atencion": (Status.ESCALADO.value, Status.CONFLICTO.value, Status.ERROR.value),
    "en_curso": (Status.TOMADO.value, Status.ESPERANDO_COMPROBANTE.value, Status.MATCHING.value,
                 Status.PENDIENTE.value),
    "cerrados": (Status.CERRADO.value,),
}

# Campos del caso que se envían al panel (sin rutas locales ni JSON crudo).
_CAMPOS_TABLA = ("ticket_id", "ticket_url", "solicitante", "recibido_en", "medio_pago", "estado", "veredicto",
                 "accion", "motivo", "movimiento_fila", "confirmado_en_ticket", "writeback_ok", "resuelto_por",
                 "reintentos", "actualizado_en")


def kpis(repo: Repositorio) -> dict[str, int]:
    c = repo.conteos()
    estado, veredicto, accion, medio = c["estado"], c["veredicto"], c["accion"], c.get("medio", {})
    return {
        "total": sum(estado.values()),
        "aprobados": accion.get("APROBAR", 0),
        "rechazados": accion.get("RECHAZAR", 0),
        "duplicados": veredicto.get("YA_CONFIRMADO", 0),
        "no_figura": veredicto.get("NO_FIGURA", 0),
        "dudosos": veredicto.get("DUDOSO", 0),
        "pendientes": estado.get(Status.PENDIENTE.value, 0),
        "ilegibles": veredicto.get("ILEGIBLE", 0),
        "sin_comprobante": estado.get(Status.ESPERANDO_COMPROBANTE.value, 0),
        "escalados": estado.get(Status.ESCALADO.value, 0),
        "conflictos": estado.get(Status.CONFLICTO.value, 0),
        "errores": estado.get(Status.ERROR.value, 0),
        "echeqs": medio.get("ECHEQ", 0),
        "transferencias": medio.get("TRANSFERENCIA", 0),
    }


def _fila(caso: dict) -> dict:
    fila = {k: caso.get(k) for k in _CAMPOS_TABLA}
    fila["writeback_ok"] = bool(fila["writeback_ok"])
    fila["estado_texto"] = ETIQUETA_ESTADO.get(caso.get("estado"), caso.get("estado"))
    fila["medio_texto"] = ETIQUETA_MEDIO.get(caso.get("medio_pago") or "", "—")
    return fila


def casos(repo: Repositorio, vista: str = "todos") -> list[dict]:
    if vista not in VISTAS:
        raise KeyError(vista)
    return [_fila(c) for c in repo.listar_casos(VISTAS[vista])]


def detalle(repo: Repositorio, ticket_id: str) -> dict | None:
    caso = repo.caso(ticket_id)
    if caso is None:
        return None
    try:
        comprobante = json.loads(caso["comprobante_json"]) if caso.get("comprobante_json") else None
    except ValueError:
        comprobante = None
    eventos = [{"ts": e["ts"], "evento": e["evento"], "detalle": _json(e["detalle_json"])}
               for e in repo.eventos(ticket_id)]
    return {**_fila(caso), "comprobante": comprobante, "eventos": eventos}


def _json(texto: str | None):
    try:
        return json.loads(texto) if texto else None
    except ValueError:
        return texto
