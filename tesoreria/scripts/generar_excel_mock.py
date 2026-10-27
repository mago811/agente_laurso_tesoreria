"""Genera un Excel de movimientos 100% ficticio para desarrollo (runtime/mock/movimientos_mock.xlsx).

Ningún dato es real. Incluye filas pensadas para los casos del smoke test (plan, Fase 8):
pago confirmable, movimiento ya marcado por un ticket previo, dos pagos iguales (doble
candidato) y una transferencia con comisión descontada.

Uso:  python scripts/generar_excel_mock.py [ruta_salida]
"""
from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from matching.dedup import marca_control  # noqa: E402

ENCABEZADO = ["Fecha", "Banco", "Descripción", "Importe", "Contraparte", "CBU", "Referencia", "Control Agente"]

# (días desde el 1/10/2026, banco, descripción, importe, contraparte, cbu, referencia, control)
FILAS = [
    (0, "Banco Nación", "Transferencia recibida", 250000.00, "Ferretería Los Álamos SRL", "0110012330001234567890", "40011", ""),
    (1, "Banco Galicia", "Débito comisión mantenimiento", -3500.00, "Banco Galicia", "", "", ""),
    (2, "Banco Nación", "Transferencia recibida", 87300.50, "Distribuidora Andina SA 30-70011122-3", "0110012330009876543210", "40102", ""),
    (5, "Banco Santander", "Transferencia recibida", 150000.00, "Constructora Río Negro SA", "0720001788000035123456", "778899", marca_control("T-0950", date(2026, 10, 7))),
    (6, "Banco Galicia", "Transferencia recibida", 64000.00, "Estudio Contable Pérez y Asoc.", "0070999830004455667788", "51230", ""),
    (7, "Banco Nación", "Pago proveedores", -120000.00, "Imprenta del Sur SRL", "", "OP-5521", ""),
    (8, "Banco Santander", "Transferencia recibida", 45000.00, "Agro Pampa SA", "0720001788000099887766", "61001", ""),
    (8, "Banco Santander", "Transferencia recibida", 45000.00, "Agro Pampa SA", "0720001788000099887766", "61002", ""),
    (12, "Banco Galicia", "Transferencia recibida", 199750.00, "Logística Patagonia SAS", "0070999830001122334455", "70440", ""),
    (13, "Banco Nación", "Transferencia recibida", 312450.75, "Metalúrgica Córdoba SA", "0110012330005566778899", "80011", ""),
    (14, "Banco Galicia", "Débito impuesto ley 25413", -1874.70, "AFIP", "", "", ""),
    (15, "Banco Santander", "Transferencia recibida", 98000.00, "Textil Norte SRL", "0720001788000011223344", "90876", ""),
    (19, "Banco Nación", "Transferencia recibida", 500000.00, "Cooperativa Agrícola Unión", "0110012330007788990011", "91234", ""),
    (20, "Banco Galicia", "Transferencia recibida", 73210.00, "Farmacia Central SA", "0070999830006677889900", "92001", ""),
    (21, "Banco Santander", "Transferencia recibida", 128500.00, "Transportes Litoral SRL", "0720001788000055443322", "93555", ""),
]


def generar(salida: Path) -> Path:
    inicio = date(2026, 10, 1)
    wb = Workbook()
    ws = wb.active
    ws.title = "Movimientos"
    ws.append(ENCABEZADO)
    for celda in ws[1]:
        celda.font = Font(bold=True)
    for dias, banco, desc, importe, contraparte, cbu, ref, control in FILAS:
        ws.append([inicio + timedelta(days=dias), banco, desc, importe, contraparte, cbu, ref, control or None])
    for fila in ws.iter_rows(min_row=2):
        fila[0].number_format = "DD/MM/YYYY"
        fila[3].number_format = "#,##0.00"
    salida.parent.mkdir(parents=True, exist_ok=True)
    wb.save(salida)
    return salida


if __name__ == "__main__":
    destino = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "runtime" / "mock" / "movimientos_mock.xlsx"
    print(f"Excel mock generado en {generar(destino)}")
