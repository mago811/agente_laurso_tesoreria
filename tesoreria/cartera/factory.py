"""Instancia el adaptador de cartera de eCheqs configurado."""
from __future__ import annotations

from cartera.adapters.mock import MockCarteraEcheqs
from cartera.interfaz import CarteraEcheqs, CarteraError
from config import Config


def crear_cartera(cfg: Config) -> CarteraEcheqs:
    if cfg.cartera_kind == "mock":
        return MockCarteraEcheqs(cfg.runtime_dir / "mock" / "cartera_echeqs.json")
    raise CarteraError(
        f"CARTERA_KIND no soportado todavía: {cfg.cartera_kind!r} (disponible: mock)."
    )
