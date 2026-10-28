"""Grafo + ciclo de poll sobre el entorno mock sembrado. Cada corrida reconstruye el grafo sobre el mismo
archivo de checkpoints, como un reinicio del servicio entre polls."""
import json
from dataclasses import dataclass, replace
from datetime import date, datetime
from itertools import chain, repeat

import pytest
from openpyxl import load_workbook

from ai_agents.extractor import ExtractorError
from ai_agents.extractor_mock import MockExtractor
from config import Reglas, cargar_config
from data.db import Repositorio
from data.excel_io import ExcelNoDisponible, leer_movimientos
from graph.ciclo import CicloEnCurso, corrida_exclusiva, hilo, procesar_cola, ronda_de
from graph.graph import abrir_checkpointer, construir_grafo, ruta_checkpoints
from graph.nodes import MAX_ERRORES_TECNICOS, Contexto
from scripts.sembrar_mock import sembrar
from servicedesk.adapters.mock import ESTADO_ABIERTO, MockServiceDesk
from servicedesk.connector import Accion

HOY = date(2026, 10, 23)


@dataclass
class Entorno:
    cfg: object
    sd: MockServiceDesk
    extractor: object
    repo: Repositorio

    def correr(self, hoy=HOY, conector=None, extractor=None, **kw):
        ctx = Contexto(cfg=self.cfg, conector=conector or self.sd, extractor=extractor or self.extractor,
                       repo=self.repo, hoy=lambda: hoy)
        app = construir_grafo(ctx, abrir_checkpointer(ruta_checkpoints(self.cfg.db_path)))
        return procesar_cola(ctx, app, **kw)

    def tickets(self) -> dict:
        return json.loads(self.sd.archivo.read_text(encoding="utf-8"))

    def ticket(self, ticket_id) -> dict:
        return next(t for t in self.tickets()["tickets"] if t["id"] == ticket_id)

    def editar_ticket(self, ticket_id, **cambios) -> None:
        datos = self.tickets()
        next(t for t in datos["tickets"] if t["id"] == ticket_id).update(cambios)
        self.sd.archivo.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")

    def agregar_ticket(self, ticket_id, copia_de: str, creado_en: str) -> None:
        origen = self.ticket(copia_de)["adjuntos"][0]
        datos = self.tickets()
        datos["tickets"].append({"id": ticket_id, "solicitante": "otro@ficticio.local", "creado_en": creado_en,
                                 "estado": ESTADO_ABIERTO, "adjuntos": [dict(origen, id=f"adj-{ticket_id}")],
                                 "comentarios": [], "historial": []})
        self.sd.archivo.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")

    def marcas(self) -> dict[int, str]:
        return {m.fila: m.control for m in leer_movimientos(self.cfg) if m.control}

    def caso(self, ticket_id) -> dict:
        return self.repo.caso(ticket_id)


@pytest.fixture
def env(tmp_path):
    sembrar(tmp_path)
    cfg = replace(cargar_config(), runtime_dir=tmp_path, excel_path=tmp_path / "mock" / "movimientos_mock.xlsx",
                  excel_hoja=None, excel_fila_encabezado=1, db_path=tmp_path / "tesoreria.db", reglas=Reglas(),
                  cuentas_propias=frozenset())
    return Entorno(cfg, MockServiceDesk(tmp_path / "mock_servicedesk"),
                   MockExtractor(tmp_path / "mock" / "comprobantes_mock.json"), Repositorio(cfg.db_path))


ESPERADO = {
    "T-1001": ("Aprobado", "CERRADO", "CONFIRMADO"),
    "T-1002": ("Rechazado", "CERRADO", "YA_CONFIRMADO"),
    "T-1003": (ESTADO_ABIERTO, "ESCALADO", "DUDOSO"),
    "T-1004": (ESTADO_ABIERTO, "ESCALADO", "DUDOSO"),
    "T-1005": ("Rechazado", "CERRADO", "NO_FIGURA"),
    "T-1006": (ESTADO_ABIERTO, "PENDIENTE", "PENDIENTE"),
    "T-1007": ("Rechazado", "CERRADO", "ILEGIBLE"),
    "T-1008": (ESTADO_ABIERTO, "ESPERANDO_COMPROBANTE", None),
    "T-1009": ("Aprobado", "CERRADO", "CONFIRMADO"),
}


