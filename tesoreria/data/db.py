"""Base local (SQLite): espejo consultable de los casos, auditoría append-only y espejo de confirmaciones.

El estado vivo de cada caso está en el checkpointer de LangGraph; estas tablas son lo que leen el
dashboard y la auditoría. Las escrituras del flujo nunca lo rompen: un fallo se registra en el log y sigue.
Las de las acciones del panel (`cerrar_caso`, `borrar_confirmacion`) sí propagan el error, para informarlo.
"""
from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Collection
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from cartera.interfaz import EcheqRecibido
from matching.modelos import Movimiento
from matching.normalizar import normalizar_cuit, normalizar_numero_echeq, solo_digitos

log = logging.getLogger(__name__)

_SQL = Path(__file__).resolve().parent.parent / "scripts" / "create_tables.sql"
_COLUMNAS_CASO = (
    "thread_id", "ticket_id", "ticket_url", "solicitante", "recibido_en", "estado", "veredicto", "accion",
    "motivo", "comprobante_json", "medio_pago", "movimiento_fila", "confirmado_en_ticket", "writeback_ok",
    "reintentos", "resuelto_por",
)
# Columnas añadidas después de la primera versión del esquema: se agregan a bases ya creadas.
_MIGRACIONES = {"casos": {"resuelto_por": "TEXT", "medio_pago": "TEXT"}}


