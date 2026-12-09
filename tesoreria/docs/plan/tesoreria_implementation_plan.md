# Plan de implementación — Agente Tesorería

Orden de construcción del template, **adaptado al perfil local-first + service desk**:
**datos → conector service desk → IA → matching/dedup → grafo → servidor → empaquetado/deploy → smoke.**
Cada paso es un checklist accionable. Las lecciones (`L#`) que aplican van anotadas.

> Diferencias con un agente nube/email: el canal es un **service desk por API** (no IMAP/SMTP); la
> "respuesta" es **aprobar/rechazar el ticket** y la plataforma rutea el mail; el Excel se **lee y se
> marca** (write-back de una columna de control) para deduplicar comprobantes ya confirmados.

---

## Fase 0 — Bootstrap del proyecto

- [ ] Estructura: `api/`, `server/`, `servicedesk/`, `graph/`, `ai_agents/` (**nunca** `agents/`, L4), `prompts/`, `matching/`, `data/`, `tools/`, `scripts/`.
- [ ] `requirements.txt`: `langgraph`, `openai`/`openai-agents`, `psycopg`/`sqlite3`, `openpyxl`, `pandas`, `requests`/cliente del service desk, `python-dotenv`, `fastapi`, `uvicorn`, `apscheduler`.
- [ ] `config.example.env`: conector del service desk (tipo, base_url, credenciales, id de cola, mapeo de estados, campo de comentario), Excel (ruta, mapeo de columnas, columna de control), reglas (tolerancias, ventana, días de pendiente), modelo LLM.
- [ ] `.gitignore`: `.env`, credenciales, tokens, `data/` (comprobantes), `*.db`.

## Fase 1 — Datos: Excel local, lectura + write-back (`data/excel_io.py`)

- [ ] Leer el `.xlsx` sincronizado con `openpyxl`. Nunca copiar ni subir el archivo.
- [ ] **Mapeo de columnas por tenant** + **columna de control** para el write-back.
- [ ] Normalizadores: importe→`Decimal`; fecha→`date`; contraparte/CBU canónicos.
- [ ] `movimientos_desde(fecha)` para el guardrail de frescura.
- [ ] **Write-back acotado**: marcar un movimiento como `chequeado/imputado · ticket #N` + fecha en la columna de control, **sin tocar** la data bancaria. En `try/except`: si la escritura falla (archivo abierto/bloqueado), encolar reintento, no romper el core.
- [ ] `scripts/create_tables.sql`: `casos` + `audit_events` (append-only) + índice de comprobantes confirmados (espejo del Excel para dedup rápido).

## Fase 2 — Conector del service desk (`servicedesk/`)

- [ ] `connector.py`: interfaz con `listar_pedidos_nuevos()`, `descargar_comprobante(ticket)`, `comentar(ticket, texto)`, `transicionar(ticket, estado, motivo)`.
- [ ] `adapters/`: implementación concreta según la plataforma (**por confirmar**: Jira SM / ServiceNow / GLPI). Empezar con un **adapter mock** para desarrollar el flujo sin la plataforma real.
- [ ] Autenticación y `base_url` por config; credenciales solo en el contenedor (on-prem).
- [ ] Idempotencia: marcar/recordar tickets ya tomados para no reprocesar en cada poll.

## Fase 3 — Agentes LLM (`ai_agents/` + `prompts/`)

- [x] `extractor.py` + `prompts/extractor.txt`: extractor con **visión** del comprobante → JSON + `confidence` por campo.
  Interfaz `ExtractorComprobante` + `OpenAIExtractor` (PDF como `file`, imagen como `image_url`) + `MockExtractor`
  (desarrollo). Un fallo técnico es `ExtractorError` (reintento), nunca ILEGIBLE. Probado con `gpt-4o` sobre comprobante ficticio.
  - [x] Parseo **regex + fallback** (L7); nunca `json.loads` directo.
  - [x] Los **números los manda el extractor** (L12); el LLM no inventa importes.
- [x] ~~`motivo.py` + `prompts/motivo.txt`~~ → `servicedesk/motivos.py`: **plantillas deterministas** (formal, español
  de España). Cambio respecto del spec: con LLM habría que mandarle datos del movimiento del Excel, que nunca sale.
- [x] `scripts/sembrar_mock.py`: comprobantes ficticios (PDF/PNG/JPG) + tickets simulados, uno por caso del smoke test.

## Fase 4 — Matching determinista + deduplicación (`matching/`)

