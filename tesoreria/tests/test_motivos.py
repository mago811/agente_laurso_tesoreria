import re
from datetime import date
from decimal import Decimal

import pytest

from matching.dedup import marca_control
from matching.modelos import Comprobante, Movimiento, ResultadoMatch, Veredicto
from servicedesk.motivos import (
    FIRMA,
    formatear_importe,
    motivo_error_tecnico,
    motivo_imputado_en_revision,
    motivo_pendiente_vencido,
    motivo_reabierto_ya_aprobado,
    motivo_sin_comprobante,
    redactar_motivo,
)

COMP = Comprobante(importe=Decimal("41000.00"), fecha=date(2026, 10, 5), contraparte="Panificadora San Martín SRL")
MOV = Movimiento(fila=6, fecha=date(2026, 10, 7), importe=Decimal("64000.00"), contraparte="Estudio Contable Pérez")
OTRO = Movimiento(fila=9, fecha=date(2026, 10, 9), importe=Decimal("45000.00"), contraparte="Agro Pampa SA")

# Formas de voseo / rioplatense que nunca deben aparecer en la salida del agente.
_VOSEO = re.compile(r"\b(vos|tenés|podés|querés|adjuntá|verificá|revisá|comunicate|contactá|abrí|hacé)\b", re.IGNORECASE)

TODOS = [
    ResultadoMatch(Veredicto.CONFIRMADO, movimiento=MOV),
    ResultadoMatch(Veredicto.YA_CONFIRMADO, movimiento=MOV, confirmado_en_ticket="T-0950"),
    ResultadoMatch(Veredicto.NO_FIGURA),
    ResultadoMatch(Veredicto.ILEGIBLE, faltan=["importe"]),
    ResultadoMatch(Veredicto.DUDOSO, candidatos=[MOV, OTRO]),
    ResultadoMatch(Veredicto.PENDIENTE),
]


@pytest.mark.parametrize("importe, esperado", [
    ("64000", "$ 64.000,00"), ("312450.75", "$ 312.450,75"), ("250", "$ 250,00"), ("-1874.7", "$ 1.874,70"),
])
def test_formato_importe(importe, esperado):
    assert formatear_importe(Decimal(importe)) == esperado


def test_confirmado_cita_importe_y_fecha_del_movimiento():
    texto = redactar_motivo(ResultadoMatch(Veredicto.CONFIRMADO, movimiento=MOV), COMP)
    assert "$ 64.000,00" in texto and "07/10/2026" in texto and "Se aprueba" in texto


def test_ya_confirmado_cita_el_ticket_previo():
    mov = Movimiento(fila=5, fecha=date(2026, 10, 6), importe=Decimal("150000"), control=marca_control("T-0950", date(2026, 10, 7)))
    texto = redactar_motivo(ResultadoMatch(Veredicto.YA_CONFIRMADO, movimiento=mov, confirmado_en_ticket="T-0950"))
    assert "ticket #T-0950" in texto and "Se rechaza" in texto


def test_ya_confirmado_con_marca_manual_no_inventa_un_ticket():
    mov = Movimiento(fila=5, fecha=date(2026, 10, 6), importe=Decimal("150000"), control="ok Juan")
    texto = redactar_motivo(ResultadoMatch(Veredicto.YA_CONFIRMADO, movimiento=mov, confirmado_en_ticket="ok Juan"))
    assert "ticket" not in texto and "ok Juan" not in texto


def test_no_figura_cita_pago_y_cobertura():
    texto = redactar_motivo(ResultadoMatch(Veredicto.NO_FIGURA), COMP, cobertura_hasta=date(2026, 10, 22))
    assert "$ 41.000,00" in texto and "05/10/2026" in texto and "22/10/2026" in texto


def test_ilegible_explica_que_falta():
    texto = redactar_motivo(ResultadoMatch(Veredicto.ILEGIBLE, faltan=["importe", "cbu_cuenta o contraparte"]))
    assert "el importe ni la cuenta de origen o el titular" in texto


def test_dudoso_por_diferencia_y_por_varios_candidatos():
    por_dif = redactar_motivo(ResultadoMatch(Veredicto.DUDOSO, candidatos=[MOV], diferencia=Decimal("250")))
    assert "difiere en $ 250,00" in por_dif and "derivado a Tesorería" in por_dif
    assert "varios movimientos" in redactar_motivo(ResultadoMatch(Veredicto.DUDOSO, candidatos=[MOV, OTRO]))


def test_no_filtra_datos_de_otros_movimientos_ni_texto_del_comprobante():
    for r in TODOS:
        texto = redactar_motivo(r, COMP, cobertura_hasta=date(2026, 10, 22))
        assert "Agro Pampa" not in texto and "Pérez" not in texto and "Panificadora" not in texto
        assert "fila" not in texto.lower()


@pytest.mark.parametrize("texto", [redactar_motivo(r, COMP) for r in TODOS]
                         + [motivo_sin_comprobante(), motivo_pendiente_vencido(5), motivo_error_tecnico(),
                            motivo_imputado_en_revision(), motivo_reabierto_ya_aprobado()])
def test_todos_los_textos_formales_sin_voseo_y_firmados(texto):
    assert not _VOSEO.search(texto)
    assert texto.endswith(FIRMA)
