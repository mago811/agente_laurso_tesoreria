"""Modelos del dominio de verificación: movimiento del Excel, comprobante extraído y resultado."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cartera.interfaz import EcheqRecibido


class MedioPago(str, Enum):
    TRANSFERENCIA = "TRANSFERENCIA"
    ECHEQ = "ECHEQ"
    CHEQUE_FISICO = "CHEQUE_FISICO"
    DESCONOCIDO = "DESCONOCIDO"


class Veredicto(str, Enum):
    CONFIRMADO = "CONFIRMADO"
    NO_FIGURA = "NO_FIGURA"
    YA_CONFIRMADO = "YA_CONFIRMADO"
    DUDOSO = "DUDOSO"
    PENDIENTE = "PENDIENTE"
    ILEGIBLE = "ILEGIBLE"


@dataclass(frozen=True)
class Movimiento:
    """Una fila del Excel de movimientos. `fila` es el número de fila real en la hoja."""

    fila: int
    fecha: date
    importe: Decimal
    contraparte: str = ""
    cbu: str = ""
    referencia: str = ""
    control: str = ""

    @property
    def marcado(self) -> bool:
        return bool(self.control.strip())


@dataclass(frozen=True)
class Comprobante:
    """Datos extraídos del comprobante. `confianza` va por campo (0..1)."""

    importe: Decimal | None = None
    fecha: date | None = None
    referencia: str = ""
    contraparte: str = ""
    cbu_cuenta: str = ""
    banco: str = ""
    medio_pago: MedioPago = MedioPago.DESCONOCIDO
    numero_echeq: str = ""
    id_echeq: str = ""
    cuit_emisor: str = ""
    fecha_pago: date | None = None
    confianza: dict[str, float] = field(default_factory=dict)


@dataclass
class ResultadoMatch:
    veredicto: Veredicto
    movimiento: Movimiento | None = None
    candidatos: list[Movimiento] = field(default_factory=list)
    echeq: EcheqRecibido | None = None
    candidatos_echeq: list[EcheqRecibido] = field(default_factory=list)
    confirmado_en_ticket: str | None = None
    diferencia: Decimal | None = None
    # ILEGIBLE: campos mínimos ausentes o con confianza baja ("importe", "cbu_cuenta o contraparte").
    faltan: list[str] = field(default_factory=list)
    detalle: str = ""
