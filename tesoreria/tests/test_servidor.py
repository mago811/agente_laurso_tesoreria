"""Servidor (Fase 6): gate SSO, API del panel, chat local, resolución de CONFLICTO y scheduler."""
import re
import time
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import jwt
import pytest
from fastapi.testclient import TestClient
from itsdangerous import URLSafeTimedSerializer
from openpyxl import load_workbook

from config import Reglas
from data.excel_io import liberar_marca
from graph.ciclo import corrida_exclusiva, ruta_bloqueo
from graph.graph import abrir_checkpointer, construir_grafo, ruta_checkpoints
from graph.nodes import Contexto
from server import auth
from server.chat import AYUDA, responder
from server.main import crear_app
from server.scheduler import JOB_POLL, Ejecutor, crear_scheduler
from tests.test_grafo import HOY, HumanoAntesDeAprobar, env  # noqa: F401  (fixture)
from tests.test_motivos import _VOSEO

SECRETO = "secreto-del-portal-de-prueba-0123456789abcdef"
SESION = "secreto-de-sesion-de-prueba-0123456789abcdef"


def contexto(env, hoy=HOY):
    return Contexto(cfg=env.cfg, conector=env.sd, extractor=env.extractor, repo=env.repo, hoy=lambda: hoy)


def grafo(ctx):
    return construir_grafo(ctx, abrir_checkpointer(ruta_checkpoints(ctx.cfg.db_path)))


def pase(secreto=SECRETO, **claims):
    datos = {"agent": "tesoreria", "client": "garantizar", "user": "ana@garantizar.test", "exp": int(time.time()) + 60}
    return jwt.encode({**datos, **claims}, secreto, algorithm="HS256")


@pytest.fixture
def gate(monkeypatch):
    for nombre in ("ALLOW_OPEN_ACCESS", "DASHBOARD_TOKEN", "SESSION_COOKIE_SECURE"):
        monkeypatch.delenv(nombre, raising=False)
    monkeypatch.setenv("WF_SSO_SECRET", SECRETO)
    monkeypatch.setenv("AGENT_SESSION_SECRET", SESION)
    monkeypatch.setenv("WF_ALLOWED_CLIENTS", "garantizar")
    return monkeypatch


@pytest.fixture
def cliente(env, gate):
    ctx = contexto(env)
    return TestClient(crear_app(ctx, grafo(ctx), con_scheduler=False), base_url="https://testserver")


def entrar(cliente, token=None):
    return cliente.get("/sso", params={"wf_token": token or pase()}, follow_redirects=False)


# --- Gate SSO -------------------------------------------------------------------------------------------

