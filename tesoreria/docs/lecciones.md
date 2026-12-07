# Lecciones y guardrails — knowledge oficial

Reglas duras destiladas de construir **Alfonso** (agente de contratos) en producción. Todo código generado por `agent-build` debe nacer con estos fixes ya incorporados. **No copiar archivos de Alfonso** (pueden tener bugs no identificados); generar código limpio que respete estas lecciones.

> Cómo crece este archivo: los candidatos nuevos se anotan primero en `bitacora-mejoras.md`. Solo se promueven acá tras revisión humana.

---

## Las 11 lecciones críticas (bugs resueltos en producción)

1. **`vercel.json`**: usar formato `builds` + `routes` con entry `api/index.py`. FastAPI NO se autodetecta en el directorio `api/`.
2. **Checkpointer Postgres**: mantener el pool vivo como **singleton**. Un `async with ... return` cierra la conexión antes de que `ainvoke` la use → falla. Pool persistente, `prepare_threshold=None`, autocommit (para convivir con el pooler de Neon).
3. **Firma de webhook**: Resend usa **Svix** (`svix-id`, `svix-timestamp`, `svix-signature` sobre el **body crudo**), no un HMAC casero. Verificar con la librería svix o los inbound reales se rechazan.
4. **Colisión de paquete**: la carpeta de agentes NO puede llamarse `agents/` (sombrea el SDK `openai-agents` y rompe en prod). Usar **`ai_agents/`**.
5. **Endpoint de inbound**: el body/adjuntos se bajan de `GET /emails/receiving/{id}`, **no** `/emails/{id}` (ese es para enviados → 401).
6. **Generador en loop**: un LLM orquestando tools de Drive no termina (loopea). Solución: el LLM genera **texto Markdown** y el código hace Drive/Docs de forma **determinística**.
7. **Parseo de salidas LLM**: extraer el JSON con **regex** y caer a un **default**; nunca `json.loads` directo sobre la salida del modelo (un clasificador que crashea tumba todo el manejo de respuestas).
8. **Ruteo de respuestas**: usar un **punto de entrada condicional** en el grafo. Si hay un identificador del caso existente (p. ej. `doc_id`) → entra por el clasificador; si no → entra por el parser. Si no, las respuestas entran por el parser y se rompe el flujo.
9. **Flujo de firma / adjuntos**: pasar al clasificador si hay adjunto (`has_pdf_attachment`) y bajar el adjunto con el `attachment_id` correcto.
10. **Webhooks multi-proyecto**: los eventos `email.received` de Resend son **globales por cuenta**. Filtrar por `to` en cada handler para que cada agente procese solo lo suyo.
11. **Logo en Docs**: Google Docs solo inserta imágenes desde una **URL pública** (PNG/JPEG, no SVG ni base64). Servir `/logo.png` desde la propia app.

---

## Lecciones de cálculo y concurrencia (promovidas 2026-06-12, proyecto Alaya)

12. **Números sagrados.** Cantidades, precios y descuentos salen **siempre** del parser; el generador LLM solo aporta texto (conceptos normalizados, interpretación de notas). Si el LLM agrega o quita ítems, se descarta su lista y mandan los del parser (`_enforce_numbers`). Importes y totales se calculan en **código con `Decimal`**, nunca el modelo. Reglas duras como el vencimiento se calculan en código (pedido > condiciones del cliente > default), no las decide el LLM.
13. **Transiciones de estado optimistas** contra carreras. `UPDATE ... SET status=nuevo WHERE id=? AND status=ANY(esperados) RETURNING id`: si el estado ya cambió (p. ej. la factura se pagó un segundo antes de que el cron la recordara), la transición no aplica y la acción se omite. Candado barato que convive con autocommit + el pooler de Neon, sin `SELECT FOR UPDATE`.
14. **Cron con presupuesto de tiempo + idempotencia.** Cortar el lote a ~240 s (bajo el límite de 300 s de la función) y dejar el resto para la corrida siguiente. Marcar la unidad de trabajo (regla recurrente) como ejecutada **antes** de producir el efecto: ante un corte a mitad, preferible una factura faltante (se detecta y repone) que una duplicada.
15. **Cálculo fiscal determinista y multi-tasa.** El IVA va **por línea** (21/10/4 mezclados en una factura); la cuota se calcula sobre la **base agregada de cada tasa** (criterio AEAT), no sumando redondeos por línea. Todo con `Decimal` + `ROUND_HALF_UP`.

