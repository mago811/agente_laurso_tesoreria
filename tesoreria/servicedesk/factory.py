"""Elige el adaptador del service desk según `SERVICEDESK_KIND`."""
from __future__ import annotations

from config import Config
from servicedesk.connector import ServiceDeskConnector

PLATAFORMAS_PREVISTAS = ("jira", "servicenow", "glpi")


def crear_conector(cfg: Config) -> ServiceDeskConnector:
    if cfg.servicedesk_kind == "mock":
        from servicedesk.adapters.mock import MockServiceDesk

        return MockServiceDesk(cfg.runtime_dir / "mock_servicedesk")
    if cfg.servicedesk_kind in PLATAFORMAS_PREVISTAS:
        raise NotImplementedError(
            f"Adaptador '{cfg.servicedesk_kind}' pendiente: la plataforma del service desk está por "
            "confirmar con el cliente (ver docs/NOTES_PARA_DEFINIR.md)."
        )
    raise ValueError(f"SERVICEDESK_KIND desconocido: '{cfg.servicedesk_kind}'")