- [ ] `dedup.py`: ¿el comprobante corresponde a un movimiento **ya marcado** como confirmado? → veredicto `YA_CONFIRMADO` + motivo "Confirmado anteriormente en el ticket #XXX".
- [ ] `matcher.py`: **importe exacto al centavo** (`Decimal`); CBU o contraparte mínimo; ref/fecha corroboran; **±3 días hábiles**.
- [ ] Scoring → veredicto: `CONFIRMADO` / `DUDOSO` / `NO_FIGURA` / `PENDIENTE`.
- [ ] **Guardrail de frescura**: sin match → `movimientos_desde(fecha)` ¿hay? Sí → `NO_FIGURA`; No → `PENDIENTE`.
- [ ] Tests unitarios: confirmado, duplicado (ya en ticket previo), desfase de fecha, doble candidato, comisión, período no cargado.

## Fase 5 — Grafo y flujo (`graph/`)

- [x] `state.py`: `TypedDict` del caso (con `ticket_id`, `confirmado_en_ticket`, `accion`, `motivo`) + enum `Status` (§2 del spec).
  Estados en reposo añadidos: `ESPERANDO_COMPROBANTE`, `CONFLICTO` (Excel marcado pero un humano resolvió el ticket), `ERROR` (reintento).
- [x] `nodes.py`: `tomar_pedido`, `extraer`, `verificar` (matching con dedup por marca), `write_back`, `aprobar`, `rechazar`, `escalar`, `esperar`, `pedir_comprobante`, `registrar_error`.
  Un fallo técnico deja el caso en `ERROR` y se reintenta; tras 5 fallos del caso, escala (los del Excel no cuentan: son del sistema).
- [x] `edges.py`: router de veredicto → acción. Punto de entrada condicional (L8) según el estado persistido: nuevo → tomar; `PENDIENTE` → re-verificar; `ESCALADO`/`CONFLICTO` → no se toca.
- [x] `graph.py`: ensamblado + checkpointer SQLite (`runtime/checkpoints.db`). **Idempotencia (L13/L14):** marcar el movimiento **antes** de transicionar a Aprobado; transición con candado optimista para no pisar resoluciones humanas.
- [x] `ciclo.py`: una corrida del poll (presupuesto de tiempo, reconciliación de casos resueltos fuera del agente, reapertura de tickets que vuelven a la cola) + `data/db.py` (espejo de casos, auditoría, confirmaciones) + `scripts/correr_ciclo.py`.
  Bloqueo de archivo (`runtime/ciclo.lock`): una sola corrida por máquina. Dedup de respaldo: las confirmaciones
  de la base local reponen marcas borradas del Excel. Revisión independiente aplicada (marca huérfana → CONFLICTO,
  respuesta vacía del modelo → reintento, ticket ilegible → reintento, aprobado reabierto → escala).

## Fase 6 — Servidor, scheduler y dashboard (`server/`)

- [x] `server/main.py` (FastAPI): `GET /dashboard`, `GET /api/*` (DB local), `POST /chat`, `GET /health` (`?deep=1`).
- [x] `server/scheduler.py` (APScheduler): **poll horario** de la cola del service desk; **re-verificación** de `PENDIENTE`; **escalado** de pendientes vencidos. Presupuesto de tiempo + idempotencia (L14).
- [x] `server/dashboard.html`: shell del panel; KPIs (aprobados / rechazados / duplicados / dudosos / pendientes / ilegibles) + tabla de casos con N° de ticket + panel de chat.
- [x] `server/auth.py`: gate SSO, `agent == "tesoreria"`; `/api/*` y `/chat` detrás de la sesión. **Cerrado por defecto** (ver nota).
- [x] `audit_events`: registrar cada veredicto/acción/write-back (append-only, falla con gracia).

> **Notas de la construcción (2026-10-28):**
> - **Gate cerrado por defecto** en lugar del fail-open del KB: sin `WF_SSO_SECRET` el panel no abre, salvo
>   `ALLOW_OPEN_ACCESS=1` (desarrollo). Es el criterio ya aplicado en el motor (bitácora) y aquí pesa más:
>   el panel puede borrar una marca del Excel.
> - **Chat sin LLM** (`server/chat.py`): las consultas tocan datos derivados del Excel, que no pueden ir a la nube.
>   Reconoce consultas frecuentes (resumen, revisión, pendientes, conflictos, errores, ticket, próximo ciclo).
> - **Resolución de CONFLICTO** desde el panel (`graph/conflictos.py`): *mantener* (queda imputado) o *liberar*
>   (borra la marca del Excel —solo si cita ese ticket y tiene el formato del agente— y de la base local). Corre
>   con el mismo bloqueo que el ciclo.
> - **Scheduler dentro del servidor**: un solo proceso (`scripts/iniciar_servidor.py`); lun-vie 9-18 en la zona de
>   `ZONA_HORARIA`, salta `FERIADOS`, una corrida a la vez. Cada corrida queda en la auditoría (`CICLO`).
> - Acciones POST exigen `application/json` (defensa CSRF, también en modo abierto).

