"""Siembra el entorno de desarrollo 100% ficticio: Excel de movimientos, comprobantes y tickets simulados.

Escribe solo en `<runtime>/mock/` y `<runtime>/mock_servicedesk/` (nunca en EXCEL_PATH):
- `mock/movimientos_mock.xlsx`                  → scripts/generar_excel_mock.py
- `mock_servicedesk/*.pdf|png|jpg`              → comprobantes dibujados, con marca "DOCUMENTO FICTICIO"
- `mock_servicedesk/tickets.json`               → un ticket abierto por caso del smoke test (plan, Fase 8)
- `mock/comprobantes_mock.json`                 → "respuesta del LLM" por huella, para EXTRACTOR_KIND=mock

Re-ejecutarlo deja todo en el estado inicial: borra comentarios, transiciones, marcas del Excel mock y la
base local de desarrollo (`<runtime>/tesoreria.db`, `<runtime>/checkpoints.db`; nunca otra DB_PATH).

Uso:  python scripts/sembrar_mock.py [runtime_dir]
"""
from __future__ import annotations

import json
import shutil
import sys
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai_agents.extractor_mock import huella  # noqa: E402
from matching.modelos import Veredicto  # noqa: E402
from scripts.generar_excel_mock import generar as generar_excel  # noqa: E402
from servicedesk.adapters.mock import ESTADO_ABIERTO  # noqa: E402

CBU_DESTINO_FICTICIO = "2850590940090418135201"
_CONFIANZA_ALTA = {"importe": 0.98, "fecha": 0.97, "referencia": 0.95, "contraparte": 0.96, "cbu_cuenta": 0.97, "banco": 0.95}


@dataclass(frozen=True)
class Escenario:
    ticket: str
    caso: str
    esperado: Veredicto | None  # None = sin comprobante (filtro duro, no llega al matcher)
    formato: str = "pdf"  # pdf | png | jpg | docx
    banco: str = ""
    fecha: date | None = None
    importe: str = ""
    referencia: str = ""
    contraparte: str = ""
    cbu: str = ""
    borroso: bool = False


ESCENARIOS = (
    Escenario("T-1001", "confirmable", Veredicto.CONFIRMADO, "pdf", "Banco Galicia", date(2026, 10, 7),
              "$ 64.000,00", "51230", "Estudio Contable Pérez y Asoc.", "0070999830004455667788"),
    Escenario("T-1002", "ya confirmado en T-0950", Veredicto.YA_CONFIRMADO, "png", "Banco Santander", date(2026, 10, 6),
              "$ 150.000,00", "778899", "Constructora Río Negro SA", "0720001788000035123456"),
    Escenario("T-1003", "dos movimientos iguales", Veredicto.DUDOSO, "pdf", "Banco Santander", date(2026, 10, 9),
              "$ 45.000,00", "", "Agro Pampa SA", "0720001788000099887766"),
    Escenario("T-1004", "comisión descontada", Veredicto.DUDOSO, "png", "Banco Galicia", date(2026, 10, 13),
              "$ 200.000,00", "", "Logística Patagonia SAS", "0070999830001122334455"),
    Escenario("T-1005", "no figura", Veredicto.NO_FIGURA, "pdf", "Banco Nación", date(2026, 10, 5),
              "$ 41.000,00", "33017", "Panificadora San Martín SRL", "0110012330004433221100"),
    Escenario("T-1006", "pago reciente, Excel sin cargar", Veredicto.PENDIENTE, "png", "Banco Nación", date(2026, 10, 22),
              "$ 56.780,00", "94410", "Vidriería Mendoza SA", "0110012330002211009988"),
    Escenario("T-1007", "comprobante ilegible", Veredicto.ILEGIBLE, "png", "Banco Galicia", date(2026, 10, 15),
              "$ 77.000,00", "", "Comercial del Plata SRL", "0070999830009988776655", borroso=True),
    Escenario("T-1008", "sin comprobante adjunto", None, "docx"),
    Escenario("T-1009", "confirmable (foto JPG)", Veredicto.CONFIRMADO, "jpg", "Banco Nación", date(2026, 10, 14),
              "$ 312.450,75", "80011", "Metalúrgica Córdoba SA", "0110012330005566778899"),
)


def _fuente(tamano: int):
    try:
        return ImageFont.truetype("arial.ttf", tamano)
    except OSError:
        return ImageFont.load_default(size=tamano)


def _dibujar(e: Escenario, tenant: str) -> Image.Image:
    img = Image.new("RGB", (900, 1100), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, 900, 110], fill=(28, 64, 120))
    d.text((40, 32), e.banco, font=_fuente(40), fill="white")
    d.text((40, 150), "Comprobante de transferencia", font=_fuente(34), fill="black")
    filas = [
        ("Fecha de operación", e.fecha.strftime("%d/%m/%Y")),
        ("N° de operación", e.referencia or "—"),
        ("Importe", e.importe),
        ("Ordenante", e.contraparte),
        ("CBU de origen", e.cbu),
        ("Destinatario", f"{tenant} (cuenta recaudadora)"),
        ("CBU de destino", CBU_DESTINO_FICTICIO),
        ("Concepto", "Varios"),
    ]
    y = 240
    for etiqueta, valor in filas:
        d.text((40, y), etiqueta, font=_fuente(22), fill=(110, 110, 110))
        d.text((40, y + 30), valor, font=_fuente(30), fill="black")
        y += 95
    d.text((40, 1040), "DOCUMENTO FICTICIO — SOLO DESARROLLO — SIN VALOR", font=_fuente(22), fill=(200, 30, 30))
    if e.borroso:
        img = img.resize((300, 366)).filter(ImageFilter.GaussianBlur(4)).resize((900, 1100))
    return img


