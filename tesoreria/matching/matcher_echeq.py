"""Matching determinista comprobante de eCheq ↔ cartera de recibidos (diseño §5).

100% código local con Decimal: la cartera nunca va al LLM.
Clave fuerte: número de eCheq + CUIT emisor + importe exacto.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from cartera.interfaz import EcheqRecibido
from config import ESTADOS_INVALIDOS_DEFAULT, ESTADOS_RECIBIDO_DEFAULT, Reglas
from data.db import Repositorio
from matching.dias_habiles import sumar_dias_habiles
from matching.matcher import datos_minimos
from matching.modelos import Comprobante, ResultadoMatch, Veredicto
from matching.normalizar import (
    normalizar_cuit,
    normalizar_numero_echeq,
    normalizar_referencia,
    solo_digitos,
)


@dataclass(frozen=True)
class _EvalEcheq:
    echeq: EcheqRecibido
    num_eq: bool
    cuit_eq: bool
    id_eq: bool
    diferencia: Decimal
    imp_exacto: bool

    @property
    def fuerte(self) -> bool:
        return self.num_eq and self.cuit_eq and self.imp_exacto

    @property
    def parcial(self) -> bool:
        return (
            (self.num_eq and self.cuit_eq)
            or (self.num_eq and self.imp_exacto)
            or (self.cuit_eq and self.imp_exacto)
            or self.id_eq
        )


def _evaluar(
    num_comp: str,
    cuit_comp: str,
    id_comp: str,
    imp_comp: Decimal,
    e: EcheqRecibido,
    reglas: Reglas,
) -> _EvalEcheq:
    cuit_e = normalizar_cuit(e.cuit_emisor) or solo_digitos(e.cuit_emisor)
    diferencia = abs(abs(e.importe) - imp_comp)
    return _EvalEcheq(
        echeq=e,
        num_eq=bool(num_comp) and normalizar_numero_echeq(e.numero) == num_comp,
        cuit_eq=bool(cuit_comp) and cuit_e == cuit_comp,
        id_eq=bool(id_comp) and normalizar_referencia(e.id_echeq) == id_comp,
        diferencia=diferencia,
        imp_exacto=diferencia <= reglas.tolerancia_importe,
    )


def _resolver_fuerte(
    e: EcheqRecibido,
    ticket_id: str,
    confirmados_por_clave: dict[str, str],
    estados_recibido: Collection[str],
    estados_invalidos: Collection[str],
) -> ResultadoMatch:
    estado = (e.estado or "").strip().upper()
    if estado in estados_recibido:
        clave = Repositorio.clave_echeq(e.numero, e.cuit_emisor, e.importe)
        previo = confirmados_por_clave.get(clave)
        if previo and previo != str(ticket_id):
            return ResultadoMatch(
                Veredicto.YA_CONFIRMADO,
                echeq=e,
                candidatos_echeq=[e],
                confirmado_en_ticket=previo,
            )
        detalle = (
            "eCheq ya marcado por este mismo ticket (reanudación)."
            if previo == str(ticket_id)
            else ""
        )
        return ResultadoMatch(Veredicto.CONFIRMADO, echeq=e, detalle=detalle)
    if estado in estados_invalidos:
        return ResultadoMatch(
            Veredicto.DUDOSO,
            echeq=e,
            candidatos_echeq=[e],
            detalle=f"El eCheq figura en cartera en estado {estado}: requiere revisión.",
        )
    return ResultadoMatch(
        Veredicto.DUDOSO,
        echeq=e,
        candidatos_echeq=[e],
        detalle=f"Estado de eCheq no reconocido en cartera ({estado or 'vacío'}): requiere revisión.",
    )


def verificar_echeq(
    comprobante: Comprobante,
    echeqs: list[EcheqRecibido],
    reglas: Reglas,
    ticket_id: str,
    *,
    confirmados_por_clave: dict[str, str] | None = None,
    actualizada_hasta: datetime | None = None,
    fecha_ticket: date | None = None,
    estados_recibido: Collection[str] | None = None,
    estados_invalidos: Collection[str] | None = None,
) -> ResultadoMatch:
    faltan = datos_minimos(comprobante, reglas)
    if faltan:
        return ResultadoMatch(
            Veredicto.ILEGIBLE,
            faltan=faltan,
            detalle="Faltan o no son legibles: " + ", ".join(faltan) + ".",
        )

    recibidos = {s.upper() for s in (estados_recibido or ESTADOS_RECIBIDO_DEFAULT)}
    invalidos = {s.upper() for s in (estados_invalidos or ESTADOS_INVALIDOS_DEFAULT)}
    confirmados = confirmados_por_clave or {}

    num_comp = normalizar_numero_echeq(comprobante.numero_echeq)
    cuit_comp = normalizar_cuit(comprobante.cuit_emisor) or solo_digitos(comprobante.cuit_emisor)
    imp_comp = abs(comprobante.importe)
    id_comp = (
        normalizar_referencia(comprobante.id_echeq)
        if comprobante.id_echeq and comprobante.confianza.get("id_echeq", 0.0) >= reglas.confianza_minima
        else ""
    )

    evaluaciones = [_evaluar(num_comp, cuit_comp, id_comp, imp_comp, e, reglas) for e in echeqs]

    fuertes = [ev for ev in evaluaciones if ev.fuerte]
    if len(fuertes) > 1 and id_comp:
        con_id = [ev for ev in fuertes if ev.id_eq]
        if con_id:
            fuertes = con_id
    if len(fuertes) == 1:
        return _resolver_fuerte(fuertes[0].echeq, ticket_id, confirmados, recibidos, invalidos)
    if len(fuertes) > 1:
        return ResultadoMatch(
            Veredicto.DUDOSO,
            candidatos_echeq=[ev.echeq for ev in fuertes],
            detalle=f"{len(fuertes)} eCheqs en cartera coinciden con el comprobante.",
        )

    parciales = sorted((ev for ev in evaluaciones if ev.parcial), key=lambda ev: ev.diferencia)
    if parciales:
        mejor = parciales[0]
        return ResultadoMatch(
            Veredicto.DUDOSO,
            candidatos_echeq=[ev.echeq for ev in parciales],
            diferencia=mejor.diferencia if mejor.diferencia else None,
            detalle="Coincidencia parcial en cartera de eCheqs: revisar número, CUIT o importe.",
        )

    fecha_comp = (
        comprobante.fecha
        if comprobante.fecha and comprobante.confianza.get("fecha", 0.0) >= reglas.confianza_minima
        else None
    )
    fecha_ref = max(d for d in (fecha_comp, fecha_ticket) if d is not None) if (fecha_comp or fecha_ticket) else None
    if fecha_ref is None or actualizada_hasta is None:
        return ResultadoMatch(
            Veredicto.PENDIENTE,
            detalle="Sin fecha de referencia o de actualización de cartera para evaluar frescura.",
        )
    limite = sumar_dias_habiles(fecha_ref, reglas.frescura_echeq_dias_habiles, reglas.feriados)
    if actualizada_hasta.date() >= limite:
        return ResultadoMatch(
            Veredicto.NO_FIGURA,
            detalle=f"Sin coincidencias; la cartera cubre hasta {actualizada_hasta.date().isoformat()} (límite {limite.isoformat()}).",
        )
    return ResultadoMatch(
        Veredicto.PENDIENTE,
        detalle=f"La cartera aún no cubre el período (necesita actualización hasta {limite.isoformat()}).",
    )
