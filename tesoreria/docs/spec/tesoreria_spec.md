# Spec — Agente Tesorería

> Perfil **local-first** (on-prem) y **document-centric**: el agente opera sobre los pedidos de un
> **service desk** interno (no por email), reutilizando la lógica del template (estado por caso, matching,
> HITL). Los adaptadores de borde (ingesta, datos, acción) corren en infra del cliente.

## Resumen

Cuando un solicitante crea en la intranet un **pedido a tesorería** (service desk) y adjunta un comprobante
(transferencia o eCheq), el agente **toma el pedido por API**, extrae los datos del comprobante, los
verifica contra el **Excel unificado de movimientos bancarios** (transferencias) o contra la **cartera de
eCheqs recibidos** (lectura local; ninguna de las fuentes sale de la empresa) y **aprueba o rechaza el
documento** dentro del service desk. Ese cambio de estado hace que la **plataforma dispare el mail**: hacia
adelante (sector siguiente) si aprueba, hacia atrás (al solicitante) si rechaza. El agente **no envía
correos**. Corre on-prem en una VM Windows (servicio de Windows).

---

## 0. Perfil de despliegue (lo que cambia vs. la base nube)

La lógica del agente (estado-por-caso, matching, HITL) es la del template; **cambian los adaptadores de
borde** por (a) la restricción de residencia de datos del cliente y (b) que el canal es un **service desk
documental**, no email.

| Capa | Base (nube) | Agente Tesorería (local + service desk) |
|---|---|---|
| Hosting | Vercel serverless | **Contenedor Docker** en una PC del cliente |
| Trigger | Webhook Resend Inbound | **Poll de la API del service desk** (cola de pedidos a tesorería) |
| Fuente de datos | Google Drive/Sheets API | **Excel sincronizado** (OneDrive/SharePoint), **lectura + write-back** de una columna de control |
| Estado / checkpointer | Neon PostgreSQL (nube) | **SQLite o Postgres local** (en el contenedor) |
| Salida / acción | Resend Send API (mail) | **Aprobar/Rechazar el ticket** vía API + comentario; **la plataforma rutea el mail** |
| LLM | OpenAI nube (todo el caso) | OpenAI nube **solo para el comprobante**; el matching es **código local determinista** |
| Documentos | Drive/Docs | — (la "respuesta" es el estado del documento en el service desk) |

**Frontera de datos:**
- **NO sale nunca:** el Excel de movimientos bancarios (se lee y se marca localmente; jamás se copia, sube ni va a un LLM). Credenciales del service desk (viven solo en el contenedor).
- **Sale (mínimo):** los campos de **un** comprobante por caso, enviados al LLM nube para extracción.

> El email queda fuera del agente: ni IMAP ni SMTP. El agente habla con el service desk por API; los mails
> "adelante/atrás" los emite la propia plataforma según el estado del ticket.

---

## 1. Trigger

**Poll de la API del service desk**, cada hora en horario laboral (cadencia configurable), sobre la **cola
de pedidos a tesorería**. Por cada pedido nuevo (o actualizado) el agente:
1. Lee el ticket y **descarga el comprobante** adjunto desde el service desk.
2. Lo procesa (ver flujo). El mail de aviso que recibe tesorería **no** se usa: no trae link ni adjunto.

**Conector de service desk pluggable.** La plataforma concreta está **por confirmar con el cliente**
(Jira Service Management / ServiceNow / GLPI / otra). El agente se diseña contra una **interfaz de conector**
(`servicedesk/connector.py`) con cuatro operaciones: `listar_pedidos_nuevos()`, `descargar_comprobante(ticket)`,
`comentar(ticket, texto)`, `transicionar(ticket, estado, motivo)`. Cada plataforma implementa esa interfaz.

**Triage (capas que aplican):**
1. **Filtro duro:** el ticket tiene comprobante adjunto (PDF/imagen). Si no → comenta pidiendo el comprobante / queda a la espera, no transiciona.
2. **Extracción legible:** si no se extrae un pago verificable del adjunto → `ILEGIBLE` (rechazo / pedido de reenvío).

> La capa de "intención" del template no es necesaria: la cola del service desk ya es, por definición,
> "pedidos a tesorería". No hay ruido de otros correos.

---

## 2. Schema del caso (`graph/state.py`)

| Campo | Descripción |
|---|---|
| `thread_id` | Identificador del caso |
| `ticket_id`, `ticket_url` | Pedido en el service desk |
| `solicitante` | Quien creó el pedido (lo deriva el service desk) |
| `recibido_en` | Timestamp de toma del pedido |
| `adjunto_ref` | Referencia local al comprobante descargado (no se sube a ningún lado) |
| `comprobante` | Extraído: `importe`, `fecha`, `referencia`, `contraparte`, `cbu_cuenta`, `banco` + `confidence` por campo |
| `candidatos_match[]` | Filas del Excel candidatas (para dudosos / escalado) |
| `movimiento_match` | Fila confirmada del Excel (si CONFIRMADO) |
| `confirmado_en_ticket` | Si el movimiento ya estaba marcado: N° del ticket previo (para el duplicado) |
| `veredicto` | `CONFIRMADO` \| `NO_FIGURA` \| `YA_CONFIRMADO` \| `DUDOSO` \| `PENDIENTE` \| `ILEGIBLE` |
| `accion` | `APROBAR` \| `RECHAZAR` \| `ESCALAR` \| `ESPERAR` |
| `motivo` | Texto del comentario/motivo cargado en el ticket |
| `writeback_ok` | Si la marca quedó escrita en el Excel |
| `reintentos` | Contador de re-verificaciones de casos pendientes |

