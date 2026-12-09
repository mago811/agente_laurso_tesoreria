"""Integración del grafo + ciclo de poll para comprobantes eCheq y cheque físico."""
import json
from dataclasses import replace
from datetime import date
from pathlib import Path

from ai_agents.extractor_mock import MockExtractor, huella
from cartera.adapters.mock import MockCarteraEcheqs
from cartera.interfaz import CarteraNoDisponible
from config import cargar_config, reset_config
from data.db import Repositorio
from graph.ciclo import procesar_cola
from graph.conflictos import resolver_conflicto
from graph.graph import abrir_checkpointer, construir_grafo, ruta_checkpoints
from graph.nodes import Contexto
from scripts.sembrar_mock import sembrar_cartera
from servicedesk.adapters.mock import ESTADO_ABIERTO, ESTADOS_RESULTADO, MockServiceDesk
from servicedesk.connector import Accion


def _armar_entorno(tmp_path: Path, echeqs_extra=(), tickets_def=()):
    reset_config()
    cfg = replace(
        cargar_config(),
        runtime_dir=tmp_path,
        db_path=tmp_path / "tesoreria.db",
        excel_path=tmp_path / "mock" / "movimientos_mock.xlsx",
    )
    ruta_cartera = sembrar_cartera(tmp_path / "mock" / "cartera_echeqs.json")
    if echeqs_extra:
        datos = json.loads(ruta_cartera.read_text(encoding="utf-8"))
        datos["echeqs"].extend(echeqs_extra)
        ruta_cartera.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")

    carpeta_sd = tmp_path / "mock_servicedesk"
    carpeta_sd.mkdir(parents=True, exist_ok=True)
    registro = {}
    tickets = []
    for tid, respuesta in tickets_def:
        archivo = carpeta_sd / f"comp_{tid}.pdf"
        archivo.write_bytes(f"%PDF-{tid}".encode("utf-8"))
        registro[huella(archivo)] = {"ticket": tid, "archivo": archivo.name, "respuesta": respuesta}
        tickets.append({
            "id": tid,
            "solicitante": f"solicitante.{tid.lower()}@ficticio.local",
            "creado_en": "2026-10-19T10:00:00",
            "estado": ESTADO_ABIERTO,
            "asunto": f"eCheq {tid}",
            "adjuntos": [{"id": f"adj-{tid}", "nombre": archivo.name, "mime": "application/pdf", "archivo": archivo.name}],
            "comentarios": [],
            "historial": [],
        })
    (carpeta_sd / "tickets.json").write_text(json.dumps({"tickets": tickets}, ensure_ascii=False, indent=2), encoding="utf-8")
    ruta_reg = tmp_path / "mock" / "comprobantes_mock.json"
    ruta_reg.parent.mkdir(parents=True, exist_ok=True)
    ruta_reg.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")

    sd = MockServiceDesk(carpeta_sd)
    ext = MockExtractor(ruta_reg)
    repo = Repositorio(cfg.db_path)
    cartera = MockCarteraEcheqs(ruta_cartera)
    return cfg, sd, ext, repo, cartera


def _correr(cfg, sd, ext, repo, cartera, hoy=date(2026, 10, 23)):
    ctx = Contexto(cfg=cfg, conector=sd, extractor=ext, repo=repo, cartera=cartera, hoy=lambda: hoy)
    app = construir_grafo(ctx, abrir_checkpointer(ruta_checkpoints(cfg.db_path)))
    return procesar_cola(ctx, app)


def _resp_echeq(numero="00012345", cuit="30-71234567-1", importe="$ 120.000,00", fecha="15/10/2026", medio="ECHEQ"):
    return json.dumps({
        "es_comprobante": True,
        "medio_pago": medio,
        "importe": importe,
        "fecha": fecha,
        "numero_echeq": numero,
        "cuit_emisor": cuit,
        "banco": "Banco Ficticio",
        "confianza": {
            "importe": 0.98, "fecha": 0.95, "numero_echeq": 0.96, "cuit_emisor": 0.95, "banco": 0.9,
        },
    })


def test_flujo_echeq_activo_emitido_pendiente_duplicado_repudiado_y_fisico(tmp_path):
    cfg, sd, ext, repo, cartera = _armar_entorno(
        tmp_path,
        tickets_def=[
            ("E-1", _resp_echeq("00012345", "30-71234567-1", "$ 120.000,00")),  # ACTIVO -> aprueba
            ("E-2", _resp_echeq("00012346", "20-12345678-6", "$ 85.500,00")),   # EMITIDO-PENDIENTE -> aprueba
            ("E-3", _resp_echeq("00012345", "30-71234567-1", "$ 120.000,00")),  # duplicado de E-1 -> rechaza
            ("E-4", _resp_echeq("00012347", "30-71234567-1", "$ 42.000,00")),   # REPUDIADO -> escala
            ("E-5", _resp_echeq("9988", "30-71234567-1", "$ 50.000,00", medio="CHEQUE_FISICO")),  # papel -> escala
        ],
    )
    resumen = _correr(cfg, sd, ext, repo, cartera)
    assert (resumen.tickets, resumen.procesados, resumen.errores) == (5, 5, 0)

    assert sd.obtener_ticket("E-1").estado == ESTADOS_RESULTADO[Accion.APROBAR]
    assert sd.obtener_ticket("E-2").estado == ESTADOS_RESULTADO[Accion.APROBAR]
    assert sd.obtener_ticket("E-3").estado == ESTADOS_RESULTADO[Accion.RECHAZAR]
    assert repo.caso("E-3")["confirmado_en_ticket"] == "E-1"
    assert repo.caso("E-4")["estado"] == "ESCALADO"
    assert repo.caso("E-5")["estado"] == "ESCALADO"
    assert repo.caso("E-5")["medio_pago"] == "CHEQUE_FISICO"


def test_echeq_conflicto_liberar_habilita_otro_ticket_y_cartera_caida_es_sistemico(tmp_path):
    cfg, sd, ext, repo, cartera = _armar_entorno(
        tmp_path,
        tickets_def=[("E-10", _resp_echeq("00012345", "30-71234567-1", "$ 120.000,00"))],
    )

    class CarteraCaida(MockCarteraEcheqs):
        def listar_recibidos(self, desde=None):
            raise CarteraNoDisponible("caída simulada")

    # Cartera caída -> ERROR sistémico (errores_tecnicos sigue en 0)
    _correr(cfg, sd, ext, repo, CarteraCaida(tmp_path / "mock" / "cartera_echeqs.json"))
    assert repo.caso("E-10")["estado"] == "ERROR"

    # Vuelve la cartera pero un humano aprueba justo antes del transicionar -> CONFLICTO
    class SDQuePierdeCarrera(MockServiceDesk):
        def transicionar(self, ticket_id, accion, motivo, estados_esperados):
            return False

    _correr(cfg, SDQuePierdeCarrera(sd.carpeta), ext, repo, cartera)
    assert repo.caso("E-10")["estado"] == "CONFLICTO"
    assert repo.confirmaciones_echeq()  # la marca quedó registrada

    # Liberar desde el panel borra confirmaciones_echeq y cierra el caso
    ctx = Contexto(cfg=cfg, conector=sd, extractor=ext, repo=repo, cartera=cartera)
    resolver_conflicto(ctx, "E-10", "liberar", usuario="laureano")
    assert repo.caso("E-10")["estado"] == "CERRADO"
    assert repo.confirmaciones_echeq() == {}
