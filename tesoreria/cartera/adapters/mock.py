"""Adaptador mock de cartera de eCheqs: lee `runtime/mock/cartera_echeqs.json`."""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from cartera.interfaz import CarteraEcheqs, CarteraNoDisponible, EcheqRecibido
from matching.normalizar import a_fecha, a_importe, solo_digitos


class MockCarteraEcheqs(CarteraEcheqs):
    def __init__(self, ruta_json: Path):
        self.ruta_json = Path(ruta_json)

    def _leer(self) -> dict:
        if not self.ruta_json.is_file():
            raise CarteraNoDisponible(f"No existe la cartera mock: {self.ruta_json}")
        try:
            datos = json.loads(self.ruta_json.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise CarteraNoDisponible(f"No se pudo leer la cartera mock ({self.ruta_json}): {e}") from e
        if not isinstance(datos, dict) or not isinstance(datos.get("echeqs", []), list):
            raise CarteraNoDisponible(f"Formato inválido en la cartera mock: {self.ruta_json}")
        return datos

    def listar_recibidos(self, desde: date | None = None) -> list[EcheqRecibido]:
        datos = self._leer()
        resultado: list[EcheqRecibido] = []
        for item in datos.get("echeqs", []):
            importe = a_importe(item.get("importe"))
            if importe is None:
                raise CarteraNoDisponible(f"Importe inválido en la cartera mock: {item!r}")
            fecha_emision = a_fecha(item.get("fecha_emision"))
            if desde is not None and fecha_emision is not None and fecha_emision < desde:
                continue
            resultado.append(
                EcheqRecibido(
                    id_echeq=str(item.get("id_echeq") or "").strip(),
                    numero=solo_digitos(item.get("numero")),
                    cuit_emisor=solo_digitos(item.get("cuit_emisor")),
                    importe=abs(importe),
                    fecha_emision=fecha_emision,
                    fecha_pago=a_fecha(item.get("fecha_pago")),
                    estado=str(item.get("estado") or "").strip().upper(),
                    banco=str(item.get("banco") or "").strip(),
                )
            )
        return resultado

    def actualizada_hasta(self) -> datetime | None:
        valor = self._leer().get("actualizada_hasta")
        if not valor:
            return None
        try:
            return datetime.fromisoformat(str(valor))
        except ValueError as e:
            raise CarteraNoDisponible(f"Fecha actualizada_hasta inválida: {valor!r}") from e