---

## Checklist de producción (verificar antes de desplegar)

- [ ] Carpeta de agentes llamada `ai_agents/` (no `agents/`).
- [ ] Firma Svix verificada sobre el body crudo.
- [ ] Filtro por `to` activo.
- [ ] Pool de Postgres persistente (no `async with ... return`).
- [ ] Punto de entrada condicional (trigger vs respuesta).
- [ ] Parseo robusto de salidas LLM (regex + fallback).
- [ ] Generación con LLM → Markdown; el código formatea (sin loops de tool-calling).
- [ ] Importes/totales/fechas-límite calculados en **código con `Decimal`**, nunca el LLM (L12, L15).
- [ ] Transiciones de estado críticas con candado optimista si hay cron + eventos (L13).
- [ ] Cron con presupuesto de tiempo + idempotencia (marcar antes de producir el efecto) (L14).
- [ ] Aprobaciones HITL sensibles con segunda prueba de autenticidad (no solo el `From`).
- [ ] Gate SSO del dashboard en `server/auth.py`, activable por `WF_SSO_SECRET` (la UI exige pase del portal; `/api/*` y `/chat` detrás de la sesión; `AGENT_ID` = slug del agente).
- [ ] Formato/logo/adjuntos en `try/except` (falla con gracia).
- [ ] Secretos en `.gitignore` (`.env`, credenciales, tokens).
- [ ] `CRON_SECRET` si hay endpoints de cron.
- [ ] Datos de prueba limpiados antes de producción.

---

## Principios de diseño (no son bugs, son criterio)

- **Event-driven, sin proceso vivo.** Cada evento da un paso y termina; el estado se persiste.
- **Falla con gracia.** Cada integración externa aislada en `try/except`; lo decorativo nunca rompe el core.
- **Humano en el loop** para decisiones sensibles, por email con `[REF:thread_id]`.
- **Validación con iteración**: si faltan datos mínimos, pedírselos a **quien solicitó** (no al dueño) y esperar, sin generar.
- **Multi-empresa por configuración**, nunca por código.
- **El `From` de un email es falsificable** (promovido 2026-06-12). Una aprobación HITL sensible (emitir, anular, aprender una preferencia) no debe confiar solo en que el remitente *parezca* el dueño. Necesita una segunda prueba de autenticidad — token de un solo uso enviado solo al buzón del dueño, link firmado, o validación DKIM/SPF/DMARC alineado del correo. El mecanismo se decide por agente; el principio no es opcional. (En Alaya el token quedó implementado pero en pausa tras `REQUIRE_APPROVAL_TOKEN`; el agujero sigue abierto mientras esté apagado.)
- **Cumplimiento fiscal declarado** (promovido 2026-06-12). Un agente que emite facturas en España debe integrar el registro verificable oficial (Verifactu/AEAT: encadenamiento por hash + QR + remisión) o **declarar explícitamente la limitación** en el documento (leyenda configurable) hasta hacerlo. Nunca emitir como "válido" algo que no cumple la norma vigente.
- **Localización del output: español de España, siempre** (promovido 2026-06-12, instrucción del usuario). Todo texto que un agente produce de cara a sus usuarios finales (emails a clientes y al dueño, recordatorios, respuestas, UI del dashboard, PDFs, y los prompts que generan ese texto) va en **español de España**, registro formal (cliente de «usted»), **nunca** en el voseo/rioplatense con el que el usuario me habla. Distinguir dos planos: la conversación con el usuario (su estilo, informal) vs. el output del agente (España, profesional). Los prompts del generador y del respondedor deben instruir explícitamente "redacta en español de España, registro formal; nunca voseo". Detección de input puede aceptar varios estilos (p. ej. reconocer «dale» como aprobación); solo el output se normaliza. (Comentarios de código y docs internas del proyecto quedan fuera: son comunicación con el dev, no del agente.)
- **Todo agente se entrega con su propio dashboard** (promovido 2026-06-16, instrucción del usuario). **No es de ningún agente en particular** (ni Alaya, ni ninguno): es un **entregable estándar para todos**. Cada agente incluye un **dashboard embebido propio** servido por su FastAPI (`GET /dashboard` + `GET /api/*` + `POST /chat`), con la **identidad de marca Workforce AI by Lobox** (azul Signal `#2348FF` + oro, tipografías Syne + Space Mono, wordmark con caja «AI», panel «Hablar con el agente», estado *online* + reloj) y con **KPIs/vistas adaptados a la tarea de ese agente** —cada uno muestra cosas distintas según lo que hace—. No es opcional. La **estética es idéntica en todos los agentes** (mismo shell, misma identidad de marca, mismos componentes: KPI cards, tabla, panel de chat); **lo único que cambia es el contenido** (qué KPIs, qué columnas, qué vistas) según lo que hace cada agente. P. ej. el dashboard de un agente de facturación y el de uno comercial se ven iguales, pero uno muestra cobros/vencidas y el otro pipeline/conversiones.
- **Portal por cliente (lanzador de apps) que centraliza sus agentes** (promovido 2026-06-16, instrucción del usuario; estándar de plataforma, no de un agente). Si un cliente tiene uno o más agentes, **NO** se le dan dashboards sueltos: se le entrega **un portal** con **login (usuario/contraseña)** que, tras autenticar, muestra una **grilla de apps** —un bloque por agente, con su **ícono y función**, estilo lanzador (tipo Odoo)— y abre el dashboard de cada uno (mismo shell e identidad Workforce AI by Lobox; el contenido lo pone cada agente).
  - **Registry-driven:** un **registro `cliente → agentes`** (nombre, función, ícono, **URL donde vive ese agente**) alimenta la grilla. **Dar de alta un agente = agregar una entrada al registro** → es un **paso del `agent-build`** («este cliente ya tiene tal agente, registrarlo como app»). No se tocan los demás agentes.
  - **Un solo shell, dos modos de despliegue (NO dos proyectos):** la mayoría de los casos van **en la nube como SaaS** (portal hosteado, multi-cliente, agentes en Vercel); algunos son **entrega local/on-prem** (el mismo shell en la infra del cliente, single-cliente, agentes en su infra). **Mismo código**; el modo lo decide la **configuración** (registro + auth + multi-tenant on/off). El registro abstrae **dónde vive cada agente** (URL), así sirve a ambos. No es un SaaS atado a nuestra nube ni un producto separado.
  - **Shell común + módulos por agente** (cada agente expone sus `/api/*` y su dashboard); el portal nunca reescribe agentes. Con un solo agente, la grilla tiene una sola app.
  - **Iconografía Workforce** propia para las apps (estilo del manual: lineal, monocroma + Signal), a promover al manual de marca.
