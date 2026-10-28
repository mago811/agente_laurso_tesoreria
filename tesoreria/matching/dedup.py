"""Deduplicación por marca en la fuente: la columna de control del Excel.

Cada movimiento confirmado queda marcado `chequeado/imputado · ticket #N · AAAA-MM-DD`.
Cualquier valor no vacío en la columna de control cuenta como marcado (la columna es
exclusiva del agente).
"""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import date

from matching.modelos import Movimiento
from matching.normalizar import normalizar_referencia, normalizar_texto

_RE_TICKET = re.compile(r"ticket\s*#\s*([\w./-]*\w)", re.IGNORECASE)


def marca_control(ticket_id: str, cuando: date) -> str:
    return f"chequeado/imputado · ticket #{ticket_id} · {cuando.isoformat()}"


def es_marca_del_agente(control: str) -> bool:
    """True si la marca sigue el formato del agente (cita un ticket); False si es una marca manual."""
    return bool(_RE_TICKET.search(control or ""))


def ticket_de_marca(control: str) -> str | None:
    """Ticket citado en la marca; si la marca no sigue el formato, devuelve el texto crudo."""
    texto = (control or "").strip()
    if not texto:
        return None
    m = _RE_TICKET.search(texto)
    return m.group(1) if m else texto


def separar_por_marca(
    movimientos: list[Movimiento], ticket_actual: str
) -> tuple[list[Movimiento], list[Movimiento], list[Movimiento]]:
    """Separa en (propios, libres, ajenos).

    - propios: marcados por el ticket actual (reanudación tras un corte: idempotencia L14).
    - libres: sin marca.
    - ajenos: marcados por otro ticket → candidatos a YA_CONFIRMADO.
    """
    propios, libres, ajenos = [], [], []
    for mov in movimientos:
        if not mov.marcado:
            libres.append(mov)
        elif ticket_de_marca(mov.control) == str(ticket_actual):
            propios.append(mov)
        else:
            ajenos.append(mov)
    return propios, libres, ajenos


def _clave(m: Movimiento) -> tuple:
    return (m.fecha, m.importe, normalizar_referencia(m.referencia), normalizar_texto(m.contraparte))


def aplicar_confirmaciones_registradas(
    movimientos: list[Movimiento], registradas: list[tuple[str, Movimiento, date]]
) -> tuple[list[Movimiento], set[int]]:
    """Repone en memoria las marcas que faltan en el Excel pero constan en la base local.

    `registradas` = (ticket, movimiento confirmado, fecha de confirmación). Si ninguna fila cita ese ticket
    (la marca se borró, se pisó en una sincronización o se re-exportó la hoja), se marca la primera fila
    libre con los mismos datos. Devuelve los movimientos y las filas repuestas (para auditar).
    """
    citados = {ticket_de_marca(m.control) for m in movimientos if m.marcado}
    resultado = list(movimientos)
    repuestas: set[int] = set()
    for ticket, confirmado, cuando in registradas:
        if ticket in citados:
            continue
        clave = _clave(confirmado)
        for i, m in enumerate(resultado):
            if not m.marcado and _clave(m) == clave:
                resultado[i] = replace(m, control=marca_control(ticket, cuando))
                repuestas.add(m.fila)
                break
    return resultado, repuestas