def test_primera_corrida_resuelve_cada_escenario(env):
    resumen = env.correr()
    assert (resumen.tickets, resumen.procesados, resumen.errores) == (9, 9, 0)
    for ticket_id, (estado_ticket, estado_caso, veredicto) in ESPERADO.items():
        assert env.ticket(ticket_id)["estado"] == estado_ticket, ticket_id
        assert (env.caso(ticket_id)["estado"], env.caso(ticket_id)["veredicto"]) == (estado_caso, veredicto), ticket_id
    marcas = env.marcas()
    assert "ticket #T-1001" in marcas[6] and "ticket #T-1009" in marcas[11] and "ticket #T-0950" in marcas[5]
    assert len(marcas) == 3
    assert "ticket #T-0950" in env.ticket("T-1002")["historial"][0]["motivo"]
    for escalado_o_espera in ("T-1003", "T-1004", "T-1006", "T-1008"):
        assert len(env.ticket(escalado_o_espera)["comentarios"]) == 1


def test_segunda_corrida_es_idempotente(env):
    env.correr()
    antes = env.tickets()
    marcas = env.marcas()
    resumen = env.correr()
    assert (resumen.tickets, resumen.omitidos, resumen.procesados) == (4, 2, 2)  # escalados omitidos
    assert env.tickets() == antes  # ni comentarios repetidos ni transiciones nuevas
    assert env.marcas() == marcas
    assert env.caso("T-1006")["reintentos"] == 1


def test_pendiente_se_confirma_cuando_se_carga_el_excel(env):
    env.correr()
    wb = load_workbook(env.cfg.excel_path)
    ws = wb.active
    ws.append([datetime(2026, 10, 22), "Banco Nación", "Transferencia recibida", 56780.00, "Vidriería Mendoza SA",
               "0110012330002211009988", "94410", None])
    wb.save(env.cfg.excel_path)
    env.correr()
    assert env.ticket("T-1006")["estado"] == "Aprobado"
    assert "ticket #T-1006" in env.marcas()[17]


def test_pendiente_vencido_escala_a_tesoreria(env):
    env.correr()
    env.correr(hoy=date(2026, 11, 10))
    assert env.caso("T-1006")["estado"] == "ESCALADO"
    assert env.ticket("T-1006")["estado"] == ESTADO_ABIERTO
    assert "días hábiles" in env.ticket("T-1006")["comentarios"][-1]["texto"]


def test_sin_comprobante_retoma_al_adjuntarlo(env):
    env.correr()
    adjunto = env.ticket("T-1001")["adjuntos"][0]
    env.editar_ticket("T-1008", adjuntos=[dict(adjunto, id="adj-nuevo")])
    env.correr()
    # Es el mismo comprobante que ya aprobó T-1001: se rechaza como duplicado.
    assert env.ticket("T-1008")["estado"] == "Rechazado"
    assert "ticket #T-1001" in env.ticket("T-1008")["historial"][0]["motivo"]
    assert len(env.ticket("T-1008")["comentarios"]) == 1  # el aviso de "sin comprobante" no se repitió


def test_dos_pedidos_por_el_mismo_pago_en_la_misma_corrida(env):
    env.agregar_ticket("T-1010", copia_de="T-1001", creado_en="2026-10-09T15:00:00")
    env.correr()
    assert env.ticket("T-1001")["estado"] == "Aprobado"
    assert env.ticket("T-1010")["estado"] == "Rechazado"
    assert env.caso("T-1010")["confirmado_en_ticket"] == "T-1001"


class ConectorQueFallaAlAprobar(MockServiceDesk):
    def transicionar(self, ticket_id, accion, motivo, estados_esperados):
        if ticket_id == "T-1001":
            raise ConnectionError("service desk caído")
        return super().transicionar(ticket_id, accion, motivo, estados_esperados)


def test_corte_entre_la_marca_y_la_aprobacion_no_duplica_L14(env):
    env.correr(conector=ConectorQueFallaAlAprobar(env.sd.carpeta))
    assert env.caso("T-1001")["estado"] == "ERROR"
    assert env.ticket("T-1001")["estado"] == ESTADO_ABIERTO
    assert "ticket #T-1001" in env.marcas()[6]  # la marca quedó escrita antes de la transición
    env.correr()
    assert env.ticket("T-1001")["estado"] == "Aprobado"
    assert env.caso("T-1001")["veredicto"] == "CONFIRMADO"  # reanudación, no YA_CONFIRMADO
    assert list(env.marcas().values()).count(env.marcas()[6]) == 1


class HumanoResuelveAlListar(MockServiceDesk):
    """Una persona rechaza T-1001 justo después de que el agente listó la cola."""

    def listar_pedidos_nuevos(self):
        tickets = super().listar_pedidos_nuevos()
        super().transicionar("T-1001", Accion.RECHAZAR, "humano", self.estados_pendientes)
        return tickets


