"""Configuración del agente, leída de variables de entorno (archivo .env local).

Nada se evalúa en import-time: todo pasa por `cargar_config()` (cacheada) y
`reset_config()` la invalida (tests / recarga).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class ColumnasExcel:
    """Encabezados del Excel de movimientos (se buscan por nombre, sin distinguir mayúsculas)."""

    fecha: str = "Fecha"
    importe: str = "Importe"
    contraparte: str = "Contraparte"
    cbu: str = "CBU"
    referencia: str = "Referencia"
    control: str = "Control Agente"


@dataclass(frozen=True)
class Reglas:
    """Reglas de negocio del matching (spec §6 y §10)."""

    ventana_dias_habiles: int = 3
    # 0 = importe exacto al centavo (default del spec).
    tolerancia_importe: Decimal = Decimal("0.00")
    # Diferencia hasta este % → no descarta, degrada a DUDOSO. [VERIFICAR] NOTES §Reglas.
    diferencia_dudoso_pct: Decimal = Decimal("2")
    # El Excel "cubre" el período si tiene movimientos >= fecha_pago + N hábiles. Decisión 2026-12-07: 1 día.
    frescura_dias_habiles: int = 1
    frescura_echeq_dias_habiles: int = 1
    dias_pendiente_max: int = 5
    confianza_minima: float = 0.7
    # creditos | debitos | ambos — qué signo de movimiento se compara. Default seguro para cobros:
    # nunca confirmar un cobro contra un débito del mismo importe. [ABIERTO] NOTES §12.
    signo: str = "creditos"
    feriados: frozenset[date] = field(default_factory=frozenset)


_ESTADOS_RECIBIDO_DEFAULT = frozenset({
    "EMITIDO-PENDIENTE", "ACTIVO", "ACTIVO-PENDIENTE", "CUSTODIA", "DEPOSITADO", "PAGADO", "ENDOSADO",
})
_ESTADOS_INVALIDOS_DEFAULT = frozenset({"REPUDIADO", "ANULADO", "RECHAZADO"})


@dataclass(frozen=True)
class Config:
    excel_path: Path
    excel_hoja: str | None
    excel_fila_encabezado: int
    columnas: ColumnasExcel
    reglas: Reglas
    servicedesk_kind: str
    servicedesk_base_url: str
    servicedesk_token: str = field(repr=False)
    servicedesk_queue: str
    runtime_dir: Path
    db_path: Path
    extractor_kind: str
    openai_api_key: str = field(repr=False)
    openai_model: str
    # CBU/CVU/alias de las cuentas del propio tenant: nunca prueban la identidad del pagador.
    cuentas_propias: frozenset[str]
    tenant_nombre: str
    # Poll horario en horario laboral (spec §1). Sintaxis cron de APScheduler: días "mon-fri", horas "9-18".
    poll_dias: str = "mon-fri"
    poll_horas: str = "9-18"
    poll_minuto: int = 0
    zona_horaria: str = "America/Argentina/Buenos_Aires"
    # Corte de una corrida: lo que queda sigue en la cola para la siguiente (L14). Menor que la cadencia.
    poll_presupuesto_s: int = 2700
    servidor_host: str = "127.0.0.1"
    servidor_puerto: int = 8800
    portal_url: str = ""
    # CUITs del propio tenant (11 dígitos): nunca prueban la identidad del emisor de un eCheq.
    cuits_propios: frozenset[str] = field(default_factory=frozenset)
    cartera_kind: str = "mock"
    cartera_estados_recibido: frozenset[str] = field(default_factory=lambda: _ESTADOS_RECIBIDO_DEFAULT)
    cartera_estados_invalidos: frozenset[str] = field(default_factory=lambda: _ESTADOS_INVALIDOS_DEFAULT)


def _env(nombre: str, default: str = "") -> str:
    return os.environ.get(nombre, default).strip()


def _lista(texto: str) -> frozenset[str]:
    return frozenset(v.strip() for v in texto.split(",") if v.strip())


def _feriados(texto: str) -> frozenset[date]:
    return frozenset(date.fromisoformat(f.strip()) for f in texto.split(",") if f.strip())


@lru_cache(maxsize=1)
def cargar_config() -> Config:
    load_dotenv(BASE_DIR / ".env")
    runtime_dir = Path(_env("RUNTIME_DIR") or BASE_DIR / "runtime")
    columnas = ColumnasExcel(
        fecha=_env("EXCEL_COL_FECHA", ColumnasExcel.fecha),
        importe=_env("EXCEL_COL_IMPORTE", ColumnasExcel.importe),
        contraparte=_env("EXCEL_COL_CONTRAPARTE", ColumnasExcel.contraparte),
        cbu=_env("EXCEL_COL_CBU", ColumnasExcel.cbu),
        referencia=_env("EXCEL_COL_REFERENCIA", ColumnasExcel.referencia),
        control=_env("EXCEL_CONTROL_COL", ColumnasExcel.control),
    )
    reglas = Reglas(
        ventana_dias_habiles=int(_env("REGLA_VENTANA_DIAS_HABILES", "3")),
        tolerancia_importe=Decimal(_env("REGLA_TOLERANCIA_IMPORTE", "0.00")),
        diferencia_dudoso_pct=Decimal(_env("REGLA_DIFERENCIA_DUDOSO_PCT", "2")),
        frescura_dias_habiles=int(_env("REGLA_FRESCURA_DIAS_HABILES", "1")),
        frescura_echeq_dias_habiles=int(_env("REGLA_ECHEQ_FRESCURA_DIAS_HABILES", "1")),
        dias_pendiente_max=int(_env("REGLA_DIAS_PENDIENTE_MAX", "5")),
        confianza_minima=float(_env("REGLA_CONFIANZA_MINIMA", "0.7")),
        signo=_env("REGLA_SIGNO_MOVIMIENTO", "creditos").lower(),
        feriados=_feriados(_env("FERIADOS")),
    )
    return Config(
        excel_path=Path(_env("EXCEL_PATH") or runtime_dir / "mock" / "movimientos_mock.xlsx"),
        excel_hoja=_env("EXCEL_HOJA") or None,
        excel_fila_encabezado=int(_env("EXCEL_FILA_ENCABEZADO", "1")),
        columnas=columnas,
        reglas=reglas,
        servicedesk_kind=_env("SERVICEDESK_KIND", "mock").lower(),
        servicedesk_base_url=_env("SERVICEDESK_BASE_URL"),
        servicedesk_token=_env("SERVICEDESK_TOKEN"),
        servicedesk_queue=_env("SERVICEDESK_QUEUE"),
        runtime_dir=runtime_dir,
        db_path=Path(_env("DB_PATH") or runtime_dir / "tesoreria.db"),
        extractor_kind=_env("EXTRACTOR_KIND", "openai").lower(),
        openai_api_key=_env("OPENAI_API_KEY"),
        openai_model=_env("OPENAI_MODEL", "gpt-4o"),
        cuentas_propias=_lista(_env("CUENTAS_PROPIAS")),
        cuits_propios=frozenset("".join(ch for ch in v if ch.isdigit()) for v in _lista(_env("CUITS_PROPIOS")) if any(ch.isdigit() for ch in v)),
        cartera_kind=_env("CARTERA_KIND", "mock").lower(),
        cartera_estados_recibido=frozenset(v.upper() for v in _lista(_env("CARTERA_ESTADOS_RECIBIDO"))) or _ESTADOS_RECIBIDO_DEFAULT,
        cartera_estados_invalidos=frozenset(v.upper() for v in _lista(_env("CARTERA_ESTADOS_INVALIDOS"))) or _ESTADOS_INVALIDOS_DEFAULT,
        tenant_nombre=_env("TENANT_NOMBRE", "Garantizar"),
        poll_dias=_env("POLL_DIAS", "mon-fri"),
        poll_horas=_env("POLL_HORAS", "9-18"),
        poll_minuto=int(_env("POLL_MINUTO", "0")),
        zona_horaria=_env("ZONA_HORARIA", "America/Argentina/Buenos_Aires"),
        poll_presupuesto_s=int(_env("POLL_PRESUPUESTO_S", "2700")),
        servidor_host=_env("SERVIDOR_HOST", "127.0.0.1"),
        servidor_puerto=int(_env("SERVIDOR_PUERTO", "8800")),
        portal_url=_env("PORTAL_URL"),
    )


def reset_config() -> None:
    cargar_config.cache_clear()