## Soporte eCheqs v1 (ampliación 2026-12-07 / 2026-12-09)

- [x] Paso 1: `MedioPago`, campos eCheq en `Comprobante`, validación módulo 11 de CUIT, `CUITS_PROPIOS`, prompt eCheq/cheque físico y frescura bajada a 1 día hábil.
- [x] Paso 2: paquete `cartera/` (`CarteraEcheqs`, `EcheqRecibido`, `MockCarteraEcheqs`, `crear_cartera`) y `sembrar_cartera`.
- [x] Paso 3: `matching/matcher_echeq.py` + tabla local `confirmaciones_echeq` (`clave` única).
- [x] Paso 4: despacho por `medio_pago` en `nodes.py`, `CONFLICTO` generalizado y textos en `servicedesk/motivos.py`.
- [x] Paso 5: columna «Medio» y KPIs/chat en el panel + actualización de documentación.
- [ ] Fuente real de cartera: adaptador InterAPIs o export (pendiente de confirmación con Interbanking).

## Fase 7 — Empaquetado y despliegue on-prem

> **Actualización 2026-10-27:** la VM de Garantizar es **Windows sin Docker**. El despliegue pasa a ser
> un **servicio de Windows** (venv de Python + FastAPI + scheduler), actualizado con `git pull` desde el
> repo privado. Los ítems de Docker de abajo se reemplazan por su equivalente en servicio Windows.
> Hay que informar el cambio a Seguridad (ver `docs/NOTES_PARA_DEFINIR.md` §7).

- [ ] `Dockerfile` + `docker-compose.yml`: un servicio (FastAPI + scheduler), volumen montado a la **carpeta sincronizada del Excel** (lectura/escritura) y volumen para la DB local.
- [ ] Variables por `.env` montado (no horneadas). Credenciales del service desk solo en el host.
- [ ] `restart: unless-stopped` + healthcheck.
- [ ] Doc de instalación para IT del cliente: montar la carpeta del Excel, configurar el conector del service desk (URL, credenciales, cola, estados), setear `.env`, `docker compose up -d`.

## Fase 8 — Smoke test end-to-end + limpieza

- [ ] Pedido con comprobante de un pago real → **Aprobado** + write-back en el Excel; la plataforma rutea adelante.
- [ ] Reenvío del **mismo comprobante** ya confirmado → **Rechazado** "Confirmado anteriormente en el ticket #XXX".
- [ ] Pago inexistente con período cargado → **Rechazado** "No figura".
- [ ] Pago de hoy con período no cargado → **Pendiente**; al cargar el Excel, re-verifica y aprueba.
- [ ] Doble candidato → **Dudoso** + escalado a tesorería.
- [ ] Comprobante ilegible / sin adjunto → **Rechazado** / comentario pidiendo reenvío.
- [ ] Verificar que el Excel **no se copió ni salió**, que solo el comprobante tocó el LLM, y que el write-back quedó **solo** en la columna de control.
- [ ] Limpiar datos de prueba (DB local + marcas de control de prueba) antes de producción.

---

## Checklist de producción (del KB)

- [ ] Carpeta de agentes `ai_agents/` (no `agents/`).
- [ ] Parseo robusto de salidas LLM (regex + fallback).
- [ ] Importes/fechas en **código con `Decimal`**, nunca el LLM (L12/L15).
- [ ] Dedup antes del matching; nunca re-confirmar un comprobante ya confirmado.
- [ ] Write-back marcado **antes** de transicionar (idempotencia, L14); transición con candado optimista (L13).
- [ ] Conector del service desk aislado; credenciales solo on-prem.
- [ ] Lectura/escritura del Excel en `try/except` (falla con gracia; nunca tumba el core).
- [ ] Gate SSO del dashboard activable por `WF_SSO_SECRET`.
- [ ] Secretos en `.gitignore` (`.env`, credenciales).
- [ ] Datos de prueba limpiados antes de producción.
