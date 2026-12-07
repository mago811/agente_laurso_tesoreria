# Prompt de traspaso — Agente Tesorería (Laurso · Garantizar)

> Pegá este texto completo como **primer mensaje** de la sesión de Antigravity (modelo: Claude Opus 5.5),
> con el repo ya clonado. Todos los documentos que se citan están en `tesoreria/docs/`.

---

## Quién sos y qué hacés acá

Vas a seguir el desarrollo del **Agente Tesorería** para el equipo de Tesorería de **Garantizar**
(referente: Laureano). Es un agente que **verifica comprobantes de pago**: toma los pedidos que llegan
al service desk interno con un comprobante adjunto, extrae los datos del comprobante, los busca en los
movimientos bancarios y **aprueba, rechaza o escala** el pedido con su motivo. La propia plataforma del
service desk manda los mails; el agente no envía correo.

Corre **on-premise** en una **VM Windows** de Garantizar (sin Docker: servicio de Windows con un venv de
Python). Los movimientos bancarios **nunca salen de la empresa** y al LLM solo van los campos de **un**
comprobante por caso.

## Reglas de trabajo (no negociables)

1. **Solo datos ficticios.** Nunca uses movimientos, comprobantes, CBU, CUIT ni nombres reales, ni en
   código, ni en tests, ni en mensajes. Así se lo comprometimos a Seguridad de la Información.
2. **Antes de tocar código, leé** en este orden: `README.md`, `tesoreria/docs/NOTES_PARA_DEFINIR.md`,
   `tesoreria/docs/spec/tesoreria_spec.md`, `tesoreria/docs/plan/tesoreria_implementation_plan.md`,
   `tesoreria/docs/seguridad/respuesta_seguridad_infosec.md` y `tesoreria/docs/lecciones.md` (las
   lecciones L1…L15 que cita el plan; copia del KB de la fábrica de agentes).
3. **Importes y fechas los calcula el código con `Decimal`**, nunca el LLM. El matching y la
   deduplicación son deterministas y locales. El Excel / los movimientos **jamás** van a un LLM.
4. **Secretos:** el `.env` nunca se sube. No toques `.gitignore` ni borres archivos `.env` existentes.
5. **Tests en verde antes de cada commit** (`python -m pytest`; el último repaso dio 168 en verde).
   Commits pequeños, en español, uno por cambio lógico. Rama nueva para cada trabajo; no empujar a
   `main` sin OK.
6. **Lo que requiere criterio humano** (cliente, Seguridad, Tesorería) no se decide en el código: se
   anota en `NOTES_PARA_DEFINIR.md` y en el código se marca con `[VERIFICAR]` o `[ABIERTO]`.
7. Hablá en **español**. Los textos que lee el solicitante (comentarios del ticket) están en
   `servicedesk/motivos.py`: hoy en español de España formal; está abierto si pasan a rioplatense
   formal («usted», sin voseo) — ver §11 de las notas.

## Repo y entorno

- Repo privado: `https://github.com/mago811/agente_laurso_tesoreria` (rama `main`). La sesión remota
  necesita acceso de lectura/escritura a ese repo.
- Trabajá siempre en una rama y abrí un PR contra `main`; no empujes directo a `main`.
- `tesoreria/runtime/` está fuera del repo: se regenera con el script de mock.

```powershell
cd tesoreria
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env          # desarrollo: EXTRACTOR_KIND=mock, ALLOW_OPEN_ACCESS=1, SERVICEDESK_KIND=mock
.venv\Scripts\python scripts\sembrar_mock.py     # Excel, comprobantes y 9 tickets ficticios (re-ejecutar = reset)
.venv\Scripts\python scripts\correr_ciclo.py     # una corrida del poll
.venv\Scripts\python scripts\iniciar_servidor.py # panel en http://127.0.0.1:8800/dashboard
.venv\Scripts\python -m pytest
```

(En Linux/macOS: `.venv/bin/python` y `cp`.)

## Arquitectura en una pantalla

```
tesoreria/
├── config.py            configuración desde .env
├── data/excel_io.py     lectura del Excel + marca en la columna «Control Agente» (write-back)
├── data/db.py           SQLite local: espejo de casos, auditoría append-only, confirmaciones
├── matching/            normalizadores, días hábiles, dedup y matcher (Decimal, determinista)
├── servicedesk/         interfaz del conector + adapters/mock.py + motivos.py (plantillas de texto)
├── ai_agents/ prompts/  extractor del comprobante (OpenAI con visión / mock)
├── graph/               flujo LangGraph (state, nodes, edges, graph) + ciclo.py (una corrida del poll) + conflictos.py
├── server/              FastAPI + scheduler (lun-vie 9-18 BA) + panel con gate SSO + chat local sin LLM
├── scripts/             create_tables.sql, sembrar_mock.py, correr_ciclo.py, iniciar_servidor.py
└── tests/
```

