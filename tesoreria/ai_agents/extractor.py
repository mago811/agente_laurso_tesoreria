"""Extractor de comprobantes (spec §4): lee UN PDF/imagen y devuelve un `Comprobante` con confianza por campo.

Es el único punto donde un dato sale de la VM: el archivo del comprobante va al LLM. El Excel nunca.
Detrás de una interfaz para poder cambiar a un modelo local si Seguridad lo exige (NOTES §5).

Errores:
- `ExtractorError` = fallo técnico (red, cuota, archivo inválido). El caso se reintenta; NUNCA se rechaza
  el pedido por esto.
- Respuesta ilegible del modelo → fallback a un comprobante vacío (L7) → el matcher lo marca ILEGIBLE.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from config import Config
from matching.modelos import Comprobante, MedioPago
from matching.normalizar import a_fecha, a_importe, cuenta_coincide, cuit_valido, solo_digitos

log = logging.getLogger(__name__)

CAMPOS = (
    "importe", "fecha", "referencia", "contraparte", "cbu_cuenta", "banco",
    "numero_echeq", "id_echeq", "cuit_emisor", "fecha_pago",
)
TIPOS_ARCHIVO = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_BYTES = 20 * 1024 * 1024
_LARGO_MAX_TEXTO = 200
_PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "extractor.txt"


class ExtractorError(Exception):
    """Fallo técnico de extracción: reintentar, no rechazar."""


# --- Parseo de la salida del LLM (L7: regex + fallback, nunca json.loads directo) -------------------

def _json_embebido(texto: str) -> dict | None:
    m = re.search(r"\{.*\}", texto, re.DOTALL)
    if not m:
        return None
    try:
        datos = json.loads(m.group(0))
    except ValueError:
        return None
    return datos if isinstance(datos, dict) else None


def _campos_por_regex(texto: str) -> dict:
    """Rescata campos sueltos de un JSON roto: `"campo": "valor"` y el bloque de confianza."""
    datos: dict = {}
    for campo in (*CAMPOS, "medio_pago"):
        m = re.search(rf'"{campo}"\s*:\s*"([^"]*)"', texto)
        if m:
            datos[campo] = m.group(1)
    bloque = re.search(r'"confianza"\s*:\s*\{([^}]*)\}', texto)
    if bloque:
        datos["confianza"] = {
            campo: m.group(1)
            for campo in CAMPOS
            if (m := re.search(rf'"{campo}"\s*:\s*([0-9.]+)', bloque.group(1)))
        }
    if re.search(r'"es_comprobante"\s*:\s*false', texto):
        datos["es_comprobante"] = False
    return datos


def _texto(valor) -> str:
    texto = re.sub(r"[\x00-\x1f\x7f]+", " ", str(valor or "")).strip()
    return texto[:_LARGO_MAX_TEXTO]


def _confianza(valor) -> float:
    try:
        return min(max(float(valor), 0.0), 1.0)
    except (TypeError, ValueError):
        return 0.0


def _medio_pago(valor) -> MedioPago:
    texto = _texto(valor).upper()
    try:
        return MedioPago(texto)
    except ValueError:
        return MedioPago.DESCONOCIDO


def parsear_respuesta(texto: str) -> Comprobante:
    """Convierte la salida cruda del LLM en un Comprobante. Nunca lanza: lo irrecuperable da vacío."""
    datos = _json_embebido(texto or "") or _campos_por_regex(texto or "")
    if not datos:
        log.warning("Respuesta del extractor sin datos reconocibles; se trata como comprobante vacío.")
        return Comprobante()
    confianzas_crudas = datos.get("confianza") if isinstance(datos.get("confianza"), dict) else {}
    confianza = {campo: _confianza(confianzas_crudas.get(campo)) for campo in CAMPOS}
    if datos.get("es_comprobante") is False:
        confianza = dict.fromkeys(CAMPOS, 0.0)

    importe = a_importe(datos.get("importe"))
    fecha = a_fecha(_texto(datos.get("fecha")))
    fecha_pago = a_fecha(_texto(datos.get("fecha_pago")))
    cuit_emisor = _texto(datos.get("cuit_emisor"))
    if importe is None:
        confianza["importe"] = 0.0
    if fecha is None:
        confianza["fecha"] = 0.0
    if fecha_pago is None:
        confianza["fecha_pago"] = 0.0
    if cuit_emisor and not cuit_valido(cuit_emisor):
        confianza["cuit_emisor"] = 0.0
    return Comprobante(
        importe=abs(importe) if importe is not None else None,
        fecha=fecha,
        referencia=_texto(datos.get("referencia")),
        contraparte=_texto(datos.get("contraparte")),
        cbu_cuenta=_texto(datos.get("cbu_cuenta")),
        banco=_texto(datos.get("banco")),
        medio_pago=_medio_pago(datos.get("medio_pago")),
        numero_echeq=_texto(datos.get("numero_echeq")),
        id_echeq=_texto(datos.get("id_echeq")),
        cuit_emisor=cuit_emisor,
        fecha_pago=fecha_pago,
        confianza=confianza,
    )


def descartar_cuentas_propias(
    c: Comprobante, cuentas_propias: Iterable[str], cuits_propios: Iterable[str] = ()
) -> Comprobante:
    """Si el modelo leyó la cuenta o CUIT de DESTINO (del tenant), no sirve como identidad del pagador."""
    if c.cbu_cuenta and any(cuenta_coincide(c.cbu_cuenta, propia) for propia in cuentas_propias):
        log.info("El comprobante cita una cuenta propia del tenant como cuenta de origen; se descarta.")
        c = replace(c, cbu_cuenta="", confianza={**c.confianza, "cbu_cuenta": 0.0})
    propios = {solo_digitos(x) for x in cuits_propios if solo_digitos(x)}
    if c.cuit_emisor and solo_digitos(c.cuit_emisor) in propios:
        log.info("El comprobante cita un CUIT propio del tenant como emisor; se descarta.")
        c = replace(c, cuit_emisor="", confianza={**c.confianza, "cuit_emisor": 0.0})
    return c


# --- Interfaz -----------------------------------------------------------------------------------------

class ExtractorComprobante(ABC):
    def __init__(self, cuentas_propias: Iterable[str] = (), cuits_propios: Iterable[str] = ()):
        self.cuentas_propias = frozenset(cuentas_propias)
        self.cuits_propios = frozenset(solo_digitos(x) for x in cuits_propios if solo_digitos(x))

    def extraer(self, archivo: Path) -> Comprobante:
        archivo = Path(archivo)
        if archivo.suffix.lower() not in TIPOS_ARCHIVO:
            raise ExtractorError(f"Tipo de archivo no soportado: {archivo.suffix or '(sin extensión)'}")
        if not archivo.is_file():
            raise ExtractorError(f"No existe el comprobante: {archivo}")
        if archivo.stat().st_size > MAX_BYTES:
            raise ExtractorError(f"Comprobante demasiado grande ({archivo.stat().st_size} bytes).")
        return descartar_cuentas_propias(self._extraer(archivo), self.cuentas_propias, self.cuits_propios)

    @abstractmethod
    def _extraer(self, archivo: Path) -> Comprobante:
        ...


class OpenAIExtractor(ExtractorComprobante):
    """Extracción con un modelo de OpenAI con visión. Envía solo el archivo del comprobante."""

    def __init__(
        self, api_key: str, modelo: str, cuentas_propias: Iterable[str] = (),
        cuits_propios: Iterable[str] = (), cliente=None,
    ):
        super().__init__(cuentas_propias, cuits_propios)
        self.modelo = modelo
        if cliente is None:
            from openai import OpenAI

            cliente = OpenAI(api_key=api_key, timeout=90, max_retries=2)
        self.cliente = cliente
        self.prompt = _PROMPT.read_text(encoding="utf-8")

    @staticmethod
    def _parte_archivo(archivo: Path) -> dict:
        mime = TIPOS_ARCHIVO[archivo.suffix.lower()]
        datos = base64.b64encode(archivo.read_bytes()).decode("ascii")
        if mime == "application/pdf":
            return {"type": "file", "file": {"filename": archivo.name, "file_data": f"data:{mime};base64,{datos}"}}
        return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{datos}", "detail": "high"}}

    def _extraer(self, archivo: Path) -> Comprobante:
        from openai import OpenAIError

        try:
            respuesta = self.cliente.chat.completions.create(
                model=self.modelo,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": self.prompt},
                    {"role": "user", "content": [
                        {"type": "text", "text": "Extraiga los datos de este comprobante en JSON."},
                        self._parte_archivo(archivo),
                    ]},
                ],
            )
        except OpenAIError as e:
            raise ExtractorError(f"Fallo al llamar al modelo de extracción: {type(e).__name__}") from e
        eleccion = respuesta.choices[0]
        contenido = (eleccion.message.content or "").strip()
        # Respuesta vacía, cortada, filtrada o rehusada = fallo del modelo, no comprobante ilegible:
        # se reintenta en vez de rechazar el pedido.
        if not contenido or eleccion.finish_reason != "stop" or getattr(eleccion.message, "refusal", None):
            raise ExtractorError(f"Respuesta del modelo no utilizable (finish_reason={eleccion.finish_reason!r}).")
        return parsear_respuesta(contenido)


def crear_extractor(cfg: Config) -> ExtractorComprobante:
    if cfg.extractor_kind == "openai":
        if not cfg.openai_api_key:
            raise ExtractorError("EXTRACTOR_KIND=openai requiere OPENAI_API_KEY en el .env.")
        return OpenAIExtractor(cfg.openai_api_key, cfg.openai_model, cfg.cuentas_propias, cfg.cuits_propios)
    if cfg.extractor_kind == "mock":
        from ai_agents.extractor_mock import MockExtractor

        return MockExtractor(
            cfg.runtime_dir / "mock" / "comprobantes_mock.json", cfg.cuentas_propias, cfg.cuits_propios
        )
    raise ExtractorError(f"EXTRACTOR_KIND desconocido: {cfg.extractor_kind!r} (openai | mock).")
