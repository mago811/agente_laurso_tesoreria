"""Arranca el servidor del agente: panel + API + scheduler del poll (lo que correrá el servicio de Windows).

    python scripts/iniciar_servidor.py      # http://127.0.0.1:8800/dashboard (host y puerto del .env)

Un solo proceso: el scheduler vive dentro del servidor, así que no hay que lanzar `correr_ciclo.py` aparte.
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import uvicorn  # noqa: E402

from config import cargar_config  # noqa: E402
from server.main import crear_app  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = cargar_config()
    uvicorn.run(crear_app(), host=cfg.servidor_host, port=cfg.servidor_puerto, log_config=None,
                proxy_headers=False, server_header=False)