def _respuesta_llm(e: Escenario) -> str:
    """Lo que devolvería el extractor real para este comprobante (mismo formato que prompts/extractor.txt)."""
    if e.borroso:
        datos = {"es_comprobante": True, "importe": "$ 7?.000", "fecha": "", "referencia": "",
                 "contraparte": "Comercial", "cbu_cuenta": "", "banco": "Banco Galicia",
                 "confianza": {"importe": 0.3, "fecha": 0, "referencia": 0, "contraparte": 0.25, "cbu_cuenta": 0, "banco": 0.8}}
    else:
        confianza = dict(_CONFIANZA_ALTA, referencia=_CONFIANZA_ALTA["referencia"] if e.referencia else 0)
        datos = {"es_comprobante": True, "importe": e.importe, "fecha": e.fecha.strftime("%d/%m/%Y"),
                 "referencia": e.referencia, "contraparte": e.contraparte, "cbu_cuenta": e.cbu,
                 "banco": e.banco, "confianza": confianza}
    return json.dumps(datos, ensure_ascii=False)


def sembrar(runtime_dir: Path, tenant: str = "Garantizar") -> Path:
    runtime_dir = Path(runtime_dir)
    carpeta_sd = runtime_dir / "mock_servicedesk"
    carpeta_sd.mkdir(parents=True, exist_ok=True)
    for viejo in carpeta_sd.iterdir():  # vaciar sin borrar la carpeta: OneDrive/antivirus pueden retenerla
        if viejo.is_dir():
            shutil.rmtree(viejo)
        else:
            viejo.unlink()
    generar_excel(runtime_dir / "mock" / "movimientos_mock.xlsx")
    sembrar_cartera(runtime_dir / "mock" / "cartera_echeqs.json")
    for base in ("tesoreria.db", "checkpoints.db"):
        (runtime_dir / base).unlink(missing_ok=True)

    tickets, registro = [], {}
    for e in ESCENARIOS:
        nombre = f"comprobante_{e.ticket}.{e.formato}"
        archivo = carpeta_sd / nombre
        if e.formato == "docx":
            nombre, mime = "planilla_pedido.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            archivo = carpeta_sd / nombre
            archivo.write_bytes(b"PK mock: no es un comprobante")
        else:
            img = _dibujar(e, tenant)
            if e.formato == "pdf":
                img.save(archivo, "PDF", resolution=150)
                mime = "application/pdf"
            elif e.formato == "jpg":
                img.save(archivo, "JPEG", quality=88)
                mime = "image/jpeg"
            else:
                img.save(archivo, "PNG")
                mime = "image/png"
            registro[huella(archivo)] = {"ticket": e.ticket, "archivo": nombre, "respuesta": _respuesta_llm(e)}

        creado = datetime.combine((e.fecha or date(2026, 10, 20)) + timedelta(days=1), time(10, 0))
        tickets.append({
            "id": e.ticket,
            "solicitante": f"solicitante.{e.ticket.lower()}@ficticio.local",
            "creado_en": creado.isoformat(),
            "estado": ESTADO_ABIERTO,
            "asunto": f"Pedido a Tesorería — {e.caso}",
            "adjuntos": [{"id": f"adj-{e.ticket}", "nombre": nombre, "mime": mime, "archivo": nombre}],
            "comentarios": [],
            "historial": [],
        })

    (carpeta_sd / "tickets.json").write_text(json.dumps({"tickets": tickets}, ensure_ascii=False, indent=2), encoding="utf-8")
    ruta_registro = runtime_dir / "mock" / "comprobantes_mock.json"
    ruta_registro.write_text(json.dumps(registro, ensure_ascii=False, indent=2), encoding="utf-8")
    return carpeta_sd


def sembrar_cartera(ruta_json: Path) -> Path:
    """Genera una cartera ficticia de eCheqs recibidos para desarrollo y pruebas."""
    ruta_json = Path(ruta_json)
    ruta_json.parent.mkdir(parents=True, exist_ok=True)
    datos = {
        "actualizada_hasta": "2026-10-23T18:00:00",
        "echeqs": [
            {
                "id_echeq": "ECQ-MOCK-001",
                "numero": "00012345",
                "cuit_emisor": "30-71234567-1",
                "importe": "120000.00",
                "fecha_emision": "2026-10-15",
                "fecha_pago": "2026-11-15",
                "estado": "ACTIVO",
                "banco": "Banco Ficticio",
            },
            {
                "id_echeq": "ECQ-MOCK-002",
                "numero": "00012346",
                "cuit_emisor": "20-12345678-6",
                "importe": "85500.00",
                "fecha_emision": "2026-10-18",
                "fecha_pago": "2026-11-18",
                "estado": "EMITIDO-PENDIENTE",
                "banco": "Banco Galicia",
            },
            {
                "id_echeq": "ECQ-MOCK-003",
                "numero": "00012347",
                "cuit_emisor": "30-71234567-1",
                "importe": "42000.00",
                "fecha_emision": "2026-10-19",
                "fecha_pago": "2026-11-19",
                "estado": "REPUDIADO",
                "banco": "Banco Nación",
            },
        ],
    }
    ruta_json.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return ruta_json


if __name__ == "__main__":
    destino = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "runtime"
    carpeta = sembrar(destino)
    print(f"Mock sembrado: {len(ESCENARIOS)} tickets en {carpeta}")
    for e in ESCENARIOS:
        print(f"  {e.ticket}  {e.caso:<34} -> {e.esperado.value if e.esperado else 'sin comprobante'}")