- **Acceso al dashboard por pase firmado del portal (SSO), nunca por URL** (promovido 2026-06-16, proyecto Alaya; estándar de plataforma, no de un agente). Es la **mitad de enforcement** del portal: el dashboard de un agente **no se abre solo con la URL**. El portal autentica al cliente y, si tiene derecho a **ese** agente, lo redirige a `<deploy>/sso?wf_token=…` con un **pase JWT de vida corta** (HS256, ~60 s, leeway 60 s para desfase de reloj). El agente **confía** en el pase (no lo emite):
  - **Valida** la firma con `WF_SSO_SECRET` (compartido con el portal), exige `agent == "<su-slug>"` (**rechaza pases de otro agente** — clave en el modelo registry-driven con varios agentes) y, opcional, que `client` esté en `WF_ALLOWED_CLIENTS`.
  - Si es válido, abre **su propia sesión** —cookie `httpOnly` + `secure` + `samesite=lax`, ~8 h, firmada con `AGENT_SESSION_SECRET` **propio del agente** (no el del portal)— y sirve la UI. Pase inválido/vencido/de otro agente/cliente no permitido → `/acceso-denegado`.
  - La **API del dashboard** (`/api/*`, `/chat`) queda detrás de la **misma sesión** (o del `DASHBOARD_TOKEN` Bearer, para acceso programático): con el gate activo **no hay acceso anónimo**, ni a la página ni a los datos. Webhooks (Resend/WhatsApp) y cron **no** pasan por el gate (tienen sus propios secretos).
  - **Se activa por env (patrón del repo, fail-open):** solo si `WF_SSO_SECRET` está seteado; sin esa env la UI queda abierta (dev/demo) con aviso por log, así una env faltante no bloquea el deploy. Vive en `server/auth.py` (reutilizable, `AGENT_ID` = slug del agente). Dar de alta el agente en el portal = apuntar su `base_url` a la ruta **`/sso`** del deploy.