**Enum `Status`:**

```
TOMADO → EXTRAYENDO → DEDUP → MATCHING
   → CONFIRMADO    (acción APROBAR  + write-back)        → CERRADO
   → NO_FIGURA     (acción RECHAZAR)                     → CERRADO
   → YA_CONFIRMADO (acción RECHAZAR, motivo ticket #XXX) → CERRADO
   → DUDOSO        (acción ESCALAR, comentario)          → ESCALADO
   → PENDIENTE     (acción ESPERAR, re-verifica)         → CONFIRMADO | NO_FIGURA | ESCALADO
   → ILEGIBLE      (acción RECHAZAR / pide reenvío)      → CERRADO
```

---

## 3. Datos mínimos obligatorios

Del **comprobante**: **`importe` + (`cbu_cuenta` o `contraparte`)** con confianza suficiente. Si no se
alcanza → `ILEGIBLE` → se rechaza el pedido (o se comenta pidiendo reenvío de un comprobante legible),
sin tocar el Excel.

---

## 4. Prompts (LLM nube)

- **Extractor de comprobante** (visión; lee PDF/imagen): → JSON `{importe, fecha, referencia, contraparte, cbu_cuenta, banco}` + `confidence` por campo.
  - L7: JSON con **regex + fallback**; nunca `json.loads` directo.
  - L12: los **números/identificadores los manda el extractor**; el LLM no inventa importes.
