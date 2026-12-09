"""Estado del caso (spec §2). Un caso = un ticket = un hilo del checkpointer.

Solo tipos primitivos (str/int/bool/dict/list): importes como texto, fechas ISO. Así el checkpointer
serializa sin depender de clases propias, y los Decimal nunca pasan por float.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import TypedDict

from cartera.interfaz import EcheqRecibido
from matching.modelos import Comprobante, MedioPago, Movimiento


class Status(str, Enum):
    TOMADO = "TOMADO"
    ESPERANDO_COMPROBANTE = "ESPERANDO_COMPROBANTE"  # sin adjunto válido: se comentó y se espera
    MATCHING = "MATCHING"                            # comprobante extraído, listo para verificar
    PENDIENTE = "PENDIENTE"                          # el Excel aún no cubre el período: re-verifica
    ESCALADO = "ESCALADO"                            # a revisión humana de Tesorería
    CERRADO = "CERRADO"                              # ticket aprobado o rechazado
    CONFLICTO = "CONFLICTO"                          # Excel marcado pero un humano resolvió el ticket: revisar
    ERROR = "ERROR"                                  # fallo técnico: se reintenta en el próximo poll


# Estados en los que el ciclo ya no toca el ticket mientras siga pendiente en la plataforma.
ESTADOS_EN_REPOSO = frozenset({Status.ESCALADO.value, Status.CONFLICTO.value})


class AccionCaso(str, Enum):
    APROBAR = "APROBAR"
    RECHAZAR = "RECHAZAR"
    ESCALAR = "ESCALAR"
    ESPERAR = "ESPERAR"


class CasoState(TypedDict, total=False):
    thread_id: str
    ticket_id: str
    ticket_url: str
    solicitante: str
    ticket_creado_en: str          # ISO; referencia para el tope de días en PENDIENTE
    recibido_en: str               # ISO; cuándo lo tomó el agente
    estado: str
    adjunto_ref: str | None        # ruta local del comprobante descargado
    comprobante: dict | None
    medio_pago: str | None
    veredicto: str | None
    accion: str | None
    motivo: str | None
    detalle: str | None            # explicación técnica del veredicto (auditoría / dashboard, no va al ticket)
    movimiento_match: dict | None
    candidatos_match: list[dict]
    echeq_match: dict | None
    candidatos_echeq: list[dict]
    confirmado_en_ticket: str | None
    writeback_ok: bool
    resuelto_por: str | None       # agente | humano | externo
    reintentos: int                # re-verificaciones en PENDIENTE
    errores_tecnicos: int
    escalar_por_errores: bool      # se alcanzó MAX_ERRORES_TECNICOS: escalar a Tesorería
    error: str | None
    error_en: str | None
    error_sistemico: bool          # fallo del Excel: se reintenta sin contar para el escalado
    aviso_sin_comprobante: bool
    aviso_pendiente: bool
    revalidado: bool               # el write-back ya forzó una re-verificación en esta corrida


def comprobante_a_dict(c: Comprobante) -> dict:
    return {
        "importe": str(c.importe) if c.importe is not None else None,
        "fecha": c.fecha.isoformat() if c.fecha else None,
        "referencia": c.referencia,
        "contraparte": c.contraparte,
        "cbu_cuenta": c.cbu_cuenta,
        "banco": c.banco,
        "medio_pago": c.medio_pago.value,
        "numero_echeq": c.numero_echeq,
        "id_echeq": c.id_echeq,
        "cuit_emisor": c.cuit_emisor,
        "fecha_pago": c.fecha_pago.isoformat() if c.fecha_pago else None,
        "confianza": dict(c.confianza),
    }


def comprobante_de_dict(d: dict) -> Comprobante:
    try:
        medio = MedioPago(d.get("medio_pago") or MedioPago.DESCONOCIDO.value)
    except ValueError:
        medio = MedioPago.DESCONOCIDO
    return Comprobante(
        importe=Decimal(d["importe"]) if d.get("importe") is not None else None,
        fecha=date.fromisoformat(d["fecha"]) if d.get("fecha") else None,
        referencia=d.get("referencia", ""),
        contraparte=d.get("contraparte", ""),
        cbu_cuenta=d.get("cbu_cuenta", ""),
        banco=d.get("banco", ""),
        medio_pago=medio,
        numero_echeq=d.get("numero_echeq", ""),
        id_echeq=d.get("id_echeq", ""),
        cuit_emisor=d.get("cuit_emisor", ""),
        fecha_pago=date.fromisoformat(d["fecha_pago"]) if d.get("fecha_pago") else None,
        confianza=dict(d.get("confianza") or {}),
    )


def movimiento_a_dict(m: Movimiento) -> dict:
    return {"fila": m.fila, "fecha": m.fecha.isoformat(), "importe": str(m.importe), "contraparte": m.contraparte,
            "cbu": m.cbu, "referencia": m.referencia, "control": m.control}


def movimiento_de_dict(d: dict) -> Movimiento:
    return Movimiento(fila=d["fila"], fecha=date.fromisoformat(d["fecha"]), importe=Decimal(d["importe"]),
                      contraparte=d.get("contraparte", ""), cbu=d.get("cbu", ""), referencia=d.get("referencia", ""),
                      control=d.get("control", ""))


def echeq_a_dict(e: EcheqRecibido) -> dict:
    return {
        "id_echeq": e.id_echeq,
        "numero": e.numero,
        "cuit_emisor": e.cuit_emisor,
        "importe": str(e.importe),
        "fecha_emision": e.fecha_emision.isoformat() if e.fecha_emision else None,
        "fecha_pago": e.fecha_pago.isoformat() if e.fecha_pago else None,
        "estado": e.estado,
        "banco": e.banco,
    }


def echeq_de_dict(d: dict) -> EcheqRecibido:
    return EcheqRecibido(
        id_echeq=d.get("id_echeq", ""),
        numero=d["numero"],
        cuit_emisor=d["cuit_emisor"],
        importe=Decimal(d["importe"]),
        fecha_emision=date.fromisoformat(d["fecha_emision"]) if d.get("fecha_emision") else None,
        fecha_pago=date.fromisoformat(d["fecha_pago"]) if d.get("fecha_pago") else None,
        estado=d.get("estado", ""),
        banco=d.get("banco", ""),
    )
