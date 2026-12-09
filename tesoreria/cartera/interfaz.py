"""Interfaz de la fuente de cartera de eCheqs recibidos (diseño §4).

Solo lectura: a diferencia del Excel de transferencias, la cartera de un banco/Interbanking no se
marca; la deduplicación vive en la base local. Un fallo de acceso es `CarteraNoDisponible`
(error de sistema: reintento sin contar para el escalado).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


class CarteraError(Exception):
    """Error base al consultar la cartera de eCheqs."""


class CarteraNoDisponible(CarteraError):
    """Fuente inaccesible, faltante o ilegible: reintento del sistema."""


@dataclass(frozen=True)
class EcheqRecibido:
    """Un eCheq presente en la cartera de recibidos."""

    numero: str
    cuit_emisor: str
    importe: Decimal
    estado: str
    id_echeq: str = ""
    fecha_emision: date | None = None
    fecha_pago: date | None = None
    banco: str = ""


class CarteraEcheqs(ABC):
    """Contrato para adaptadores de cartera (mock, archivo exportado, InterAPIs)."""

    @abstractmethod
    def listar_recibidos(self, desde: date | None = None) -> list[EcheqRecibido]:
        """Devuelve los eCheqs en cartera (opcionalmente filtrados por fecha de emisión >= desde)."""

    @abstractmethod
    def actualizada_hasta(self) -> datetime | None:
        """Instante hasta el cual la fuente refleja la cartera (para el guardrail de frescura)."""