- **Redactor de motivo** (texto corto y formal para el comentario del ticket): convierte el veredicto en un
  motivo legible ("El pago figura acreditado el …", "No figura en los movimientos a la fecha", "Confirmado
  anteriormente en el ticket #XXX", "Comprobante ilegible: …"). Español de España, registro formal.

> No hay clasificador de respuestas de email: la "conversación" ocurre en el service desk. Si el solicitante
> actualiza el ticket, el poll lo vuelve a tomar y re-entra por el flujo.

---

## 5. Flujo (nodos / edges)

```
[poll service desk] ─► [tomar pedido + bajar comprobante] ─► [extracción (LLM)]
        │ sin adjunto                                              │ ilegible
        ▼                                                          ▼
   [comentar/esperar]                                        [RECHAZAR: ilegible]
                                                                   │
                                                                   ▼
                                                          [dedup: ¿ya confirmado?]
                                                          sí │            │ no
                                                             ▼            ▼
                                              [RECHAZAR: ya en #XXX]  [matching (código)]
                                                                          │
                                          ┌───────────────┬──────────────┼───────────────┐
                                          ▼               ▼              ▼               ▼
                                     [CONFIRMADO]    [NO_FIGURA]      [DUDOSO]       [PENDIENTE]
                                          │               │              │               │
                                  [APROBAR +        [RECHAZAR]      [ESCALAR a       [ESPERAR +
                                   write-back Excel]                  tesorería]      re-verifica]
```

- **HITL por re-entrada**: el caso queda persistido; el "resume" es el siguiente poll (re-verificación de
  `PENDIENTE`) o la resolución humana del `ESCALADO`.
- La **acción** sobre el ticket (`transicionar` + `comentar`) la ejecuta el conector; **la plataforma del
  service desk dispara el mail** adelante/atrás. El agente no envía correos.

---

## 6. Reglas de negocio (`código`, `Decimal`)

El matching y la deduplicación son **100% código determinista local** (el Excel nunca va al LLM).

**Deduplicación (antes del matching):**
- Cada movimiento confirmado queda **marcado en una columna de control del Excel** con `chequeado/imputado · ticket #N` (y espejado en la DB local).
- Si el comprobante entrante corresponde a un movimiento **ya marcado** → veredicto **`YA_CONFIRMADO`** →
  **se rechaza** con motivo **"Confirmado anteriormente en el ticket #XXX"**. No se vuelve a confirmar.

**Clave de match:**
- **Importe: exacto al centavo** (`Decimal`, sin tolerancia). Diferencia pequeña → no descarta: degrada a `DUDOSO` con la diferencia.
- **Mínimo `cbu_cuenta` o `contraparte`** coincide (normalización de nombre/CUIT/CBU).
- **Referencia / nro de operación** y **fecha** corroboran. **Ventana de fecha: ±3 días hábiles**.

**Veredictos:**

| Veredicto | Condición | Acción en el ticket |
|---|---|---|
| **CONFIRMADO** | Importe exacto + (CBU o contraparte) + (ref exacta o fecha en ventana). Un solo candidato. | **Aprobar** + write-back en el Excel |
| **YA_CONFIRMADO** | El movimiento ya estaba marcado como chequeado en un ticket previo. | **Rechazar** — "Confirmado anteriormente en el ticket #XXX" |
| **NO_FIGURA** (firme) | Sin candidato **y** el Excel **sí cubre el período** (guardrail de frescura). | **Rechazar** — "No figura en los movimientos" |
| **DUDOSO** | Match parcial, >1 candidato, o importe difiere por poco. | **Escalar** a tesorería (comentario con candidatos) |
| **PENDIENTE** | Sin candidato **y** el Excel **aún no cubre el período**. | **Esperar** + re-verifica en próximas corridas |
| **ILEGIBLE** | No se extrajeron los datos mínimos del comprobante. | **Rechazar** / pedir reenvío |

**Guardrail de frescura:** ante "sin match", el agente comprueba si la fuente tiene registros que cubran
**fecha del pago + 1 día hábil** (decisión 2026-12-07; tanto para movimientos como para cartera de eCheqs).
Sí → `NO_FIGURA` firme. No → `PENDIENTE` (no rechaza; la fuente no está actualizada para ese período;
re-verifica). Evita rechazos por *timing* de carga.

**eCheqs y cheques físicos (ampliación 2026-12-07, diseño completo en [`docs/diseno/echeqs.md`](../diseno/echeqs.md)):**
- Si `medio_pago == ECHEQ`, se verifica contra `CarteraEcheqs` (`numero + cuit_emisor + importe`), considerando
  recibido incluso `EMITIDO-PENDIENTE`. La deduplicación vive en la tabla local `confirmaciones_echeq`.
- Si `medio_pago == CHEQUE_FISICO`, el OCR extrae todos los campos y se deriva a Tesorería (`DUDOSO`).

---

## 7. Salida / acción

1. **Transición del ticket** en el service desk (`APROBAR` / `RECHAZAR`) + **comentario** con el motivo.
   La plataforma rutea el mail: **adelante** (sector siguiente) si aprueba, **atrás** (solicitante) si rechaza.
2. **Write-back en el Excel** (solo en `CONFIRMADO`): marca el movimiento en la **columna de control** con
   `chequeado/imputado · ticket #N` + fecha. Operación acotada a esa columna; la data bancaria no se altera.
   Aislada en `try/except`: si falla la escritura, el caso se registra para reintento, no se rompe el core.
3. **Registro auditable** (`audit_events`, append-only) + **dashboard** del agente (verificaciones por veredicto/acción).

---

## 8. Integraciones y scheduler

**Integraciones:**
- **Service desk** vía conector pluggable (plataforma por confirmar): listar pedidos, bajar comprobante, comentar, transicionar.
- **Excel local** (`openpyxl`, lectura + write-back de la columna de control) en la carpeta sincronizada.

**Scheduler local** (APScheduler / cron del contenedor), con presupuesto de tiempo + idempotencia (L14):
- **Poll horario** de la cola del service desk.
- **Re-verificación** de casos `PENDIENTE`.
- **Escalado** de pendientes que superan el tope de días → comentario/aviso a tesorería.
- **Idempotencia clave (L14):** marcar el movimiento como chequeado **antes** de transicionar a Aprobado evita doble confirmación si se corta a mitad.

---

## 9. HITL y casos borde

**Modo: autónomo con tope + escalado por excepción.**
- `CONFIRMADO` → aprueba solo (+ write-back). `NO_FIGURA`, `YA_CONFIRMADO`, `ILEGIBLE` → rechazan solos con su motivo.
- `DUDOSO` y **pendientes vencidos** → **escalan a tesorería** (comentario en el ticket + el ticket queda a revisión humana; no transiciona solo).
- `PENDIENTE` → **espera** y re-verifica; no resuelve hasta que el período se cargue o venza el tope.
- **Idempotencia / carreras:** transición de estado con candado optimista (L13) — si el ticket ya fue resuelto por un humano entre poll y poll, el agente no lo pisa.

---

## 10. Multi-empresa / configuración (por tenant, local)

- **Conector de service desk:** tipo de plataforma, `base_url`, credenciales, id de la cola/proyecto de tesorería, **mapeo de estados** (qué estado = Aprobado / Rechazado), campo de comentario.
- **Excel:** ruta del archivo sincronizado, **mapeo de columnas** (importe, fecha, contraparte, CBU, referencia) y **columna de control** para el write-back.
- **Reglas:** tolerancia de importe (default exacto), ventana de fecha (default ±3 hábiles), días de pendiente antes de escalar.
- **Identidad del cliente** para los textos del comentario; **modelo LLM** y credenciales de API.

---

## 11. Acceso (estándar, no se diseña por agente)

Dashboard detrás del **gate SSO del portal** (`server/auth.py`), `agent == "tesoreria"`, fail-open por
`WF_SSO_SECRET`. En modo on-prem el portal corre local.
- **Slug del agente:** `tesoreria`. **`WF_ALLOWED_CLIENTS`:** opcional.
