from datetime import date, datetime
from decimal import Decimal

from cartera.interfaz import EcheqRecibido
from config import Reglas
from data.db import Repositorio
from matching.matcher_echeq import verificar_echeq
from matching.modelos import Comprobante, MedioPago, Veredicto

CONFIANZA = {"importe": 0.95, "fecha": 0.95, "numero_echeq": 0.95, "cuit_emisor": 0.95, "id_echeq": 0.95}
LUNES = date(2026, 10, 19)
CARTERA_AL_DIA = datetime(2026, 10, 21, 18, 0, 0)
REGLAS = Reglas()


def comp(**kw) -> Comprobante:
    base = dict(
        importe=Decimal("120000.00"),
        fecha=LUNES,
        medio_pago=MedioPago.ECHEQ,
        numero_echeq="00012345",
        cuit_emisor="30-71234567-1",
        id_echeq="",
        confianza=CONFIANZA,
    )
    return Comprobante(**(base | kw))


def echeq(**kw) -> EcheqRecibido:
    base = dict(
        id_echeq="ECQ-1",
        numero="12345",
        cuit_emisor="30712345671",
        importe=Decimal("120000.00"),
        fecha_emision=LUNES,
        fecha_pago=date(2026, 11, 19),
        estado="ACTIVO",
        banco="Banco Ficticio",
    )
    return EcheqRecibido(**(base | kw))


def test_confirmado_activo_y_emitido_pendiente():
    r1 = verificar_echeq(comp(), [echeq(estado="ACTIVO")], REGLAS, "T-1", actualizada_hasta=CARTERA_AL_DIA)
    assert r1.veredicto is Veredicto.CONFIRMADO and r1.echeq.numero == "12345"

    r2 = verificar_echeq(comp(), [echeq(estado="EMITIDO-PENDIENTE")], REGLAS, "T-1", actualizada_hasta=CARTERA_AL_DIA)
    assert r2.veredicto is Veredicto.CONFIRMADO


def test_ya_confirmado_y_reanudacion_mismo_ticket():
    clave = Repositorio.clave_echeq("00012345", "30-71234567-1", Decimal("120000.00"))
    r_dup = verificar_echeq(
        comp(), [echeq()], REGLAS, "T-2", confirmados_por_clave={clave: "T-1"}, actualizada_hasta=CARTERA_AL_DIA
    )
    assert r_dup.veredicto is Veredicto.YA_CONFIRMADO and r_dup.confirmado_en_ticket == "T-1"

    r_propio = verificar_echeq(
        comp(), [echeq()], REGLAS, "T-1", confirmados_por_clave={clave: "T-1"}, actualizada_hasta=CARTERA_AL_DIA
    )
    assert r_propio.veredicto is Veredicto.CONFIRMADO


def test_parciales_y_estados_invalidos_o_desconocidos_dan_dudoso():
    r_imp = verificar_echeq(comp(), [echeq(importe=Decimal("119000.00"))], REGLAS, "T-1")
    assert r_imp.veredicto is Veredicto.DUDOSO and r_imp.diferencia == Decimal("1000.00")

    r_cuit = verificar_echeq(comp(), [echeq(cuit_emisor="20123456786")], REGLAS, "T-1")
    assert r_cuit.veredicto is Veredicto.DUDOSO

    r_rep = verificar_echeq(comp(), [echeq(estado="REPUDIADO")], REGLAS, "T-1")
    assert r_rep.veredicto is Veredicto.DUDOSO and "REPUDIADO" in r_rep.detalle

    r_desc = verificar_echeq(comp(), [echeq(estado="EN_CUSTODIA_EXTERNA")], REGLAS, "T-1")
    assert r_desc.veredicto is Veredicto.DUDOSO and "no reconocido" in r_desc.detalle


def test_desempate_por_id_echeq():
    e1 = echeq(id_echeq="ECQ-100")
    e2 = echeq(id_echeq="ECQ-200")
    r_empate = verificar_echeq(comp(id_echeq=""), [e1, e2], REGLAS, "T-1")
    assert r_empate.veredicto is Veredicto.DUDOSO and len(r_empate.candidatos_echeq) == 2

    r_desempatado = verificar_echeq(comp(id_echeq="ECQ-200"), [e1, e2], REGLAS, "T-1")
    assert r_desempatado.veredicto is Veredicto.CONFIRMADO and r_desempatado.echeq.id_echeq == "ECQ-200"


def test_frescura_no_figura_vs_pendiente_e_ilegible():
    r_no = verificar_echeq(comp(), [], REGLAS, "T-1", actualizada_hasta=datetime(2026, 10, 20, 18, 0))
    assert r_no.veredicto is Veredicto.NO_FIGURA

    r_pend = verificar_echeq(comp(), [], REGLAS, "T-1", actualizada_hasta=datetime(2026, 10, 19, 18, 0))
    assert r_pend.veredicto is Veredicto.PENDIENTE

    r_sin_act = verificar_echeq(comp(), [], REGLAS, "T-1", actualizada_hasta=None)
    assert r_sin_act.veredicto is Veredicto.PENDIENTE

    r_ileg = verificar_echeq(comp(cuit_emisor=""), [], REGLAS, "T-1")
    assert r_ileg.veredicto is Veredicto.ILEGIBLE and r_ileg.faltan == ["cuit_emisor"]


def test_repositorio_dedup_echeq(tmp_path):
    repo = Repositorio(tmp_path / "tesoreria.db")
    e = echeq()
    assert repo.registrar_confirmacion_echeq("T-1", e) is None
    assert repo.registrar_confirmacion_echeq("T-1", e) is None  # reanudación idempotente
    assert repo.registrar_confirmacion_echeq("T-2", e) == "T-1"  # candado por clave única

    mapa = repo.confirmaciones_echeq()
    assert mapa[Repositorio.clave_echeq(e.numero, e.cuit_emisor, e.importe)] == "T-1"

    repo.borrar_confirmacion_echeq("T-1")
    assert repo.confirmaciones_echeq() == {}
    assert repo.registrar_confirmacion_echeq("T-2", e) is None
