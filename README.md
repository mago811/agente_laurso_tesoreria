# Agente Tesorería (Laurso · Garantizar)

Verifica los comprobantes de pago (transferencias y eCheqs) que llegan como pedidos al service desk
contra los movimientos bancarios (Excel) o la cartera de eCheqs y **aprueba o rechaza** el ticket con su
motivo. La propia plataforma envía los avisos. Corre **on-premise** en una VM Windows; los movimientos
y la cartera nunca salen de la empresa y al LLM solo van los campos de un comprobante por caso.

- Diseño: [spec](tesoreria/docs/spec/tesoreria_spec.md) · [plan](tesoreria/docs/plan/tesoreria_implementation_plan.md) · [respuesta a Seguridad](tesoreria/docs/seguridad/respuesta_seguridad_infosec.md)
- Decisiones abiertas: [NOTES_PARA_DEFINIR](tesoreria/docs/NOTES_PARA_DEFINIR.md)
- Propuesta en revisión: [diseño de eCheqs](tesoreria/docs/diseno/echeqs.md) · historial de sesiones: [BITACORA](BITACORA.md)
- Traspaso para seguir en otra sesión (Antigravity): [TRASPASO_ANTIGRAVITY](tesoreria/docs/TRASPASO_ANTIGRAVITY.md)

## Estado

| Fase | Estado |
|---|---|
| F0 Bootstrap · F1 Excel (lectura + write-back) · F4 Matching + dedup | ✅ con tests |
| F2 Conector service desk | ✅ interfaz + adaptador mock · ⏳ adaptador real (plataforma por confirmar) |
| F3 Extractor del comprobante + motivos del ticket | ✅ OpenAI + mock, con tests · ✅ probado con `gpt-4o` sobre comprobante ficticio |
| F5 Grafo + ciclo de poll (checkpointer SQLite, idempotencia L13/L14, reconciliación) | ✅ con tests |
| F6 Servidor + scheduler horario + panel (gate SSO, resolución de CONFLICTO, chat local) | ✅ con tests |
| Soporte eCheqs v1 (diseño, extractor, `cartera/` mock, `matcher_echeq`, dedup local, grafo, panel) | ✅ con tests · ⏳ fuente real de cartera (InterAPIs / export) |
| F7 Servicio Windows · F8 Smoke | ⏳ |

## Estructura

```
tesoreria/
├── config.py              configuración desde .env
├── data/excel_io.py       lectura del Excel + marca en la columna de control
├── cartera/               interfaz de cartera de eCheqs + adapters/ (mock; fuente real por definir)
├── matching/              normalizadores, días hábiles, dedup, matcher y matcher_echeq (Decimal)
├── servicedesk/           interfaz del conector + adapters/ (mock; real por confirmar) + motivos.py
├── ai_agents/ prompts/    extractor del comprobante (OpenAI con visión / mock de desarrollo)
├── graph/                 flujo LangGraph + ciclo de poll (ciclo.py)
├── data/db.py             base local: espejo de casos, auditoría, confirmaciones
├── server/                FastAPI + scheduler del poll + panel (gate SSO, chat local sin LLM)
├── scripts/               create_tables.sql, sembrar_mock.py (Excel + comprobantes + tickets ficticios)
└── tests/
```

## Desarrollo local (Windows)

```powershell
cd tesoreria
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env                       # en desarrollo: EXTRACTOR_KIND=mock; sin EXCEL_PATH usa el Excel mock
.venv\Scripts\python scripts\sembrar_mock.py  # Excel, comprobantes y 9 tickets ficticios (re-ejecutar = reset)
.venv\Scripts\python scripts\correr_ciclo.py # una corrida del poll sobre los tickets simulados
# panel en http://127.0.0.1:8800/dashboard (en el .env de desarrollo: ALLOW_OPEN_ACCESS=1, nunca en la VM)
.venv\Scripts\python scripts\iniciar_servidor.py  # servidor + scheduler horario (lun-vie 9-18) en un solo proceso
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