- **Distinción de marca del output vs. del panel.** El **dashboard** usa la identidad Workforce AI by Lobox. En cambio, lo que el agente **envía a terceros** (emails, documentos) usa la **estética del cliente final** del tenant, no la de Workforce AI.

---

## Promovidas 2026-06-25 (Tesorería · Jazmín · Gonzalo)

### Lecciones técnicas nuevas

16. **Placeholders sueltos en SQL → cast obligatorio (psycopg/Postgres).** Un `%s` sin contexto de columna (`%s IS NULL`, `%s IS NOT NULL`, `= ANY(%s)`) hace que Postgres no pueda inferir el tipo → `IndeterminateDatatype`. Castear: `%s::text IS NULL`, `ANY(%s::text[])`. Corolarios: **los mocks de DB ocultan el SQL real** → todo agente con DB lleva un **smoke de integración** (`tests/test_db_integration.py`) guardado por `DATABASE_URL` (se salta sin DB); y un endpoint **`GET /health?deep=1`** (env presentes + `SELECT 1` + error legible) para depurar 500 opacos en serverless. (Gonzalo)

### Principios de diseño nuevos

- **Minimizar la superficie de datos que toca el LLM nube** (Tesorería). El cálculo/matching pesado y el dato sensible en bloque (toda una base de movimientos, todo un repositorio) se procesan en **código local determinista**; el LLM solo ve el **dato puntual** indispensable (un comprobante, un documento). Destraba el "no quiero IA en la nube con mis datos" sin obligar a un modelo local; si ni el mínimo se acepta → fallback a LLM local.
- **Guardrail de frescura: no emitir un negativo si la fuente de verdad aún no cubre el período consultado** (Tesorería). Ante "sin coincidencia", chequear si la fuente tiene registros con `fecha ≥ fecha_evento`; si los hay → negativa firme; si no → estado `PENDIENTE` + re-verificación. Evita falsos negativos por *timing* de carga de fuentes que se actualizan por lotes.
- **Deduplicación con marca en la fuente + respuesta que cruza-referencia el caso previo** (Tesorería). Generaliza L13/L14: la idempotencia no vive solo en el estado interno; se puede **marcar la propia fuente de verdad** (p. ej. una columna de control: `chequeado · caso #N`). Un input repetido que matchea algo ya marcado → se **rechaza** referenciando el caso anterior ("Confirmado anteriormente en #XXX"), no se re-procesa. Una fuente declarada **read-only admite un write-back acotado a una columna de control** sin tocar la data; marcar **antes** de cerrar la acción.
- **No scrapear fuentes de terceros con ToS restrictivos para productos comerciales** (Gonzalo). Es riesgo legal del cliente. Preferir **dataset que aporte el cliente** (Excel/CSV sembrado una vez) o **API por contrato**. Lookup defensivo (try/except → default).
- **Localización (refina la regla de "español de España siempre")** (Jazmín). Default = **español de España formal**; cuando el agente sirve a **varios países** (audiencia multi-país, p. ej. Iberoamérica), el output se **adapta al país/locale del tenant**. Sigue valiendo: nunca trasladar el voseo informal del usuario al output; lo que cambia es que España pasa de **único** a **default/fallback**.
- **Datos estables del cliente salen de config, no se re-preguntan por caso** (Jazmín). El eje 3 mezcla dos cosas: **config del tenant** (país, organismo, branding, zona — se setean en el onboarding) y **datos del caso** (se piden por consulta). Re-preguntar lo que es config es fricción: se setea una vez y se reusa.
- **Entregables de cara al cliente llevan la marca del cliente** (Tesorería/Garantizar; refuerza "output a terceros = estética del cliente"). El **deck de aprobación** y todo material que ve el cliente usan **su** identidad (colores, tipografía, wordmark), no Workforce AI. Nota práctica: la identidad de un cliente **rara vez se extrae por fetch del sitio** (render JS); tomarla de **capturas o del manual de marca**, nunca inventar hex. Distinguir el **registro de voz**: conversación con el usuario = informal; output del agente y decks al cliente = registro formal del cliente.
- **Los fixes específicos del canal email aplican solo si hay inbound de email** (Jazmín). En un agente **chat-first / trigger-web** (sin webhook de correo), **L3** (firma Svix), **L5** (descarga de inbound), **L9** (adjuntos de inbound) y **L10** (filtro por `to`) son **N/A**; no tratarlos como obligatorios en el checklist.

