from datetime import date, datetime
from decimal import Decimal

import pytest

from matching.dias_habiles import distancia_habil, sumar_dias_habiles
from matching.normalizar import (
    a_fecha,
    a_importe,
    contraparte_coincide,
    cuenta_coincide,
    cuit_valido,
    normalizar_cuit,
    normalizar_numero_echeq,
    referencia_coincide,
)


@pytest.mark.parametrize("valor, esperado", [
    ("1.234,56", "1234.56"),
    ("$ 1.234.567,8", "1234567.80"),
    ("1,234.56", "1234.56"),
    ("1234,5", "1234.50"),
    ("150.000", "150000.00"),
    ("12.50", "12.50"),
    (1234.56, "1234.56"),
    (150000, "150000.00"),
    ("-2.500,00", "-2500.00"),
    ("(2.500,00)", "-2500.00"),
])
def test_a_importe(valor, esperado):
    assert a_importe(valor) == Decimal(esperado)


@pytest.mark.parametrize("valor", [None, "", "sin monto", True])
def test_a_importe_vacio(valor):
    assert a_importe(valor) is None


@pytest.mark.parametrize("valor", ["19/10/2026", "19-10-2026", "2026-10-19", datetime(2026, 10, 19, 9, 30), 46314])
def test_a_fecha(valor):
    assert a_fecha(valor) == date(2026, 10, 19)


def test_contraparte_ignora_sufijos_tildes_y_puntuacion():
    assert contraparte_coincide("Acmé S.A.", "TRANSF RECIBIDA ACME SA")
    assert contraparte_coincide("Pérez, Juan Carlos", "JUAN CARLOS PEREZ")
    assert not contraparte_coincide("ACME SA", "GLOBEX SRL")


def test_contraparte_por_cuit_con_guiones():
    assert contraparte_coincide("Empresa 30-71234567-9", "TRF CUIT 30712345679")


def test_contraparte_nombre_suelto_corto_no_matchea():
    assert not contraparte_coincide("Ana", "ANA MARIA LOPEZ")


def test_cuenta_cbu_completo_cuenta_y_alias():
    cbu = "0170099220000067797370"
    assert cuenta_coincide(cbu, cbu)
    assert cuenta_coincide("2000006779737", cbu)
    assert cuenta_coincide("acme.pagos.mp", "ACME.PAGOS.MP")
    assert cuenta_coincide("00123456", "123456")


def test_cuenta_no_acepta_subcadenas_ni_numeros_triviales():
    cbu = "0170099220000067797370"
    assert not cuenta_coincide("6779737", cbu)
    assert not cuenta_coincide("000067", cbu)
    assert not cuenta_coincide("12345", cbu)
    assert not cuenta_coincide("0170099220000067797371", cbu)
    assert not cuenta_coincide("1111111", "1111111")


def test_referencia_ignora_ceros_y_separadores():
    assert referencia_coincide("000-123456", "123456")
    assert not referencia_coincide("", "")


def test_dias_habiles():
    viernes, lunes = date(2026, 10, 23), date(2026, 10, 26)
    assert distancia_habil(viernes, lunes) == 1
    assert distancia_habil(lunes, viernes) == 1
    assert sumar_dias_habiles(viernes, 3) == date(2026, 10, 28)
    assert sumar_dias_habiles(viernes, 1, feriados={lunes}) == date(2026, 10, 27)


def test_cuit_y_numero_echeq():
    assert cuit_valido("20-12345678-6")
    assert cuit_valido("30-71234567-1")
    assert not cuit_valido("30-71234567-9")
    assert not cuit_valido("00-00000000-0")
    assert not cuit_valido("12345")
    assert normalizar_cuit("20-12345678-6") == "20123456786"
    assert normalizar_cuit("30-71234567-9") == ""
    assert normalizar_numero_echeq("00004567-8") == "45678"