def _ahora() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Repositorio:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._con() as con:
            con.executescript(_SQL.read_text(encoding="utf-8"))
            for tabla, columnas in _MIGRACIONES.items():
                existentes = {f["name"] for f in con.execute(f"PRAGMA table_info({tabla})")}
                for columna, tipo in columnas.items():
                    if columna not in existentes:
                        con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")

    def _con(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def guardar_caso(self, caso: dict) -> None:
        """Upsert del espejo del caso a partir del estado del grafo."""
        fila = {
            "thread_id": caso["thread_id"],
            "ticket_id": caso["ticket_id"],
            "ticket_url": caso.get("ticket_url"),
            "solicitante": caso.get("solicitante"),
            "recibido_en": caso.get("recibido_en") or _ahora(),
            "estado": caso.get("estado"),
            "veredicto": caso.get("veredicto"),
            "accion": caso.get("accion"),
            "motivo": caso.get("motivo"),
            "comprobante_json": json.dumps(caso["comprobante"], ensure_ascii=False) if caso.get("comprobante") else None,
            "medio_pago": caso.get("medio_pago"),
            "movimiento_fila": (caso.get("movimiento_match") or {}).get("fila"),
            "confirmado_en_ticket": caso.get("confirmado_en_ticket"),
            "writeback_ok": int(bool(caso.get("writeback_ok"))),
            "reintentos": caso.get("reintentos", 0),
            "resuelto_por": caso.get("resuelto_por"),
        }
        columnas = ", ".join(_COLUMNAS_CASO)
        marcadores = ", ".join(f":{c}" for c in _COLUMNAS_CASO)
        actualizar = ", ".join(f"{c} = excluded.{c}" for c in _COLUMNAS_CASO if c != "ticket_id")
        try:
            with self._con() as con:
                con.execute(
                    f"INSERT INTO casos ({columnas}) VALUES ({marcadores}) "
                    f"ON CONFLICT(ticket_id) DO UPDATE SET {actualizar}, actualizado_en = :ahora",
                    {**fila, "ahora": _ahora()},
                )
        except sqlite3.Error:
            log.exception("No se pudo guardar el caso %s en la base local", caso.get("ticket_id"))

    def actualizar_estado(self, ticket_id: str, estado: str) -> None:
        try:
            with self._con() as con:
                con.execute("UPDATE casos SET estado = ?, actualizado_en = ? WHERE ticket_id = ?", (estado, _ahora(), ticket_id))
        except sqlite3.Error:
            log.exception("No se pudo actualizar el estado del caso %s", ticket_id)

    def caso(self, ticket_id: str) -> dict | None:
        with self._con() as con:
            fila = con.execute("SELECT * FROM casos WHERE ticket_id = ?", (ticket_id,)).fetchone()
        return dict(fila) if fila else None

    def casos_en_estados(self, estados: Collection[str]) -> list[dict]:
        marcadores = ", ".join("?" for _ in estados)
        with self._con() as con:
            filas = con.execute(f"SELECT * FROM casos WHERE estado IN ({marcadores}) ORDER BY recibido_en", tuple(estados))
            return [dict(f) for f in filas]

    def listar_casos(self, estados: Collection[str] | None = None, limite: int = 500) -> list[dict]:
        """Casos para el panel, del más reciente al más antiguo."""
        filtro, params = "", ()
        if estados:
            filtro = f"WHERE estado IN ({', '.join('?' for _ in estados)})"
            params = tuple(estados)
        with self._con() as con:
            filas = con.execute(f"SELECT * FROM casos {filtro} ORDER BY recibido_en DESC LIMIT ?", (*params, limite))
            return [dict(f) for f in filas]

    def conteos(self) -> dict[str, dict[str, int]]:
        """Conteos para los indicadores: por estado, por veredicto y por acción ejecutada por el agente."""
        with self._con() as con:
            por_estado = dict(con.execute("SELECT estado, COUNT(*) FROM casos GROUP BY estado").fetchall())
            por_veredicto = dict(con.execute(
                "SELECT veredicto, COUNT(*) FROM casos WHERE veredicto IS NOT NULL GROUP BY veredicto").fetchall())
            por_accion = dict(con.execute(
                "SELECT accion, COUNT(*) FROM casos WHERE estado = 'CERRADO' AND resuelto_por = 'agente' "
                "AND accion IS NOT NULL GROUP BY accion").fetchall())
            por_medio = dict(con.execute(
                "SELECT medio_pago, COUNT(*) FROM casos WHERE medio_pago IS NOT NULL GROUP BY medio_pago").fetchall())
        return {"estado": por_estado, "veredicto": por_veredicto, "accion": por_accion, "medio": por_medio}

    def cerrar_caso(self, ticket_id: str, resuelto_por: str, writeback_ok: bool) -> None:
        with self._con() as con:
            con.execute("UPDATE casos SET estado = 'CERRADO', resuelto_por = ?, writeback_ok = ?, actualizado_en = ? "
                        "WHERE ticket_id = ?", (resuelto_por, int(writeback_ok), _ahora(), ticket_id))

    def ultimo_evento(self, *eventos: str) -> dict | None:
        marcadores = ", ".join("?" for _ in eventos)
        with self._con() as con:
            fila = con.execute(f"SELECT * FROM audit_events WHERE evento IN ({marcadores}) ORDER BY id DESC LIMIT 1",
                               eventos).fetchone()
        return dict(fila) if fila else None

    def auditar(self, ticket_id: str | None, evento: str, detalle: dict | None = None, thread_id: str | None = None) -> None:
        try:
            with self._con() as con:
                con.execute(
                    "INSERT INTO audit_events (thread_id, ticket_id, evento, detalle_json) VALUES (?, ?, ?, ?)",
                    (thread_id, ticket_id, evento, json.dumps(detalle, ensure_ascii=False, default=str) if detalle else None),
                )
        except sqlite3.Error:
            log.exception("No se pudo registrar el evento de auditoría %s (%s)", evento, ticket_id)

    def eventos(self, ticket_id: str) -> list[dict]:
        with self._con() as con:
            filas = con.execute("SELECT * FROM audit_events WHERE ticket_id = ? ORDER BY id", (ticket_id,))
            return [dict(f) for f in filas]

    def registrar_confirmacion(self, ticket_id: str, mov: Movimiento) -> None:
        try:
            with self._con() as con:
                con.execute(
                    "INSERT OR IGNORE INTO confirmaciones (ticket_id, fila, fecha, importe, contraparte, referencia) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (ticket_id, mov.fila, mov.fecha.isoformat(), str(mov.importe), mov.contraparte, mov.referencia),
                )
        except sqlite3.Error:
            log.exception("No se pudo espejar la confirmación del ticket %s", ticket_id)

    def borrar_confirmacion(self, ticket_id: str) -> None:
        """Quita la confirmación del espejo (CONFLICTO liberado). Sin esto la marca se repondría en memoria."""
        with self._con() as con:
            con.execute("DELETE FROM confirmaciones WHERE ticket_id = ?", (ticket_id,))

    def confirmaciones(self) -> list[tuple[str, Movimiento, date]]:
        """Confirmaciones registradas, para reponer marcas que falten en el Excel (dedup de respaldo)."""
        with self._con() as con:
            filas = con.execute("SELECT * FROM confirmaciones ORDER BY confirmado_en").fetchall()
        return [
            (f["ticket_id"],
             Movimiento(fila=f["fila"], fecha=date.fromisoformat(f["fecha"]), importe=Decimal(f["importe"]),
                        contraparte=f["contraparte"] or "", referencia=f["referencia"] or ""),
             date.fromisoformat(f["confirmado_en"][:10]))
            for f in filas
        ]

    # --- Deduplicación de eCheqs (la cartera es solo lectura) ------------------------------------------

    @staticmethod
    def clave_echeq(numero: str, cuit_emisor: str, importe: Decimal) -> str:
        num = normalizar_numero_echeq(numero)
        cuit = normalizar_cuit(cuit_emisor) or solo_digitos(cuit_emisor)
        return f"{num}|{cuit}|{abs(importe):.2f}"

    def registrar_confirmacion_echeq(self, ticket_id: str, echeq: EcheqRecibido) -> str | None:
        """Registra la confirmación del eCheq. Devuelve None si quedó imputado a este ticket,
        o el ticket_id previo si la clave ya pertenecía a otro ticket (candado L13/L14).
        """
        clave = self.clave_echeq(echeq.numero, echeq.cuit_emisor, echeq.importe)
        try:
            with self._con() as con:
                con.execute(
                    "INSERT INTO confirmaciones_echeq (ticket_id, clave, id_echeq, numero, cuit_emisor, importe) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (ticket_id, clave, echeq.id_echeq, echeq.numero, echeq.cuit_emisor, str(abs(echeq.importe))),
                )
            return None
        except sqlite3.IntegrityError:
            with self._con() as con:
                por_clave = con.execute(
                    "SELECT ticket_id FROM confirmaciones_echeq WHERE clave = ?", (clave,)
                ).fetchone()
                if por_clave:
                    previo = por_clave["ticket_id"]
                    return None if previo == ticket_id else previo
                por_ticket = con.execute(
                    "SELECT ticket_id FROM confirmaciones_echeq WHERE ticket_id = ?", (ticket_id,)
                ).fetchone()
                if por_ticket:
                    return None
            raise

    def confirmaciones_echeq(self) -> dict[str, str]:
        """Mapa clave_echeq -> ticket_id para dedup rápido en memoria."""
        with self._con() as con:
            filas = con.execute("SELECT clave, ticket_id FROM confirmaciones_echeq").fetchall()
        return {f["clave"]: f["ticket_id"] for f in filas}

    def borrar_confirmacion_echeq(self, ticket_id: str) -> None:
        """Quita la confirmación de eCheq (CONFLICTO liberado)."""
        with self._con() as con:
            con.execute("DELETE FROM confirmaciones_echeq WHERE ticket_id = ?", (ticket_id,))
