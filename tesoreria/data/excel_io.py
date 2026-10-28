"""Excel de movimientos: lectura local + write-back acotado a la columna de control (spec §6-§7).

El archivo nunca se copia ni se sube. La escritura solo toca la celda de control de una fila,
se guarda en un temporal junto al original y se reemplaza de forma atómica: si Excel lo tiene
abierto (Windows lo bloquea) se lanza `ExcelNoDisponible` y el caso queda para reintento.
"""
from __future__ import annotations

import logging
import os
from dataclasses import replace
from datetime import date
from pathlib import Path

from openpyxl import load_workbook

from config import ColumnasExcel, Config
from matching.dedup import es_marca_del_agente, marca_control, ticket_de_marca
from matching.modelos import Movimiento
from matching.normalizar import a_fecha, a_importe, normalizar_referencia

log = logging.getLogger(__name__)


class ExcelError(Exception):
    pass


class ExcelNoDisponible(ExcelError):
    """El archivo no existe o está bloqueado (abierto en Excel, sincronizando)."""


class ExcelEstructuraInvalida(ExcelError):
    """Faltan columnas del mapeo configurado."""


class FilaNoEncontrada(ExcelError):
    """La fila ya no corresponde al movimiento (el Excel cambió entre lectura y escritura)."""


class FilaYaMarcada(ExcelError):
    def __init__(self, ticket: str | None):
        super().__init__(f"El movimiento ya está marcado por el ticket {ticket}")
        self.ticket = ticket


def _hoja(wb, cfg: Config):
    if cfg.excel_hoja:
        if cfg.excel_hoja not in wb.sheetnames:
            raise ExcelEstructuraInvalida(f"No existe la hoja '{cfg.excel_hoja}'")
        return wb[cfg.excel_hoja]
    return wb.worksheets[0]


def _indices(encabezado: tuple, columnas: ColumnasExcel) -> dict[str, int]:
    """Índice (0-based) de cada campo, buscando el encabezado sin distinguir mayúsculas."""
    posiciones = {str(v).strip().casefold(): i for i, v in enumerate(encabezado) if v is not None}
    indices, faltan = {}, []
    for campo in ("fecha", "importe", "contraparte", "cbu", "referencia", "control"):
        nombre = getattr(columnas, campo)
        if nombre.casefold() in posiciones:
            indices[campo] = posiciones[nombre.casefold()]
        else:
            faltan.append(nombre)
    if faltan:
        raise ExcelEstructuraInvalida(f"Faltan columnas en el Excel: {', '.join(faltan)}")
    return indices


def _celda(fila: tuple, i: int):
    return fila[i] if i < len(fila) else None


def _texto(valor) -> str:
    return "" if valor is None else str(valor).strip()


def _a_movimiento(nro_fila: int, fila: tuple, idx: dict[str, int]) -> Movimiento | None:
    fecha = a_fecha(_celda(fila, idx["fecha"]))
    importe = a_importe(_celda(fila, idx["importe"]))
    if fecha is None or importe is None:
        return None
    return Movimiento(
        fila=nro_fila,
        fecha=fecha,
        importe=importe,
        contraparte=_texto(_celda(fila, idx["contraparte"])),
        cbu=_texto(_celda(fila, idx["cbu"])),
        referencia=_texto(_celda(fila, idx["referencia"])),
        control=_texto(_celda(fila, idx["control"])),
    )


def _abrir(path: Path, **kw):
    if not path.exists():
        raise ExcelNoDisponible(f"No se encuentra el Excel en {path}")
    try:
        return load_workbook(path, **kw)
    except PermissionError as e:
        raise ExcelNoDisponible(f"El Excel está bloqueado: {e}") from e


def leer_movimientos(cfg: Config) -> list[Movimiento]:
    """Lee todas las filas con fecha e importe válidos. Las demás se omiten (y se informan por log)."""
    wb = _abrir(cfg.excel_path, read_only=True, data_only=True)
    try:
        ws = _hoja(wb, cfg)
        filas = ws.iter_rows(min_row=cfg.excel_fila_encabezado, values_only=True)
        idx = _indices(next(filas, ()), cfg.columnas)
        movimientos, omitidas = [], 0
        for nro, fila in enumerate(filas, start=cfg.excel_fila_encabezado + 1):
            if not any(v is not None for v in fila):
                continue
            mov = _a_movimiento(nro, fila, idx)
            if mov is None:
                omitidas += 1
            else:
                movimientos.append(mov)
        if omitidas:
            log.warning("Excel: %d filas omitidas por fecha o importe ilegible", omitidas)
        return movimientos
    finally:
        wb.close()


