"""Ensamblado del grafo + checkpointer SQLite local (estado de cada caso entre polls)."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from graph import edges
from graph.nodes import Contexto, crear_nodos
from graph.state import CasoState

_ERR = "registrar_error"


def construir_grafo(ctx: Contexto, checkpointer=None):
    g = StateGraph(CasoState)
    for nombre, fn in crear_nodos(ctx).items():
        g.add_node(nombre, fn)

    g.add_conditional_edges(START, edges.entrada, ["tomar_pedido", "verificar", END])
    g.add_conditional_edges("tomar_pedido", edges.o_error(edges.tras_tomar), ["extraer", "pedir_comprobante", _ERR, END])
    g.add_conditional_edges("extraer", edges.o_error(edges.tras_extraer), ["verificar", _ERR])
    g.add_conditional_edges("verificar", edges.o_error(edges.tras_verificar),
                            ["write_back", "rechazar", "escalar", "esperar", _ERR])
    g.add_conditional_edges("write_back", edges.o_error(edges.tras_write_back), ["aprobar", "verificar", _ERR, END])
    for terminal in ("pedir_comprobante", "aprobar", "rechazar", "escalar", "esperar"):
        g.add_conditional_edges(terminal, edges.o_error(edges.fin), [_ERR, END])
    g.add_conditional_edges(_ERR, edges.tras_error, ["escalar", END])
    return g.compile(checkpointer=checkpointer)


def abrir_checkpointer(path: Path) -> SqliteSaver:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    saver = SqliteSaver(sqlite3.connect(path, check_same_thread=False))
    saver.setup()
    return saver


def ruta_checkpoints(db_path: Path) -> Path:
    return Path(db_path).with_name("checkpoints.db")


def config_hilo(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}