### Checklist de producción — casillas nuevas

- [ ] Placeholders SQL sueltos casteados (`::text`/`::text[]`) + smoke de integración con DB real (L16).
- [ ] Si el dato sensible es masivo: el LLM solo ve el dato puntual; el resto es código local.
- [ ] Deduplicación con marca en la fuente antes de cerrar la acción (idempotencia).
- [ ] Output localizado al país del tenant (España = default); nunca voseo del usuario.
- [ ] En agentes chat-first/trigger-web: L3/L5/L9/L10 marcadas N/A, no pendientes.

---

## Promovidas 2026-06-25 (Alaya — memoria conversacional multi-turno)

Síntoma que las disparó: "le paso la dirección y me la vuelve a pedir; se pierde en una conversación de 3-4 mensajes". Aplican a **cualquier agente conversacional** (chat/email/relay) que complete datos en varios mensajes — es decir, casi todos.

### Lecciones técnicas nuevas

17. **El parser conversacional debe recibir el contexto del caso al completar datos.** La memoria entre mensajes es el estado estructurado del caso (en el checkpoint), no un historial; cada mensaje se **re-parsea aislado**. En los estados de "completar" (faltan datos del cliente, falta el PO, faltan ítems), hay que pasarle al parser el **contexto ya extraído** (`previous`); sin él, el LLM no mapea el fragmento suelto ("la dirección es X", "el PO es 123") al campo que faltaba → el caso queda incompleto y se **repite la pregunta**. Cablear `parse_request(..., previous=state["parsed"])` cuando `awaiting` es de completar. El merge **determinista en código** (preservar pedido + acumular datos) queda como red de seguridad, no como mecanismo único. Anti-patrón detectado en Alaya: el prompt del parser decía "integra con el contexto previo" pero el código pasaba `None` — **el `previous` existía y nunca se cableó** (contrato prompt↔código roto). Por eso es un bug latente probable en TODOS los agentes hermanos generados del mismo molde.
18. **Invariante: todo retorno que deja el caso en `pending_data` (esperando un dato) DEBE setear un `awaiting` de "completar".** Si un nodo pide un dato pero no marca `awaiting`, el mensaje siguiente entra como **pedido nuevo** (sin merge ni ruteo de continuación) y se pierde el contexto. Vale para faltan-datos-de-cliente, falta-PO y faltan-ítems/importe por igual. Recomendado: un **único helper** que setee a la vez `status=pending_data` + `awaiting=<completar>` + registre el pendiente, para no olvidarlo en ningún camino. (En Alaya faltaba en el camino del PO y en el de faltan-ítems.)

### Principios de diseño nuevos

- **Retomar por entidad (referencia suelta).** Cuando el usuario aporta un dato faltante **sin** el hilo original ("te conseguí el PO", "la dirección de Acme es…", típico del **chat**; el email ya rutea por `[REF:thread_id]`), hay que localizar el caso **por entidad** (cliente). Patrón: un **índice consultable** `pending_cases` (`cliente_id, thread_id, falta, resumen`) — **separado** de las notas/preferencias permanentes (estado transitorio que se **borra al cerrar**; lo permanente nunca se borra), **sin duplicar el estado vivo** (sigue en el checkpoint; el índice es solo puntero + resumen). Intent `aportar_dato` en el parser → nodo `resume_pending` que resuelve el cliente (pregunta si falta), **desambigua** si hay varios (por número **o** por descripción contra el resumen) y entrega `resume_target` (thread destino) + `resume_message`; el handler hace una **segunda invocación** sobre ese thread (no invocaciones anidadas del grafo). El estado transitorio de un caso es **por caso, no por cliente** (un cliente puede tener varios a medias).
- **No mezclar estado transitorio con memoria permanente.** Las "notas/preferencias del cliente" (permanentes, se aplican siempre) y los "pendientes del caso" (transitorios, se crean y se borran) son **campos/tablas distintas**, justamente porque su ciclo de vida es opuesto. Meter lo transitorio en las notas permanentes las ensucia y convierte un "falta el PO" en instrucción perpetua.

### Checklist de producción — casillas nuevas

