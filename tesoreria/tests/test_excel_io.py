from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
from openpyxl import Workbook, load_workbook

import data.excel_io as excel_io
from config import ColumnasExcel, Config, Reglas
from data.excel_io import (
    ExcelEstructuraInvalida,
    ExcelNoDisponible,
    FilaNoEncontrada,
    FilaYaMarcada,
    leer_movimientos,
    marcar_confirmado,
)

ENCABEZADO = ["Fecha", "Descripción", "Importe", "Contraparte", "CBU", "Referencia", "Control Agente"]
FILAS = [
    [datetime(2026, 10, 19), "Transferencia", 150000.0, "ACME SA", "0170099220000067797370", "123456", None],
    [datetime(2026, 10, 20), "Transferencia", "98.500,50", "GLOBEX SRL", "", "A-77", None],
    [None, "Saldo", None, None, None, None, None],
    [datetime(2026, 10, 21), "Débito", -2500, "BANCO COMISION", "", "", None],
]


def crear_excel(path, filas=FILAS, encabezado=ENCABEZADO):
    wb = Workbook()
    ws = wb.active
    ws.title = "Movimientos"
    ws.append(encabezado)
    for f in filas:
        ws.append(f)
    wb.save(path)
    return path


def cfg_para(path, **kw) -> Config:
    datos = dict(
        excel_path=path, excel_hoja=None, excel_fila_encabezado=1, columnas=ColumnasExcel(), reglas=Reglas(),
        servicedesk_kind="mock", servicedesk_base_url="", servicedesk_token="", servicedesk_queue="",
        runtime_dir=path.parent, db_path=path.parent / "t.db", extractor_kind="mock", openai_api_key="",
        openai_model="x", cuentas_propias=frozenset(), tenant_nombre="Test",
    )
    datos.update(kw)
    return Config(**datos)


def test_lee_movimientos_con_mapeo_por_nombre_y_omite_filas_invalidas(tmp_path):
    cfg = cfg_para(crear_excel(tmp_path / "mov.xlsx"))
    movs = leer_movimientos(cfg)
    assert [m.fila for m in movs] == [2, 3, 5]
    assert movs[0].importe == Decimal("150000.00")
    assert movs[1].importe == Decimal("98500.50")
    assert movs[2].importe == Decimal("-2500.00")
    assert movs[0].fecha == date(2026, 10, 19)
    assert not movs[0].marcado


def test_falta_columna_de_control(tmp_path):
    path = crear_excel(tmp_path / "mov.xlsx", encabezado=ENCABEZADO[:-1], filas=[f[:-1] for f in FILAS])
    with pytest.raises(ExcelEstructuraInvalida, match="Control Agente"):
        leer_movimientos(cfg_para(path))


def test_excel_inexistente(tmp_path):
    with pytest.raises(ExcelNoDisponible):
        leer_movimientos(cfg_para(tmp_path / "no.xlsx"))


def test_write_back_solo_toca_la_columna_de_control(tmp_path):
    path = crear_excel(tmp_path / "mov.xlsx")
    cfg = cfg_para(path)
    antes = [list(r) for r in load_workbook(path).active.iter_rows(values_only=True)]

    mov = leer_movimientos(cfg)[0]
    marcado = marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 27))

    assert marcado.control == "chequeado/imputado · ticket #T-1 · 2026-10-27"
    despues = [list(r) for r in load_workbook(path).active.iter_rows(values_only=True)]
    for i, (fa, fd) in enumerate(zip(antes, despues)):
        if i == 1:
            assert fd[:-1] == fa[:-1]
            assert fd[-1] == marcado.control
        else:
            assert fd == fa
    assert not list(tmp_path.glob(".*agente-tmp*"))


def test_write_back_es_idempotente_para_el_mismo_ticket(tmp_path):
    cfg = cfg_para(crear_excel(tmp_path / "mov.xlsx"))
    mov = leer_movimientos(cfg)[0]
    marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 27))
    again = marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 28))
    assert again.control.endswith("2026-10-27")


def test_write_back_rechaza_fila_marcada_por_otro_ticket(tmp_path):
    cfg = cfg_para(crear_excel(tmp_path / "mov.xlsx"))
    mov = leer_movimientos(cfg)[0]
    marcar_confirmado(cfg, mov, "T-900", date(2026, 10, 27))
    with pytest.raises(FilaYaMarcada) as e:
        marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 27))
    assert e.value.ticket == "T-900"


def test_write_back_reubica_la_fila_si_el_excel_se_reordeno(tmp_path):
    path = crear_excel(tmp_path / "mov.xlsx")
    cfg = cfg_para(path)
    mov = leer_movimientos(cfg)[0]
    crear_excel(path, filas=[FILAS[1], FILAS[0], FILAS[3]])
    marcado = marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 27))
    assert marcado.fila == 3


def test_write_back_falla_si_el_movimiento_ya_no_existe(tmp_path):
    path = crear_excel(tmp_path / "mov.xlsx")
    cfg = cfg_para(path)
    mov = replace(leer_movimientos(cfg)[0], importe=Decimal("1.00"))
    with pytest.raises(FilaNoEncontrada):
        marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 27))


def test_write_back_con_excel_bloqueado(tmp_path, monkeypatch):
    path = crear_excel(tmp_path / "mov.xlsx")
    cfg = cfg_para(path)
    mov = leer_movimientos(cfg)[0]

    def bloqueado(src, dst):
        raise PermissionError("archivo en uso")

    monkeypatch.setattr(excel_io.os, "replace", bloqueado)
    with pytest.raises(ExcelNoDisponible):
        marcar_confirmado(cfg, mov, "T-1", date(2026, 10, 27))
    assert not leer_movimientos(cfg)[0].marcado
    assert not list(tmp_path.glob(".*agente-tmp*"))
