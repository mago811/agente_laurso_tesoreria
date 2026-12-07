"""Extractor simulado para desarrollo: devuelve la "respuesta del LLM" registrada para cada comprobante ficticio.

El registro (`runtime/mock/comprobantes_mock.json`, lo genera `scripts/sembrar_mock.py`) indexa por SHA-256
del archivo, así reconoce cualquier copia descargada. La respuesta pasa por el mismo `parsear_respuesta`
que la del modelo real.

Un archivo desconocido es un error técnico (`ExtractorError`), nunca ILEGIBLE: si este extractor quedara
activo por error en producción, los pedidos se reintentan en vez de rechazarse.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

from ai_agents.extractor import ExtractorComprobante, ExtractorError, parsear_respuesta
from matching.modelos import Comprobante


def huella(archivo: Path) -> str:
    return hashlib.sha256(Path(archivo).read_bytes()).hexdigest()


class MockExtractor(ExtractorComprobante):
    def __init__(self, registro: Path, cuentas_propias: Iterable[str] = (), cuits_propios: Iterable[str] = ()):
        super().__init__(cuentas_propias, cuits_propios)
        self.registro = Path(registro)

    def _extraer(self, archivo: Path) -> Comprobante:
        if not self.registro.exists():
            raise ExtractorError(f"No existe el registro de comprobantes mock: {self.registro}")
        entradas = json.loads(self.registro.read_text(encoding="utf-8"))
        entrada = entradas.get(huella(archivo))
        if entrada is None:
            raise ExtractorError(f"Comprobante desconocido para el extractor mock: {archivo.name}")
        return parsear_respuesta(entrada["respuesta"])
