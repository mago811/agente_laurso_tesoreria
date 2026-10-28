"""Service desk simulado sobre un JSON local, para desarrollar el flujo sin la plataforma real.

Estructura de `tickets.json` (en `<runtime>/mock_servicedesk/`):
    {"tickets": [{"id", "solicitante", "creado_en", "estado",
                  "adjuntos": [{"id", "nombre", "mime", "archivo"}],
                  "comentarios": [], "historial": []}]}
Los archivos adjuntos viven en la misma carpeta.
"""
from __future__ import annotations

import json
import shutil
from collections.abc import Collection
from datetime import datetime
from pathlib import Path

from servicedesk.connector import Accion, Adjunto, ServiceDeskConnector, Ticket, es_comprobante

ESTADO_ABIERTO = "Pendiente Tesorería"
ESTADOS_RESULTADO = {Accion.APROBAR: "Aprobado", Accion.RECHAZAR: "Rechazado"}


class MockServiceDesk(ServiceDeskConnector):
    estados_pendientes = frozenset({ESTADO_ABIERTO})

    def __init__(self, carpeta: Path):
        self.carpeta = Path(carpeta)
        self.archivo = self.carpeta / "tickets.json"

    def _cargar(self) -> dict:
        if not self.archivo.exists():
            return {"tickets": []}
        return json.loads(self.archivo.read_text(encoding="utf-8"))

    def _guardar(self, datos: dict) -> None:
        self.carpeta.mkdir(parents=True, exist_ok=True)
        tmp = self.archivo.with_suffix(".tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.archivo)

    def _buscar(self, datos: dict, ticket_id: str) -> dict | None:
        return next((t for t in datos["tickets"] if t["id"] == ticket_id), None)

    def _a_ticket(self, t: dict) -> Ticket:
        return Ticket(
            id=t["id"],
            url=f"mock://servicedesk/{t['id']}",
            solicitante=t.get("solicitante", ""),
            creado_en=datetime.fromisoformat(t["creado_en"]),
            estado=t["estado"],
            adjuntos=tuple(Adjunto(a["id"], a["nombre"], a["mime"]) for a in t.get("adjuntos", [])),
            actualizado_en=datetime.fromisoformat(t["actualizado_en"]) if t.get("actualizado_en") else None,
        )

    def listar_pedidos_nuevos(self) -> list[Ticket]:
        return [self._a_ticket(t) for t in self._cargar()["tickets"] if t["estado"] in self.estados_pendientes]

    def obtener_ticket(self, ticket_id: str) -> Ticket | None:
        t = self._buscar(self._cargar(), ticket_id)
        return self._a_ticket(t) if t else None

    def descargar_comprobante(self, ticket: Ticket, destino: Path) -> Path | None:
        t = self._buscar(self._cargar(), ticket.id)
        if not t:
            return None
        for a in t.get("adjuntos", []):
            if es_comprobante(Adjunto(a["id"], a["nombre"], a["mime"])):
                origen = self.carpeta / a["archivo"]
                if not origen.exists():
                    return None
                destino.mkdir(parents=True, exist_ok=True)
                return Path(shutil.copy2(origen, destino / f"{ticket.id}_{a['nombre']}"))
        return None

    def comentar(self, ticket_id: str, texto: str) -> None:
        datos = self._cargar()
        t = self._buscar(datos, ticket_id)
        if t is None:
            raise KeyError(f"Ticket inexistente: {ticket_id}")
        t.setdefault("comentarios", []).append({"en": datetime.now().isoformat(timespec="seconds"), "texto": texto})
        self._guardar(datos)

    def transicionar(self, ticket_id: str, accion: Accion, motivo: str, estados_esperados: Collection[str]) -> bool:
        datos = self._cargar()
        t = self._buscar(datos, ticket_id)
        if t is None or t["estado"] not in estados_esperados:
            return False
        ahora = datetime.now().isoformat(timespec="seconds")
        t.setdefault("historial", []).append({"en": ahora, "de": t["estado"], "a": ESTADOS_RESULTADO[accion], "motivo": motivo})
        t["estado"] = ESTADOS_RESULTADO[accion]
        t["actualizado_en"] = ahora
        self._guardar(datos)
        return True
