import json

import pytest

from servicedesk.adapters.mock import ESTADO_ABIERTO, MockServiceDesk
from servicedesk.connector import Accion


@pytest.fixture
def sd(tmp_path):
    (tmp_path / "comp.pdf").write_bytes(b"%PDF-1.4 mock")
    datos = {"tickets": [
        {"id": "T-1", "solicitante": "ana@empresa", "creado_en": "2026-10-19T10:00:00", "estado": ESTADO_ABIERTO,
         "adjuntos": [{"id": "a1", "nombre": "comp.pdf", "mime": "application/pdf", "archivo": "comp.pdf"}]},
        {"id": "T-2", "solicitante": "bob@empresa", "creado_en": "2026-10-19T11:00:00", "estado": ESTADO_ABIERTO,
         "adjuntos": [{"id": "a2", "nombre": "nota.docx", "mime": "application/msword", "archivo": "nota.docx"}]},
        {"id": "T-3", "solicitante": "eva@empresa", "creado_en": "2026-10-18T09:00:00", "estado": "Aprobado", "adjuntos": []},
    ]}
    (tmp_path / "tickets.json").write_text(json.dumps(datos), encoding="utf-8")
    return MockServiceDesk(tmp_path)


def test_lista_solo_tickets_abiertos(sd):
    assert [t.id for t in sd.listar_pedidos_nuevos()] == ["T-1", "T-2"]


def test_descarga_solo_comprobantes(sd, tmp_path):
    t1, t2 = sd.listar_pedidos_nuevos()
    ruta = sd.descargar_comprobante(t1, tmp_path / "descargas")
    assert ruta.read_bytes().startswith(b"%PDF")
    assert sd.descargar_comprobante(t2, tmp_path / "descargas") is None


def test_comentar_y_transicionar(sd):
    sd.comentar("T-1", "Pago verificado")
    assert sd.transicionar("T-1", Accion.APROBAR, "ok", {ESTADO_ABIERTO})
    t = sd.obtener_ticket("T-1")
    assert t.estado == "Aprobado"
    assert t.actualizado_en is not None


def test_candado_optimista_no_pisa_resolucion_humana(sd):
    assert not sd.transicionar("T-3", Accion.RECHAZAR, "no figura", {ESTADO_ABIERTO})
    assert sd.obtener_ticket("T-3").estado == "Aprobado"
