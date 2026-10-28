"""Interfaz del conector de service desk (spec §1). Cada plataforma la implementa en `adapters/`.

El agente no envía correos: transicionar el ticket hace que la plataforma notifique
adelante (aprobado) o atrás (rechazado).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path


class Accion(str, Enum):
    APROBAR = "APROBAR"
    RECHAZAR = "RECHAZAR"


@dataclass(frozen=True)
class Adjunto:
    id: str
    nombre: str
    mime: str


@dataclass(frozen=True)
class Ticket:
    id: str
    url: str
    solicitante: str
    creado_en: datetime
    estado: str
    adjuntos: tuple[Adjunto, ...] = field(default_factory=tuple)
    actualizado_en: datetime | None = None


MIMES_COMPROBANTE = ("application/pdf", "image/png", "image/jpeg", "image/webp")


def es_comprobante(adjunto: Adjunto) -> bool:
    return adjunto.mime.lower() in MIMES_COMPROBANTE


class ServiceDeskConnector(ABC):
    # Estados de la plataforma que significan "pendiente de Tesorería": los únicos desde los que el agente
    # transiciona (candado optimista, L13). Cada adaptador los fija según el mapeo de estados (NOTES §1).
    estados_pendientes: frozenset[str] = frozenset()

    @abstractmethod
    def listar_pedidos_nuevos(self) -> list[Ticket]:
        """Tickets abiertos de la cola de tesorería, pendientes de resolución."""

    @abstractmethod
    def obtener_ticket(self, ticket_id: str) -> Ticket | None:
        """Estado actual de un ticket (para re-verificar pendientes y el candado optimista)."""

    @abstractmethod
    def descargar_comprobante(self, ticket: Ticket, destino: Path) -> Path | None:
        """Baja el primer adjunto que sea comprobante (PDF/imagen) a `destino`. None si no hay."""

    @abstractmethod
    def comentar(self, ticket_id: str, texto: str) -> None:
        ...

    @abstractmethod
    def transicionar(self, ticket_id: str, accion: Accion, motivo: str, estados_esperados: Collection[str]) -> bool:
        """Aprueba o rechaza con candado optimista (L13).

        Solo transiciona si el estado actual está en `estados_esperados`; si un humano ya lo
        resolvió, devuelve False y no pisa su decisión.
        """