def _mismo_movimiento(a: Movimiento, b: Movimiento) -> bool:
    return (
        a.fecha == b.fecha
        and a.importe == b.importe
        and normalizar_referencia(a.referencia) == normalizar_referencia(b.referencia)
        and a.contraparte == b.contraparte
    )


def _ubicar(cfg: Config, movimiento: Movimiento) -> Movimiento:
    """Relee el Excel (valores, no fórmulas) y devuelve la fila actual del movimiento.

    Si la fila original ya no es ese movimiento (el Excel se reordenó), lo busca de nuevo: debe
    aparecer una sola vez.
    """
    movimientos = leer_movimientos(cfg)
    en_su_fila = next((m for m in movimientos if m.fila == movimiento.fila), None)
    if en_su_fila is not None and _mismo_movimiento(en_su_fila, movimiento):
        return en_su_fila
    coincidencias = [m for m in movimientos if _mismo_movimiento(m, movimiento)]
    if len(coincidencias) != 1:
        raise FilaNoEncontrada(
            f"No se pudo ubicar de forma única el movimiento de la fila {movimiento.fila} "
            f"({len(coincidencias)} coincidencias)"
        )
    return coincidencias[0]


def marcar_confirmado(cfg: Config, movimiento: Movimiento, ticket_id: str, cuando: date) -> Movimiento:
    """Escribe la marca de control en la fila del movimiento y devuelve el movimiento marcado.

    Idempotente: si ya está marcado por el mismo ticket, no escribe. Si lo marcó otro ticket,
    lanza `FilaYaMarcada`.
    """
    actual = _ubicar(cfg, movimiento)
    if actual.marcado:
        previo = ticket_de_marca(actual.control)
        if previo == str(ticket_id):
            return actual
        raise FilaYaMarcada(previo)

    marca = marca_control(ticket_id, cuando)
    _escribir_control(cfg, actual.fila, marca)
    return replace(actual, control=marca)


def liberar_marca(cfg: Config, ticket_id: str) -> int | None:
    """Borra la marca de control que cita a `ticket_id` (resolución de un CONFLICTO desde el panel).

    Solo toca una marca con el formato del agente que cite exactamente ese ticket; una marca manual o de
    otro ticket nunca se borra. Devuelve la fila liberada, o None si ninguna fila cita el ticket.
    """
    citan = [m for m in leer_movimientos(cfg) if m.marcado and ticket_de_marca(m.control) == str(ticket_id)
             and es_marca_del_agente(m.control)]
    if not citan:
        return None
    if len(citan) > 1:
        raise FilaNoEncontrada(f"Hay {len(citan)} filas marcadas por el ticket {ticket_id}: revisar a mano")
    _escribir_control(cfg, citan[0].fila, None)
    return citan[0].fila


def _escribir_control(cfg: Config, fila: int, valor: str | None) -> None:
    """Escribe (o vacía) la celda de control de una fila y reemplaza el archivo de forma atómica."""
    path = cfg.excel_path
    wb = _abrir(path, keep_vba=path.suffix.lower() == ".xlsm")
    try:
        ws = _hoja(wb, cfg)
        encabezado = next(ws.iter_rows(min_row=cfg.excel_fila_encabezado, max_row=cfg.excel_fila_encabezado, values_only=True), ())
        idx = _indices(encabezado, cfg.columnas)
        ws.cell(row=fila, column=idx["control"] + 1).value = valor
        tmp = path.with_name(f".{path.stem}.agente-tmp{path.suffix}")
        try:
            wb.save(tmp)
            os.replace(tmp, path)
        except PermissionError as e:
            raise ExcelNoDisponible(f"No se pudo guardar el Excel (¿abierto en otra aplicación?): {e}") from e
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
    finally:
        wb.close()
