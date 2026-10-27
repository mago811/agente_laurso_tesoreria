from datetime import date, timedelta
from decimal import Decimal

from config import Reglas
from matching.dedup import marca_control
from matching.matcher import datos_minimos, verificar
from matching.modelos import Comprobante, Movimiento, Veredicto

LUNES = date(2026, 10, 19)
REGLAS = Reglas()
CONFIANZA_ALTA = {c: 0.95 for c in ("importe", "fecha", "referencia", "contraparte", "cbu_cuenta", "banco")}
CBU_ACME = "0170099220000067797370"


def comp(**kw) -> Comprobante:
    datos = dict(importe=Decimal("150000.00"), fecha=LUNES, contraparte="ACME S.A.", confianza=CONFIANZA_ALTA)
    datos.update(kw)
    return Comprobante(**datos)


def mov(fila, **kw) -> Movimiento:
    datos = dict(fecha=LUNES + timedelta(days=1), importe=Decimal("150000.00"), contraparte="TRANSF RECIBIDA ACME SA")
    datos.update(kw)
    return Movimiento(fila=fila, **datos)


def relleno_hasta(fecha) -> Movimiento:
    """Movimiento ajeno que indica hasta qué fecha está cargado el Excel."""
    return Movimiento(fila=999, fecha=fecha, importe=Decimal("1.00"), contraparte="OTRO")


def test_confirmado_importe_contraparte_y_fecha_en_ventana():
    r = verificar(comp(), [mov(2), relleno_hasta(LUNES + timedelta(days=20))], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.CONFIRMADO
    assert r.movimiento.fila == 2


def test_confirmado_por_cbu_y_referencia_aunque_fecha_fuera_de_ventana():
    c = comp(contraparte="", cbu_cuenta=CBU_ACME, referencia="000123456")
    m = mov(5, contraparte="", cbu=CBU_ACME, referencia="123456", fecha=LUNES + timedelta(days=14))
    assert verificar(c, [m], REGLAS, ticket_id="T-1").veredicto is Veredicto.CONFIRMADO


def test_fecha_fuera_de_ventana_sin_referencia_es_dudoso():
    m = mov(3, fecha=LUNES + timedelta(days=14))
    r = verificar(comp(), [m], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.DUDOSO
    assert [c.fila for c in r.candidatos] == [3]


def test_ventana_cuenta_dias_habiles_no_corridos():
    # viernes → miércoles siguiente = 3 hábiles (lun, mar, mié): dentro de ventana
    viernes = LUNES + timedelta(days=4)
    m = mov(4, fecha=viernes + timedelta(days=5))
    assert verificar(comp(fecha=viernes), [m], REGLAS, ticket_id="T-1").veredicto is Veredicto.CONFIRMADO


def test_duplicado_ya_confirmado_en_ticket_previo():
    m = mov(2, control=marca_control("T-900", LUNES))
    r = verificar(comp(), [m], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.YA_CONFIRMADO
    assert r.confirmado_en_ticket == "T-900"


def test_marca_del_propio_ticket_es_reanudacion_y_confirma():
    m = mov(2, control=marca_control("T-1", LUNES))
    r = verificar(comp(), [m], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.CONFIRMADO
    assert r.movimiento.fila == 2


def test_doble_candidato_es_dudoso():
    r = verificar(comp(), [mov(2), mov(3)], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.DUDOSO
    assert {c.fila for c in r.candidatos} == {2, 3}


def test_candidato_libre_y_otro_ya_marcado_sin_referencia_es_dudoso():
    r = verificar(comp(), [mov(2), mov(3, control=marca_control("T-900", LUNES))], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.DUDOSO


def test_referencia_decide_entre_candidatos():
    marcado = mov(3, referencia="777", control=marca_control("T-900", LUNES))
    r = verificar(comp(referencia="777"), [mov(2), marcado], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.YA_CONFIRMADO
    assert r.confirmado_en_ticket == "T-900"


def test_comision_importe_difiere_poco_es_dudoso_con_diferencia():
    m = mov(2, importe=Decimal("149850.00"))
    r = verificar(comp(), [m], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.DUDOSO
    assert r.diferencia == Decimal("150.00")


def test_importe_igual_pero_otra_contraparte_no_es_candidato():
    m = mov(2, contraparte="TRANSF RECIBIDA GLOBEX SRL")
    r = verificar(comp(), [m, relleno_hasta(LUNES + timedelta(days=20))], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.NO_FIGURA


def test_no_figura_cuando_el_excel_cubre_el_periodo():
    r = verificar(comp(), [relleno_hasta(LUNES + timedelta(days=10))], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.NO_FIGURA


def test_pendiente_cuando_el_excel_no_cubre_el_periodo():
    r = verificar(comp(), [relleno_hasta(LUNES + timedelta(days=1))], REGLAS, ticket_id="T-1")
    assert r.veredicto is Veredicto.PENDIENTE


def test_frescura_usa_fecha_del_ticket_si_el_comprobante_no_trae_fecha():
    c = comp(fecha=None)
    excel = [relleno_hasta(LUNES + timedelta(days=2))]
    assert verificar(c, excel, REGLAS, ticket_id="T-1", fecha_ticket=LUNES).veredicto is Veredicto.PENDIENTE
    assert verificar(c, excel, REGLAS, ticket_id="T-1", fecha_ticket=LUNES - timedelta(days=7)).veredicto is Veredicto.NO_FIGURA


def test_ilegible_sin_importe_o_sin_identidad():
    assert verificar(comp(importe=None), [mov(2)], REGLAS, ticket_id="T-1").veredicto is Veredicto.ILEGIBLE
    assert verificar(comp(contraparte="", cbu_cuenta=""), [mov(2)], REGLAS, ticket_id="T-1").veredicto is Veredicto.ILEGIBLE


def test_ilegible_por_baja_confianza():
    c = comp(confianza={**CONFIANZA_ALTA, "importe": 0.3})
    assert datos_minimos(c, REGLAS) == ["importe"]
    assert verificar(c, [mov(2)], REGLAS, ticket_id="T-1").veredicto is Veredicto.ILEGIBLE


def test_referencia_poco_confiable_no_se_usa_para_corroborar():
    c = comp(referencia="123456", confianza={**CONFIANZA_ALTA, "referencia": 0.2})
    m = mov(2, referencia="123456", fecha=LUNES + timedelta(days=14))
    assert verificar(c, [m], REGLAS, ticket_id="T-1").veredicto is Veredicto.DUDOSO


def test_signo_creditos_ignora_debitos():
    reglas = Reglas(signo="creditos")
    m = mov(2, importe=Decimal("-150000.00"))
    r = verificar(comp(), [m, relleno_hasta(LUNES + timedelta(days=20))], reglas, ticket_id="T-1")
    assert r.veredicto is Veredicto.NO_FIGURA
    assert verificar(comp(), [m], Reglas(signo="ambos"), ticket_id="T-1").veredicto is Veredicto.CONFIRMADO