def test_no_pisa_una_resolucion_humana_ni_marca_el_excel(env):
    env.correr(conector=HumanoResuelveAlListar(env.sd.carpeta))
    assert env.ticket("T-1001")["estado"] == "Rechazado"
    assert len(env.ticket("T-1001")["historial"]) == 1
    assert 6 not in env.marcas()
    assert env.caso("T-1001")["estado"] == "CERRADO"


class HumanoAntesDeAprobar(MockServiceDesk):
    def transicionar(self, ticket_id, accion, motivo, estados_esperados):
        if ticket_id == "T-1001" and motivo != "humano":
            super().transicionar(ticket_id, Accion.RECHAZAR, "humano", estados_esperados)
        return super().transicionar(ticket_id, accion, motivo, estados_esperados)


def test_resolucion_humana_tras_la_marca_queda_en_conflicto(env):
    env.correr(conector=HumanoAntesDeAprobar(env.sd.carpeta))
    assert env.ticket("T-1001")["estado"] == "Rechazado"
    assert env.caso("T-1001")["estado"] == "CONFLICTO"
    assert any(e["evento"] == "CONFLICTO" for e in env.repo.eventos("T-1001"))
    env.correr()
    assert env.caso("T-1001")["estado"] == "CONFLICTO"  # la reconciliación no lo oculta


def test_excel_bloqueado_al_marcar_reintenta_sin_aprobar(env, monkeypatch):
    def bloqueado(*a, **kw):
        raise ExcelNoDisponible("abierto en Excel")

    monkeypatch.setattr("graph.nodes.marcar_confirmado", bloqueado)
    for _ in range(MAX_ERRORES_TECNICOS + 1):  # un Excel bloqueado no escala tickets: es un fallo del sistema
        env.correr()
    assert env.caso("T-1001")["estado"] == "ERROR"
    assert env.ticket("T-1001")["estado"] == ESTADO_ABIERTO
    assert env.ticket("T-1001")["comentarios"] == []
    monkeypatch.undo()
    env.correr()
    assert env.ticket("T-1001")["estado"] == "Aprobado"


class ExtractorCaido:
    def extraer(self, archivo):
        raise ExtractorError("cuota agotada")


def test_errores_tecnicos_repetidos_escalan_sin_rechazar(env):
    for _ in range(MAX_ERRORES_TECNICOS):
        env.correr(extractor=ExtractorCaido())
    assert env.caso("T-1001")["estado"] == "ESCALADO"
    assert env.ticket("T-1001")["estado"] == ESTADO_ABIERTO
    assert "varios intentos" in env.ticket("T-1001")["comentarios"][-1]["texto"]


def test_reconcilia_un_escalado_que_resolvio_tesoreria(env):
    env.correr()
    env.editar_ticket("T-1003", estado="Aprobado")
    resumen = env.correr()
    assert resumen.reconciliados == 1
    assert env.caso("T-1003")["estado"] == "CERRADO"
    assert env.repo.eventos("T-1003")[-1]["evento"] == "RESUELTO_FUERA"


def test_ticket_reabierto_con_otro_comprobante_se_procesa_de_nuevo(env):
    env.correr()
    otro = env.ticket("T-1005")["adjuntos"][0]
    env.editar_ticket("T-1007", estado=ESTADO_ABIERTO, adjuntos=[dict(otro, id="adj-reenvio")])
    resumen = env.correr()
    assert resumen.reabiertos == 1
    caso = env.caso("T-1007")
    assert caso["thread_id"] == "tesoreria:T-1007#r1"
    assert caso["veredicto"] == "NO_FIGURA"


def test_auditoria_y_espejo_de_confirmaciones(env):
    env.correr()
    eventos = [e["evento"] for e in env.repo.eventos("T-1001")]
    assert eventos == ["TOMADO", "EXTRAIDO", "VEREDICTO", "WRITEBACK", "TRANSICION"]
    with env.repo._con() as con:
        fila = con.execute("SELECT fila, importe FROM confirmaciones WHERE ticket_id = 'T-1001'").fetchone()
    assert tuple(fila) == (6, "64000.00")


def test_presupuesto_de_tiempo_corta_la_corrida(env):
    reloj = chain([0, 0], repeat(100)).__next__
    resumen = env.correr(presupuesto_s=60, reloj=reloj)
    assert resumen.interrumpido and resumen.procesados == 1


def test_hilos_sin_ambiguedad_entre_tickets():
    assert hilo("T-1") == "tesoreria:T-1" and hilo("T-1", 2) == "tesoreria:T-1#r2"
    assert ronda_de("REQ-r5", hilo("REQ-r5", 1)) == 1
    assert hilo("REQ-r5", ronda_de("REQ-r5", hilo("REQ-r5")) + 1) != hilo("REQ-r6")