def test_sin_pase_no_hay_panel_ni_api(cliente):
    r = cliente.get("/dashboard", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/acceso-denegado"
    assert cliente.get("/api/kpis").status_code == 401
    assert cliente.post("/chat", json={"mensaje": "resumen"}).status_code == 401


def test_pase_valido_abre_sesion_y_sirve_el_panel(cliente):
    r = entrar(cliente)
    assert r.status_code == 303 and r.headers["location"] == "/dashboard"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie
    panel = cliente.get("/dashboard")
    assert panel.status_code == 200 and "Tesorería" in panel.text
    assert "{{" not in panel.text  # todos los marcadores reemplazados
    assert cliente.get("/api/kpis").status_code == 200


@pytest.mark.parametrize("token", [
    pase(exp=int(time.time()) - 300),            # vencido (más allá del margen de 60 s)
    pase(agent="facturacion"),                   # pase de otro agente
    pase(secreto="otro-secreto-de-32-bytes-o-mas-0123456789"),                # firma alterada
    "no-es-un-jwt",
])
def test_pases_invalidos_van_a_acceso_denegado(cliente, token):
    r = entrar(cliente, token)
    assert r.headers["location"] == "/acceso-denegado"
    assert "set-cookie" not in r.headers
    assert cliente.get("/api/kpis").status_code == 401


def test_cliente_no_permitido(cliente, gate):
    gate.setenv("WF_ALLOWED_CLIENTS", "garantizar, laurso")
    assert entrar(cliente, pase(client="otro")).headers["location"] == "/acceso-denegado"
    assert entrar(cliente, pase(client="laurso")).headers["location"] == "/dashboard"


def test_sin_lista_de_clientes_no_entra_nadie(cliente, gate):
    # Un pase legítimo del agente "tesoreria" de otro cliente del portal no debe abrir este panel.
    gate.delenv("WF_ALLOWED_CLIENTS")
    assert entrar(cliente).headers["location"] == "/acceso-denegado"


def test_quitar_un_cliente_corta_sus_sesiones_abiertas(cliente, gate):
    entrar(cliente)
    assert cliente.get("/api/kpis").status_code == 200
    gate.setenv("WF_ALLOWED_CLIENTS", "laurso")
    assert cliente.get("/api/kpis").status_code == 401


def test_cookie_falsificada_no_entra(cliente):
    falsa = URLSafeTimedSerializer("otro-secreto", salt="tesoreria-sesion").dumps({"user": "x"})
    cliente.cookies.set(auth.COOKIE_SESION, falsa, domain="testserver")
    assert cliente.get("/api/kpis").status_code == 401


def test_sin_secreto_de_sesion_no_abre_sesion(cliente, gate):
    gate.delenv("AGENT_SESSION_SECRET")
    assert entrar(cliente).status_code == 503


def test_token_bearer_para_acceso_programatico(cliente, gate):
    gate.setenv("DASHBOARD_TOKEN", "tok-123")
    assert cliente.get("/api/kpis", headers={"Authorization": "Bearer tok-123"}).status_code == 200
    assert cliente.get("/api/kpis", headers={"Authorization": "Bearer otro"}).status_code == 401


def test_sin_secreto_del_portal_el_panel_queda_cerrado(cliente, gate):
    gate.delenv("WF_SSO_SECRET")
    assert cliente.get("/api/kpis").status_code == 401
    assert entrar(cliente).headers["location"] == "/acceso-denegado"
    gate.setenv("ALLOW_OPEN_ACCESS", "1")  # solo desarrollo
    assert cliente.get("/api/kpis").status_code == 200
    assert cliente.get("/api/estado").json()["acceso_abierto"] is True


def test_acciones_exigen_json(cliente):
    entrar(cliente)
    assert cliente.post("/api/ciclo", content="x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert cliente.post("/chat", data={"mensaje": "resumen"}).status_code in (415, 422)


# --- API del panel --------------------------------------------------------------------------------------

def test_indicadores_y_vistas_tras_la_primera_corrida(env, cliente):
    env.correr()
    entrar(cliente)
    k = cliente.get("/api/kpis").json()
    assert {c: k[c] for c in ("total", "aprobados", "rechazados", "duplicados", "no_figura", "dudosos", "pendientes",
                              "ilegibles", "sin_comprobante", "escalados", "conflictos", "errores")} == {
        "total": 9, "aprobados": 2, "rechazados": 3, "duplicados": 1, "no_figura": 1, "dudosos": 2, "pendientes": 1,
        "ilegibles": 1, "sin_comprobante": 1, "escalados": 2, "conflictos": 0, "errores": 0}
    assert {c["ticket_id"] for c in cliente.get("/api/casos", params={"vista": "atencion"}).json()} == {"T-1003", "T-1004"}
    assert {c["ticket_id"] for c in cliente.get("/api/casos", params={"vista": "en_curso"}).json()} == {"T-1006", "T-1008"}
    assert len(cliente.get("/api/casos").json()) == 9
    assert cliente.get("/api/casos", params={"vista": "otra"}).status_code == 422


def test_detalle_del_caso_con_auditoria(env, cliente):
    env.correr()
    entrar(cliente)
    c = cliente.get("/api/casos/T-1001").json()
    assert c["estado"] == "CERRADO" and c["movimiento_fila"] == 6 and c["writeback_ok"] is True
    assert c["comprobante"]["importe"] == "64000.00"
    assert [e["evento"] for e in c["eventos"]] == ["TOMADO", "EXTRAIDO", "VEREDICTO", "WRITEBACK", "TRANSICION"]
    assert "comprobante_json" not in c
    assert cliente.get("/api/casos/T-9999").status_code == 404


def test_health(cliente):
    assert cliente.get("/health").json() == {"ok": True}
    profundo = cliente.get("/health", params={"deep": 1})
    assert profundo.status_code == 503 and profundo.json()["db"] is True and profundo.json()["scheduler"] is False


def test_corrida_manual_sin_scheduler(cliente):
    entrar(cliente)
    assert cliente.post("/api/ciclo", json={}).status_code == 503


# --- Chat local -----------------------------------------------------------------------------------------

def test_chat_responde_con_datos_locales(env, cliente):
    env.correr()
    entrar(cliente)
    preguntar = lambda m: cliente.post("/chat", json={"mensaje": m}).json()["respuesta"]  # noqa: E731
    assert "2 aprobados y 3 rechazados" in preguntar("Resumen de hoy")
    assert "escalado a Tesorería" in preguntar("¿Cuál es el estado del ticket T-1003?")
    assert "T-1006" in preguntar("pendientes")
    assert {"T-1003", "T-1004"} <= set(re.findall(r"T-\d+", preguntar("¿Qué requiere revisión?")))
    assert "No consta ningún caso con el ticket T-9999" in preguntar("ticket T-9999")
    assert preguntar("cuéntame un chiste") == AYUDA
    assert "ninguna corrida programada" in preguntar("¿Cuándo es el próximo ciclo?")  # sin scheduler en el test


def test_chat_formal_sin_voseo(env):
    env.correr()
    for m in ("resumen", "revisión", "pendientes", "echeqs", "conflictos", "errores", "ticket T-1001", "ciclo", "", "hola"):
        assert not _VOSEO.search(responder(env.repo, m, {}))


def test_panel_y_chat_muestran_echeqs(env, cliente):
    env.repo.guardar_caso({
        "thread_id": "T-ECQ-1:0",
        "ticket_id": "T-ECQ-1",
        "estado": "CERRADO",
        "medio_pago": "ECHEQ",
        "veredicto": "CONFIRMADO",
        "accion": "APROBAR",
        "resuelto_por": "agente",
    })
    entrar(cliente)
    assert cliente.get("/api/kpis").json()["echeqs"] == 1
    caso = next(c for c in cliente.get("/api/casos").json() if c["ticket_id"] == "T-ECQ-1")
    assert caso["medio_pago"] == "ECHEQ" and caso["medio_texto"] == "eCheq"
    resp = cliente.post("/chat", json={"mensaje": "¿Cuántos eCheqs hay?"}).json()["respuesta"]
    assert "T-ECQ-1" in resp


# --- Resolución de CONFLICTO ----------------------------------------------------------------------------

@pytest.fixture
def conflicto(env):
    env.correr(conector=HumanoAntesDeAprobar(env.sd.carpeta))
    assert env.caso("T-1001")["estado"] == "CONFLICTO" and "ticket #T-1001" in env.marcas()[6]
    return env


def test_liberar_la_marca_deja_el_pago_libre(conflicto, cliente):
    env = conflicto
    entrar(cliente)
    assert cliente.get("/api/kpis").json()["conflictos"] == 1
    r = cliente.post("/api/casos/T-1001/conflicto", json={"decision": "liberar"})
    assert r.status_code == 200 and r.json()["fila_liberada"] == 6
    assert 6 not in env.marcas()
    assert all(t != "T-1001" for t, _, _ in env.repo.confirmaciones())
    caso = env.caso("T-1001")
    assert (caso["estado"], caso["writeback_ok"], caso["resuelto_por"]) == ("CERRADO", 0, "humano")
    resuelto = [e for e in env.repo.eventos("T-1001") if e["evento"] == "CONFLICTO_RESUELTO"]
    assert len(resuelto) == 1 and "ana@garantizar.test" in resuelto[0]["detalle_json"]
    env.agregar_ticket("T-2000", copia_de="T-1001", creado_en="2026-10-23T09:00:00")
    env.correr()
    assert env.ticket("T-2000")["estado"] == "Aprobado"  # el movimiento volvió a quedar libre
    assert "ticket #T-2000" in env.marcas()[6]


def test_mantener_la_marca_rechaza_otro_pedido_por_el_mismo_pago(conflicto, cliente):
    env = conflicto
    entrar(cliente)
    assert cliente.post("/api/casos/T-1001/conflicto", json={"decision": "mantener"}).status_code == 200
    assert "ticket #T-1001" in env.marcas()[6]
    assert (env.caso("T-1001")["estado"], env.caso("T-1001")["writeback_ok"]) == ("CERRADO", 1)
    env.agregar_ticket("T-2000", copia_de="T-1001", creado_en="2026-10-23T09:00:00")
    env.correr()
    assert env.ticket("T-2000")["estado"] == "Rechazado"
    assert "ticket #T-1001" in env.ticket("T-2000")["historial"][0]["motivo"]


def test_resolver_conflicto_validaciones(conflicto, cliente):
    entrar(cliente)
    assert cliente.post("/api/casos/T-1003/conflicto", json={"decision": "liberar"}).status_code == 409
    assert cliente.post("/api/casos/T-1001/conflicto", json={"decision": "borrar"}).status_code == 422
    with corrida_exclusiva(ruta_bloqueo(conflicto.cfg)):  # una corrida del poll en curso
        r = cliente.post("/api/casos/T-1001/conflicto", json={"decision": "liberar"})
    assert r.status_code == 409 and "corrida" in r.json()["detail"]
    assert conflicto.caso("T-1001")["estado"] == "CONFLICTO"
    assert "ticket #T-1001" in conflicto.marcas()[6]


def test_liberar_reintento_si_la_marca_ya_no_esta(conflicto):
    env = conflicto
    assert liberar_marca(env.cfg, "T-1001") == 6
    assert liberar_marca(env.cfg, "T-1001") is None


def test_liberar_nunca_borra_una_marca_manual(env):
    wb = load_workbook(env.cfg.excel_path)
    ws = wb.active
    control = [c.value for c in ws[1]].index("Control Agente") + 1
    ws.cell(row=7, column=control).value = "ok Juan"
    wb.save(env.cfg.excel_path)
    assert liberar_marca(env.cfg, "ok Juan") is None
    assert env.marcas()[7] == "ok Juan"


# --- Scheduler ------------------------------------------------------------------------------------------

def test_programacion_horaria_en_horario_laboral(env):
    sched = crear_scheduler(env.cfg, Ejecutor(contexto(env), None))
    disparo = sched.get_job(JOB_POLL).trigger
    zona = ZoneInfo(env.cfg.zona_horaria)
    sabado = datetime(2026, 10, 24, 10, 30, tzinfo=zona)
    assert disparo.get_next_fire_time(None, sabado) == datetime(2026, 10, 26, 9, 0, tzinfo=zona)
    viernes_tarde = datetime(2026, 10, 23, 18, 30, tzinfo=zona)
    assert disparo.get_next_fire_time(None, viernes_tarde) == datetime(2026, 10, 26, 9, 0, tzinfo=zona)
    martes = datetime(2026, 10, 27, 11, 5, tzinfo=zona)
    assert disparo.get_next_fire_time(None, martes) == datetime(2026, 10, 27, 12, 0, tzinfo=zona)


def test_ejecutor_registra_la_corrida(env):
    ctx = contexto(env)
    resumen = Ejecutor(ctx, grafo(ctx)).correr("manual")
    assert resumen.procesados == 9
    ultimo = env.repo.ultimo_evento("CICLO")
    assert '"procesados": 9' in ultimo["detalle_json"] and '"origen": "manual"' in ultimo["detalle_json"]


def test_ejecutor_salta_feriados_solo_en_la_programada(env):
    cfg = replace(env.cfg, reglas=Reglas(feriados=frozenset({HOY})))
    ctx = Contexto(cfg=cfg, conector=env.sd, extractor=env.extractor, repo=env.repo, hoy=lambda: HOY)
    ejecutor = Ejecutor(ctx, grafo(ctx))
    assert ejecutor.correr("programado") is None and env.repo.ultimo_evento("CICLO") is None
    assert ejecutor.correr("manual").procesados == 9


def test_ejecutor_con_otra_corrida_en_curso(env):
    ctx = contexto(env)
    with corrida_exclusiva(ruta_bloqueo(env.cfg)):
        assert Ejecutor(ctx, grafo(ctx)).correr() is None
    assert env.repo.ultimo_evento("CICLO_OMITIDO") is not None
    assert env.caso("T-1001") is None


def test_ejecutor_no_propaga_fallos(env, monkeypatch):
    def rompe(*a, **kw):
        raise RuntimeError("service desk caído")

    monkeypatch.setattr("server.scheduler.procesar_cola", rompe)
    ctx = contexto(env)
    ejecutor = Ejecutor(ctx, None)
    assert ejecutor.correr() is None and not ejecutor.en_curso
    assert "service desk caído" in env.repo.ultimo_evento("CICLO_FALLIDO")["detalle_json"]


def test_estado_expone_la_proxima_corrida_con_scheduler(env, gate):
    ctx = contexto(env)
    with TestClient(crear_app(ctx, grafo(ctx)), base_url="https://testserver") as c:
        entrar(c)
        estado = c.get("/api/estado").json()
        assert estado["proxima_corrida"] and estado["servicedesk"] == "mock"
        assert c.get("/health", params={"deep": 1}).json()["scheduler"] is True
    assert not c.app.state.scheduler.running  # se detiene al cerrar la app