Flujo: poll del service desk → bajar comprobante → extracción (LLM) → dedup (¿ya confirmado?) →
matching → veredicto → acción.

| Veredicto | Acción |
|---|---|
| CONFIRMADO | marca en el Excel **antes** de aprobar (idempotencia L14) → Aprobar |
| YA_CONFIRMADO | Rechazar: «Confirmado anteriormente en el ticket #X» |
| NO_FIGURA | Rechazar (solo si los movimientos cubren fecha del pago + 3 días hábiles) |
| DUDOSO | Escalar a Tesorería |
| PENDIENTE | Esperar y re-verificar; escala a los 5 días |
| ILEGIBLE | Rechazar / pedir reenvío |

Estados de reposo extra: `ESPERANDO_COMPROBANTE`, `CONFLICTO` (el agente marcó el Excel pero una persona
resolvió el ticket; se resuelve desde el panel: mantener o liberar la marca), `ERROR` (reintento).

## Dónde estamos

| Fase | Estado |
|---|---|
| F0 Bootstrap · F1 Excel (lectura + write-back) · F4 Matching + dedup | Hecho, con tests |
| F2 Conector service desk | Interfaz + mock hechos · **falta el adaptador real** |
| F3 Extractor + motivos | OpenAI + mock con tests · falta probar con el modelo real |
| F5 Grafo + ciclo de poll | Hecho, con tests |
| F6 Servidor + scheduler + panel | Hecho, con tests |
| F7 Servicio de Windows · F8 Smoke end-to-end | **Pendiente** |

## Lo que cambió el 06/12 y todavía no está en el código

Conversación de Mauro con Laureano (detalle en `NOTES_PARA_DEFINIR.md`, sección «Decisiones del 2026-12-06»):

1. **eCheqs entran en la v1** (~30 % de los pagos; ~70 % transferencias). Un eCheq cuenta como **recibido
   cuando aparece en la cartera**, incluso «pendiente de aceptación». Se verifica contra la **cartera de
   eCheqs**, no contra los movimientos de la cuenta. Clave: **número de eCheq (único) + CUIT emisor +
   importe**. Anulado/repudiado después de aprobar: fuera del agente.
2. **Hoy la cartera se mira en la banca online de cada banco**, no en Interbanking. Pendiente saber si
   **InterAPIs** de Interbanking devuelve la cartera de eCheqs recibidos. Si no: exportar la cartera a
   un archivo, o como puente un botón «Recibido en cartera» en el panel.
3. **Movimientos de transferencias:** todos los bancos están en Interbanking. Propuesta: traerlos por
   **InterAPIs consultivas** (plan Básico o superior) a una base local en la VM, en vez del Excel en
   SharePoint.
4. **Service desk:** probablemente **InvGate** (falta confirmar con una captura). El agente necesita
   credenciales **OAuth de aplicación** creadas por Sistemas, con permisos mínimos (las personas entran
   con doble factor).

## Próximos pasos sugeridos (en este orden, pidiendo OK antes de cada uno)

1. **Diseñar el soporte de eCheqs** sin depender todavía de la fuente: extender el extractor
   (`numero_echeq`, `cuit_emisor`, tipo de medio de pago), el estado del caso y un matcher de eCheqs
   contra una **interfaz de cartera** con adaptador mock. Actualizar spec, plan y tests. Proponer el
   diseño antes de codear.
2. **Abstraer la fuente de movimientos** detrás de una interfaz (hoy acoplada al Excel), para poder
   enchufar InterAPIs o una base local sin tocar el matcher. Mantener el Excel como adaptador.
3. **Adaptador InvGate** del service desk, contra su API pública documentada, con un mock que imite sus
   respuestas; sin credenciales reales hasta que Sistemas las cree.
4. F7: guía e instalación como **servicio de Windows** (cuenta sin privilegios, `RUNTIME_DIR` local fuera
   de OneDrive, deploy key de solo lectura para `git pull`).
5. F8: smoke end-to-end con datos ficticios (casos en el plan, Fase 8).

## Preguntas abiertas para Laureano / Sistemas / Seguridad

Están priorizadas en `NOTES_PARA_DEFINIR.md` (🔴 bloqueantes, 🟠 seguridad, 🟡 negocio). Las más urgentes:
plataforma y credenciales del service desk; si InterAPIs devuelve la cartera de eCheqs; plantilla vacía
del Excel real (si se sigue usando); confirmación **por escrito** de Seguridad sobre mandar los campos de
un comprobante a OpenAI; avisar a Seguridad del cambio de Docker a servicio de Windows.

## Cómo cerrar cada sesión

- Actualizar `NOTES_PARA_DEFINIR.md` si se decidió algo, y la tabla de estado del `README.md`.
- Agregar una entrada en `BITACORA.md` en la raíz del repo (crearlo si no existe): fecha, qué se pidió,
  qué se cambió, qué puede afectar y cómo volver atrás (commit).
- Dejar el resumen de lo hecho y lo pendiente en el último mensaje.
