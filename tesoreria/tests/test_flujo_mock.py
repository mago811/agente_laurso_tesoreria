"""Punta a punta de las piezas construidas (sin grafo): ticket simulado → descarga → extracción mock →
matching contra el Excel mock → motivo. Cada escenario sembrado debe dar su veredicto esperado."""
from dataclasses import replace

import pytest

from ai_agents.extractor_mock import MockExtractor
from config import Reglas, cargar_config
from data.excel_io import leer_movimientos
from matching.matcher import verificar
from scripts.sembrar_mock import ESCENARIOS, sembrar
from servicedesk.adapters.mock import MockServiceDesk
from servicedesk.motivos import redactar_motivo


@pytest.fixture(scope="module")
def entorno(tmp_path_factory):
    runtime = tmp_path_factory.mktemp("runtime")
    sembrar(runtime)
    cfg = replace(cargar_config(), runtime_dir=runtime, excel_path=runtime / "mock" / "movimientos_mock.xlsx",
                  excel_hoja=None, excel_fila_encabezado=1)
    sd = MockServiceDesk(runtime / "mock_servicedesk")
    extractor = MockExtractor(runtime / "mock" / "comprobantes_mock.json")
    return cfg, sd, extractor, leer_movimientos(cfg)


@pytest.mark.parametrize("escenario", ESCENARIOS, ids=lambda e: f"{e.ticket}-{e.caso}")
def test_escenario_da_el_veredicto_esperado(entorno, escenario, tmp_path):
    cfg, sd, extractor, movimientos = entorno
    ticket = sd.obtener_ticket(escenario.ticket)
    archivo = sd.descargar_comprobante(ticket, tmp_path)
    if escenario.esperado is None:
        assert archivo is None
        return
    comprobante = extractor.extraer(archivo)
    resultado = verificar(comprobante, movimientos, Reglas(), ticket.id, ticket.creado_en.date())
    assert resultado.veredicto is escenario.esperado, resultado.detalle
    assert redactar_motivo(resultado, comprobante, cobertura_hasta=max(m.fecha for m in movimientos))


def test_ya_confirmado_cita_t0950(entorno, tmp_path):
    cfg, sd, extractor, movimientos = entorno
    ticket = sd.obtener_ticket("T-1002")
    comprobante = extractor.extraer(sd.descargar_comprobante(ticket, tmp_path))
    resultado = verificar(comprobante, movimientos, Reglas(), ticket.id)
    assert "ticket #T-0950" in redactar_motivo(resultado, comprobante)
