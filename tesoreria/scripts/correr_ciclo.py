"""Ejecuta UNA corrida del poll con la configuración del .env (lo mismo que hará el scheduler cada hora).

En desarrollo (SERVICEDESK_KIND=mock, EXTRACTOR_KIND=mock):
    python scripts/sembrar_mock.py      # estado inicial
    python scripts/correr_ciclo.py      # procesa los tickets simulados
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_agents.extractor import crear_extractor  # noqa: E402
from config import cargar_config  # noqa: E402
from data.db import Repositorio  # noqa: E402
from graph.ciclo import CicloEnCurso, procesar_cola  # noqa: E402
from graph.graph import abrir_checkpointer, construir_grafo, ruta_checkpoints  # noqa: E402
from graph.nodes import Contexto  # noqa: E402
from graph.state import Status  # noqa: E402
from servicedesk.factory import crear_conector  # noqa: E402

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = cargar_config()
    ctx = Contexto(cfg=cfg, conector=crear_conector(cfg), extractor=crear_extractor(cfg), repo=Repositorio(cfg.db_path))
    app = construir_grafo(ctx, abrir_checkpointer(ruta_checkpoints(cfg.db_path)))
    try:
        resumen = procesar_cola(ctx, app)
    except CicloEnCurso:
        sys.exit("Ya hay una corrida del ciclo en curso (scheduler u otra terminal). No se hizo nada.")
    print(f"\nTickets en cola: {resumen.tickets} · procesados: {resumen.procesados} · omitidos: {resumen.omitidos} · "
          f"reabiertos: {resumen.reabiertos} · errores: {resumen.errores} · reconciliados: {resumen.reconciliados}")
    for caso in ctx.repo.casos_en_estados([s.value for s in Status]):
        print(f"  {caso['ticket_id']:<8} {caso['estado']:<22} {caso['veredicto'] or '-':<14} {caso['accion'] or '-'}")
