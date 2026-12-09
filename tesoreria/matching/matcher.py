"""Matching determinista comprobante ↔ movimientos del Excel (spec §6).

100% código local con Decimal: el Excel nunca va al LLM. Orden:
datos mínimos → coincidencias fuertes (con dedup por marca) → parciales → guardrail de frescura.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from config import Reglas
from matching.dedup import separar_por_marca, ticket_de_marca
from matching.dias_habiles import distancia_habil, sumar_dias_habiles
from matching.modelos import Comprobante, MedioPago, Movimiento, ResultadoMatch, Veredicto
from matching.normalizar import comparten_cuit, contraparte_coincide, cuenta_coincide, referencia_coincide

_CAMPOS_OPCIONALES = ("fecha", "referencia", "contraparte", "cbu_cuenta", "banco")


def _confiable(c: Comprobante, campo: str, reglas: Reglas) -> bool:
    return bool(getattr(c, campo)) and c.confianza.get(campo, 0.0) >= reglas.confianza_minima


def datos_minimos(c: Comprobante, reglas: Reglas) -> list[str]:
    """Campos mínimos que faltan (spec §3 / diseño eCheqs): dependen del medio de pago."""
    faltan = []
    if c.importe is None or not _confiable(c, "importe", reglas):
        faltan.append("importe")
    if c.medio_pago is MedioPago.ECHEQ:
        if not _confiable(c, "numero_echeq", reglas):
            faltan.append("numero_echeq")
        if not _confiable(c, "cuit_emisor", reglas):
            faltan.append("cuit_emisor")
        return faltan
    if not (_confiable(c, "cbu_cuenta", reglas) or _confiable(c, "contraparte", reglas)):
        faltan.append("cbu_cuenta o contraparte")
    return faltan


def _solo_campos_confiables(c: Comprobante, reglas: Reglas) -> Comprobante:
    vacios = {campo: (None if campo == "fecha" else "") for campo in _CAMPOS_OPCIONALES if not _confiable(c, campo, reglas)}
    return replace(c, **vacios)


@dataclass(frozen=True)
class _Evaluacion:
    mov: Movimiento
    diferencia: Decimal
    exacto: bool
    cercano: bool
    identidad: bool
    referencia: bool
    en_ventana: bool

    @property
    def fuerte(self) -> bool:
        return self.exacto and self.identidad and (self.referencia or self.en_ventana)

    @property
    def parcial(self) -> bool:
        return (
            (self.exacto and (self.identidad or self.referencia))
            or (self.cercano and self.identidad and (self.referencia or self.en_ventana))
        )


def _importe_comparable(m: Movimiento, signo: str) -> Decimal | None:
    if signo == "creditos" and m.importe < 0:
        return None
    if signo == "debitos" and m.importe > 0:
        return None
    return abs(m.importe)


def _evaluar(c: Comprobante, m: Movimiento, reglas: Reglas) -> _Evaluacion | None:
    importe_mov = _importe_comparable(m, reglas.signo)
    if importe_mov is None:
        return None
    importe_comp = abs(c.importe)
    diferencia = abs(importe_mov - importe_comp)
    exacto = diferencia <= reglas.tolerancia_importe
    cercano = not exacto and diferencia <= importe_comp * reglas.diferencia_dudoso_pct / 100
    identidad = (
        cuenta_coincide(c.cbu_cuenta, m.cbu)
        or contraparte_coincide(c.contraparte, m.contraparte)
        or comparten_cuit(c.cbu_cuenta, f"{m.contraparte} {m.cbu}")
    )
    en_ventana = c.fecha is not None and distancia_habil(c.fecha, m.fecha, reglas.feriados) <= reglas.ventana_dias_habiles
    return _Evaluacion(
        mov=m,
        diferencia=diferencia,
        exacto=exacto,
        cercano=cercano,
        identidad=identidad,
        referencia=referencia_coincide(c.referencia, m.referencia),
        en_ventana=en_ventana,
    )


def _resolver_fuertes(fuertes: list[Movimiento], ticket_id: str) -> ResultadoMatch:
    propios, libres, ajenos = separar_por_marca(fuertes, ticket_id)
    if propios:
        return ResultadoMatch(Veredicto.CONFIRMADO, movimiento=propios[0],
                              detalle="Movimiento ya marcado por este mismo ticket (reanudación).")
    if len(libres) == 1 and not ajenos:
        return ResultadoMatch(Veredicto.CONFIRMADO, movimiento=libres[0])
    if not libres:
        previo = ajenos[0]
        return ResultadoMatch(Veredicto.YA_CONFIRMADO, movimiento=previo, candidatos=ajenos,
                              confirmado_en_ticket=ticket_de_marca(previo.control))
    return ResultadoMatch(Veredicto.DUDOSO, candidatos=libres + ajenos,
                          detalle=f"{len(libres)} movimientos libres y {len(ajenos)} ya marcados coinciden con el comprobante.")


def verificar(
    comprobante: Comprobante,
    movimientos: list[Movimiento],
    reglas: Reglas,
    ticket_id: str,
    fecha_ticket: date | None = None,
) -> ResultadoMatch:
    faltan = datos_minimos(comprobante, reglas)
    if faltan:
        return ResultadoMatch(Veredicto.ILEGIBLE, faltan=faltan,
                              detalle="Faltan o no son legibles: " + ", ".join(faltan) + ".")

    c = _solo_campos_confiables(comprobante, reglas)
    evaluaciones = [e for m in movimientos if (e := _evaluar(c, m, reglas)) is not None]

    fuertes = [e for e in evaluaciones if e.fuerte]
    con_referencia = [e for e in fuertes if e.referencia]
    if con_referencia:
        fuertes = con_referencia
    if fuertes:
        return _resolver_fuertes([e.mov for e in fuertes], ticket_id)

    parciales = sorted((e for e in evaluaciones if e.parcial), key=lambda e: e.diferencia)
    if parciales:
        mejor = parciales[0]
        return ResultadoMatch(
            Veredicto.DUDOSO,
            candidatos=[e.mov for e in parciales],
            diferencia=mejor.diferencia if mejor.diferencia else None,
            detalle="Coincidencia parcial: revisar importe, contraparte o fecha.",
        )

    fecha_ref = c.fecha or fecha_ticket
    if fecha_ref is None:
        return ResultadoMatch(Veredicto.PENDIENTE, detalle="Sin fecha de referencia para evaluar la frescura del Excel.")
    limite = sumar_dias_habiles(fecha_ref, reglas.frescura_dias_habiles, reglas.feriados)
    if any(m.fecha >= limite for m in movimientos):
        return ResultadoMatch(Veredicto.NO_FIGURA, detalle=f"Sin coincidencias; el Excel cubre hasta después del {limite.isoformat()}.")
    return ResultadoMatch(Veredicto.PENDIENTE, detalle=f"El Excel aún no cubre el período (necesita movimientos hasta el {limite.isoformat()}).")
