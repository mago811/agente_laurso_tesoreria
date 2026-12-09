"""Textos del comentario/motivo que el agente deja en el ticket (spec §4, "redactor de motivo").

Plantillas deterministas, no LLM: los veredictos son un conjunto cerrado; redactar con el modelo obligaría
a mandarle datos del movimiento del Excel (que nunca sale de la VM) y abriría la puerta a importes
inventados (L12). Español de España, registro formal («usted»). [VERIFICAR] NOTES §11 (variante regional).

Minimización: el comentario lo lee el solicitante. Solo lleva importe, fechas y número de ticket; nunca
datos de otros movimientos (contrapartes, filas) ni texto libre leído del comprobante. El detalle
completo queda en la auditoría local.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from matching.dedup import es_marca_del_agente
from matching.modelos import Comprobante, ResultadoMatch, Veredicto

FIRMA = "— Agente de Tesorería (verificación automática)"

_ETIQUETAS_FALTANTES = {
    "importe": "el importe",
    "cbu_cuenta o contraparte": "la cuenta de origen o el titular que realiza el pago",
    "numero_echeq": "el número del eCheq",
    "cuit_emisor": "el CUIT del emisor",
}


def formatear_importe(importe: Decimal) -> str:
    entero, decimales = f"{abs(importe):,.2f}".split(".")
    return f"$ {entero.replace(',', '.')},{decimales}"


def formatear_fecha(fecha: date) -> str:
    return fecha.strftime("%d/%m/%Y")


def _firmar(texto: str) -> str:
    return f"{texto}\n\n{FIRMA}"


def _pago(comprobante: Comprobante | None) -> str:
    """'un pago de $ X con fecha D' con lo que se haya leído del comprobante."""
    partes = ["un pago"]
    if comprobante and comprobante.importe is not None:
        partes.append(f"de {formatear_importe(comprobante.importe)}")
    if comprobante and comprobante.fecha:
        partes.append(f"con fecha {formatear_fecha(comprobante.fecha)}")
    return " ".join(partes)


def _confirmado(r: ResultadoMatch) -> str:
    m = r.movimiento
    return (f"Pago verificado: el importe de {formatear_importe(m.importe)} figura acreditado en los "
            f"movimientos de Tesorería con fecha {formatear_fecha(m.fecha)}. Se aprueba el pedido.")


def _ya_confirmado(r: ResultadoMatch) -> str:
    if r.movimiento and es_marca_del_agente(r.movimiento.control) and r.confirmado_en_ticket:
        origen = f"Pago confirmado anteriormente en el ticket #{r.confirmado_en_ticket}."
    else:
        origen = "Este pago ya figura registrado como imputado en los movimientos de Tesorería."
    return (f"{origen} Se rechaza el pedido para evitar una doble imputación. Si se trata de un pago "
            f"distinto, abra un nuevo pedido adjuntando el comprobante correspondiente.")


def _no_figura(c: Comprobante | None, cobertura_hasta: date | None) -> str:
    revisado = f" (movimientos revisados hasta el {formatear_fecha(cobertura_hasta)})" if cobertura_hasta else ""
    return (f"No se ha encontrado en los movimientos de Tesorería {_pago(c)}{revisado}. Se rechaza el "
            f"pedido. Si el pago se realizó, compruebe los datos del comprobante o póngase en contacto "
            f"con Tesorería.")


def _ilegible(r: ResultadoMatch) -> str:
    faltan = [_ETIQUETAS_FALTANTES.get(f, f) for f in r.faltan] or ["los datos del pago"]
    return (f"No ha sido posible leer en el comprobante los datos mínimos para verificar el pago "
            f"(no se distingue {' ni '.join(faltan)}). Se rechaza el pedido. Abra un nuevo pedido con un "
            f"comprobante legible (PDF o imagen nítida).")


def _dudoso(r: ResultadoMatch) -> str:
    if r.diferencia:
        razon = f"el importe acreditado difiere en {formatear_importe(r.diferencia)} del indicado en el comprobante"
    elif len(r.candidatos) > 1:
        razon = "varios movimientos coinciden con el comprobante y no es posible determinar cuál le corresponde"
    else:
        razon = "la coincidencia con los movimientos es solo parcial"
    return (f"El comprobante necesita una revisión manual: {razon}. Se ha derivado a Tesorería, que "
            f"resolverá el pedido.")


def _pendiente(cobertura_hasta: date | None) -> str:
    actualizados = f" (actualizados hasta el {formatear_fecha(cobertura_hasta)})" if cobertura_hasta else ""
    return (f"El pago todavía no figura en los movimientos de Tesorería{actualizados}. Se volverá a "
            f"comprobar automáticamente; no es necesario que haga nada por ahora.")


def redactar_motivo(
    resultado: ResultadoMatch,
    comprobante: Comprobante | None = None,
    *,
    cobertura_hasta: date | None = None,
) -> str:
    """Texto del comentario/motivo para el ticket. `cobertura_hasta` = última fecha cargada en el Excel."""
    v = resultado.veredicto
    if v is Veredicto.CONFIRMADO:
        texto = _confirmado(resultado)
    elif v is Veredicto.YA_CONFIRMADO:
        texto = _ya_confirmado(resultado)
    elif v is Veredicto.NO_FIGURA:
        texto = _no_figura(comprobante, cobertura_hasta)
    elif v is Veredicto.ILEGIBLE:
        texto = _ilegible(resultado)
    elif v is Veredicto.DUDOSO:
        texto = _dudoso(resultado)
    else:
        texto = _pendiente(cobertura_hasta)
    return _firmar(texto)


def motivo_sin_comprobante() -> str:
    return _firmar("El pedido no incluye un comprobante de pago adjunto (PDF o imagen). Adjúntelo al pedido "
                   "para que pueda verificarse el pago.")


def motivo_pendiente_vencido(dias_habiles: int) -> str:
    return _firmar(f"El pago sigue sin figurar en los movimientos de Tesorería después de {dias_habiles} días "
                   f"hábiles. Se ha derivado a Tesorería para su revisión manual.")


def motivo_error_tecnico() -> str:
    return _firmar("No ha sido posible procesar automáticamente este pedido tras varios intentos. Se ha derivado "
                   "a Tesorería para su revisión manual.")


def motivo_imputado_en_revision() -> str:
    """El movimiento está marcado por un pedido cuya resolución quedó en conflicto (revisión de Tesorería)."""
    return _firmar("El pago figura imputado a otro pedido cuya resolución está pendiente de revisión. Se ha "
                   "derivado a Tesorería, que resolverá el pedido.")


def motivo_reabierto_ya_aprobado() -> str:
    return _firmar("Este pedido ya se aprobó anteriormente tras verificar el pago. Se ha derivado a Tesorería "
                   "para que revise el motivo de la reapertura.")