# --- Hallazgos de la revisión independiente -----------------------------------------------------------

def _borrar_marca(env, fila):
    wb = load_workbook(env.cfg.excel_path)
    ws = wb.active
    ws.cell(row=fila, column=8).value = None  # cell(value=None) no borra: openpyxl ignora None
    wb.save(env.cfg.excel_path)
    assert fila not in env.marcas()


def test_marca_perdida_en_el_excel_no_permite_reaprobar_el_pago(env):
    env.correr()
    _borrar_marca(env, 6)  # p. ej. conflicto de sincronización de OneDrive
    env.agregar_ticket("T-2001", copia_de="T-1001", creado_en="2026-10-23T09:00:00")
    env.correr()
    assert env.ticket("T-2001")["estado"] == "Rechazado"
    assert env.caso("T-2001")["confirmado_en_ticket"] == "T-1001"
    assert any(e["evento"] == "MARCA_AUSENTE_EN_EXCEL" for e in env.repo.eventos("T-2001"))


def test_marca_perdida_y_reanudacion_del_mismo_ticket_reescribe_la_marca(env):
    env.correr(conector=ConectorQueFallaAlAprobar(env.sd.carpeta))
    _borrar_marca(env, 6)
    env.correr()
    assert env.ticket("T-1001")["estado"] == "Aprobado"
    assert "ticket #T-1001" in env.marcas()[6]


def test_marca_huerfana_tras_rechazo_humano_queda_en_conflicto_y_no_rechaza_otros(env):
    env.correr(conector=ConectorQueFallaAlAprobar(env.sd.carpeta))
    env.editar_ticket("T-1001", estado="Rechazado")  # una persona lo rechaza antes del próximo poll
    env.correr()
    assert env.caso("T-1001")["estado"] == "CONFLICTO"
    env.agregar_ticket("T-2000", copia_de="T-1001", creado_en="2026-10-23T09:00:00")
    env.correr()
    assert env.ticket("T-2000")["estado"] == ESTADO_ABIERTO  # escalado, no rechazado como duplicado
    assert env.caso("T-2000")["estado"] == "ESCALADO"
    assert "pendiente de revisión" in env.ticket("T-2000")["comentarios"][-1]["texto"]


def test_ticket_aprobado_que_vuelve_a_la_cola_no_se_reaprueba(env):
    env.correr()
    env.editar_ticket("T-1001", estado=ESTADO_ABIERTO)
    env.correr()
    assert len(env.ticket("T-1001")["historial"]) == 1
    assert env.caso("T-1001")["estado"] == "ESCALADO"
    assert "ya se aprobó" in env.ticket("T-1001")["comentarios"][-1]["texto"]
    env.correr()
    assert len(env.ticket("T-1001")["comentarios"]) == 1


class TicketIlegibleUnaVez(MockServiceDesk):
    def obtener_ticket(self, ticket_id):
        return None if ticket_id == "T-1008" else super().obtener_ticket(ticket_id)


def test_lectura_fallida_del_ticket_no_lo_cierra_ni_repite_comentarios(env):
    env.correr()
    env.correr(conector=TicketIlegibleUnaVez(env.sd.carpeta))
    assert env.caso("T-1008")["estado"] == "ERROR"
    env.correr()
    assert env.caso("T-1008")["estado"] == "ESPERANDO_COMPROBANTE"
    assert len(env.ticket("T-1008")["comentarios"]) == 1
    assert not any(e["evento"] == "REABIERTO" for e in env.repo.eventos("T-1008"))


def test_no_corren_dos_ciclos_a_la_vez(env):
    with corrida_exclusiva(env.cfg.runtime_dir / "ciclo.lock"):
        with pytest.raises(CicloEnCurso):
            env.correr()
    assert env.correr().procesados == 9  # liberado el bloqueo, corre normal


class ConectorCaidoAlReconciliar(MockServiceDesk):
    def obtener_ticket(self, ticket_id):
        if ticket_id == "T-1003":
            raise ConnectionError("timeout")
        return super().obtener_ticket(ticket_id)


def test_reconciliacion_sigue_si_falla_un_caso(env):
    env.correr()
    env.editar_ticket("T-1003", estado="Aprobado")
    env.editar_ticket("T-1004", estado="Rechazado")
    resumen = env.correr(conector=ConectorCaidoAlReconciliar(env.sd.carpeta))
    assert resumen.reconciliados == 1
    assert env.caso("T-1004")["estado"] == "CERRADO" and env.caso("T-1003")["estado"] == "ESCALADO"