- [ ] El parser recibe el contexto previo al completar datos (no parsea fragmentos sueltos aislados) (L17).
- [ ] Todo retorno `pending_data` setea un `awaiting` de completar — invariante, sin excepción de camino (L18).
- [ ] Estado transitorio de "pendiente" separado de las notas/preferencias permanentes del cliente.
- [ ] Si el usuario puede aportar datos sueltos por chat: índice `pending_cases` + retomar por entidad con desambiguación.

---

## Promovidas 2026-07-06 (Calígula — asistente personal, motor + domain pack)

Origen: traspaso Jazmín → Calígula (`Traspaso.md` del repo de Calígula) — el primer agente TIPO "asistente personal" (ver `template-agentes.md` §13). Jazmín tenía la profesión hardcodeada; Calígula la extrajo a datos.

### Lecciones técnicas nuevas

19. **El dominio se extrae a datos (pack), no se forkea el código.** Para crear Calígula hubo que forkear Jazmín y extirpar lo civil a mano. El motor generalizado (prompt base con placeholders + `domains/<pack>/` + loader con validación) crea el asistente siguiente con 6 archivos de datos. Regla: si dos agentes comparten motor y difieren solo en persona/skills/taxonomía → es un pack, no un fork.
20. **Placeholders de persona con `str.replace`, nunca `str.format`.** Los prompts traen llaves JSON de ejemplo; `format` revienta con `KeyError`. (`domains/loader.py::aplicar_persona`)
21. **Nada que dependa del pack se evalúa en import-time.** Todo consumo del pack va detrás de una función (con `lru_cache` si conviene) + un `reset_caches()` central que también limpia los caches de los consumidores — si no, los tests de switching de pack ven el pack anterior. (`domains/loader.py`)
22. **Especialistas desde markdown: el slug del frontmatter es un nombre de tool de OpenAI.** Validarlo en el loader (`^[a-z0-9-]{1,50}$`, ASCII, único en el pack), no descubrirlo en runtime con un 400 del API.
23. **Flag `origen_no_confiable` en el contexto del turno.** Cuando el turno lo dispara contenido externo (email entrante, webhook), las acciones salientes (enviar email, crear tarea) se bloquean — anti prompt-injection estructural, complementa "el `From` es falsificable". `tenant_id`/`usuario` viajan en el RunContext del SDK, **nunca** como parámetros que el modelo pueda escribir.

### Aplicabilidad de los fixes por tipo de agente

- **Proceso de negocio email-driven** (Alfonso y derivados): aplican TODOS los fixes y checklists de este archivo (L1–L18).
- **Chat-first / trigger-web con scaffold propio** (Jazmín, Gonzalo): L3/L5/L9/L10 son **N/A** (ya promovido 2026-06-25; el reporte del checklist debe marcarlas N/A, no pendientes).
- **Asistente personal motor + pack** (Calígula): los 11 fixes y el checklist de producción de scaffold **no se tildan** — el motor ya los resuelve o no aplican, y `agent-build` NO genera código. En su lugar aplican: `validar_pack()` + suite del motor + el checklist de deploy de abajo. L19–L23 aplican a todo trabajo sobre el motor o sus packs.

### Checklist de deploy de un asistente (motor + pack)

- [ ] Pack en `domains/<pack>/` con `validar_pack()` sin errores y la suite del motor en verde (corre sin claves ni DB).
- [ ] Knowledge generado por IA marcado `estado: borrador` + listado en `NOTES_PARA_DEFINIR.md`; revisión humana antes de producción.
- [ ] Proyecto Vercel nuevo apuntando al repo del motor, con `DOMAIN_PACK=<pack>`.
- [ ] Neon: DB del deployment con `scripts/create_tables.sql` + `scripts/vector.sql` aplicados; seed del tenant.
- [ ] Envs del motor completas (fuente de verdad: `.env.example` en la raíz de `workforce-assistant-engine`): OpenAI, Neon, Resend, Kapso, SSO (`WF_SSO_SECRET` + `AGENT_SESSION_SECRET`), kill-switches.
- [ ] Webhooks: Resend inbound (firma verificada) y Kapso/WhatsApp apuntando al deploy; si hay WhatsApp, plantilla HSM aprobada en Meta.
- [ ] Alta en el portal del cliente: `base_url` → `<deploy>/sso` (registry-driven, igual que cualquier agente).
- [ ] Smoke: `/health`, conversación de prueba verificando nombre/persona del pack, un documento generado con el membrete del pack.
