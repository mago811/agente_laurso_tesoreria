import json
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from cartera.adapters.mock import MockCarteraEcheqs
from cartera.factory import crear_cartera
from cartera.interfaz import CarteraError, CarteraNoDisponible
from config import cargar_config, reset_config
from scripts.sembrar_mock import sembrar_cartera


def test_mock_cartera_lee_y_filtra_por_fecha(tmp_path):
    ruta = sembrar_cartera(tmp_path / "cartera_echeqs.json")
    cartera = MockCarteraEcheqs(ruta)

    todos = cartera.listar_recibidos()
    assert len(todos) == 3
    assert todos[0].numero == "00012345"
    assert todos[0].cuit_emisor == "30712345671"
    assert todos[0].importe == Decimal("120000.00")
    assert todos[0].estado == "ACTIVO"
    assert todos[1].estado == "EMITIDO-PENDIENTE"
    assert cartera.actualizada_hasta() == datetime(2026, 10, 23, 18, 0, 0)

    recientes = cartera.listar_recibidos(desde=date(2026, 10, 18))
    assert [e.id_echeq for e in recientes] == ["ECQ-MOCK-002", "ECQ-MOCK-003"]


def test_mock_cartera_falla_como_sistema_si_falta_o_es_invalida(tmp_path):
    faltante = MockCarteraEcheqs(tmp_path / "no_existe.json")
    with pytest.raises(CarteraNoDisponible):
        faltante.listar_recibidos()

    rota = tmp_path / "rota.json"
    rota.write_text("{json roto", encoding="utf-8")
    with pytest.raises(CarteraNoDisponible):
        MockCarteraEcheqs(rota).listar_recibidos()

    fecha_mala = tmp_path / "fecha.json"
    fecha_mala.write_text(json.dumps({"actualizada_hasta": "no-es-fecha", "echeqs": []}), encoding="utf-8")
    with pytest.raises(CarteraNoDisponible):
        MockCarteraEcheqs(fecha_mala).actualizada_hasta()


def test_factory_cartera_y_config_estados(tmp_path, monkeypatch):
    cfg = SimpleNamespace(cartera_kind="mock", runtime_dir=tmp_path)
    assert isinstance(crear_cartera(cfg), MockCarteraEcheqs)

    with pytest.raises(CarteraError, match="no soportado"):
        crear_cartera(SimpleNamespace(cartera_kind="interapis", runtime_dir=tmp_path))

    monkeypatch.setenv("CARTERA_ESTADOS_RECIBIDO", "ACTIVO, EMITIDO-PENDIENTE")
    reset_config()
    try:
        cargada = cargar_config()
        assert cargada.cartera_estados_recibido == frozenset({"ACTIVO", "EMITIDO-PENDIENTE"})
        assert cargada.reglas.frescura_echeq_dias_habiles == 1
    finally:
        reset_config()
