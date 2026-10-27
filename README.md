# Agente Tesorería (Laurso · Garantizar)

Verifica los comprobantes de pago que llegan como pedidos al service desk contra el Excel
unificado de movimientos bancarios y **aprueba o rechaza** el ticket con su motivo. La propia
plataforma envía los avisos. Corre **on-premise** en una VM Windows; el Excel nunca sale de la
empresa y al LLM solo van los campos de un comprobante por caso.

- Diseño: [spec](tesoreria/docs/spec/tesoreria_spec.md) · [plan](tesoreria/docs/plan/tesoreria_implementation_plan.md) · [respuesta a Seguridad](tesoreria/docs/seguridad/respuesta_seguridad_infosec.md)
- Decisiones abiertas: [NOTES_PARA_DEFINIR](tesoreria/docs/NOTES_PARA_DEFINIR.md)

## Estado

| Fase | Estado |
|---|---|
| F0 Bootstrap · F1 Excel (lectura + write-back) · F4 Matching + dedup | ✅ con tests |
| F2 Conector service desk | ✅ interfaz + adaptador mock · ⏳ adaptador real (plataforma por confirmar) |
| F3 IA · F5 Grafo · F6 Servidor/scheduler/panel · F7 Servicio Windows · F8 Smoke | ⏳ |

## Estructura

```
tesoreria/
├── config.py              configuración desde .env
├── data/excel_io.py       lectura del Excel + marca en la columna de control
├── matching/              normalizadores, días hábiles, dedup y matcher (Decimal, determinista)
├── servicedesk/           interfaz del conector + adapters/ (mock; real por confirmar)
├── ai_agents/ prompts/    extractor del comprobante y redactor del motivo (F3)
├── graph/                 flujo LangGraph (F5)
├── server/                FastAPI + scheduler + dashboard (F6)
├── scripts/               create_tables.sql, generar_excel_mock.py
└── tests/
```

## Desarrollo local (Windows)

```powershell
cd tesoreria
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env                       # completar; sin EXCEL_PATH usa el Excel mock
.venv\Scripts\python scripts\generar_excel_mock.py
.venv\Scripts\python -m pytest
```

Durante el desarrollo **solo se usan datos ficticios** (`runtime/` está fuera del repo).

## Despliegue en la VM (resumen; la guía completa llega en F7)

```powershell
git clone https://github.com/mago811/agente_laurso_tesoreria.git
cd agente_laurso_tesoreria\tesoreria
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env                       # credenciales y ruta del Excel SOLO en la VM
# actualizar:  git pull  →  pip install -r requirements.txt  →  reiniciar el servicio
```
