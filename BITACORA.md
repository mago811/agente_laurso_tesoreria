# Bitácora — Agente Tesorería

Una entrada por sesión de trabajo: qué se pidió, qué se cambió, qué puede afectar y cómo volver atrás.

---

## 2026-12-07 — Diseño del soporte de eCheqs (sesión Antigravity)

- **Pedido:** retomar el proyecto desde `TRASPASO_ANTIGRAVITY.md` y abrir un PR con el trabajo.
- **Estado de partida:** las notas del 06/12 ya estaban commiteadas en `main` (`a6cde59`), así que el
  paso 1 del traspaso ya estaba hecho. Se arrancó por el paso 2: diseñar los eCheqs antes de codear.
- **Cambios (rama `diseno/echeqs`):**
  - `tesoreria/tests/test_extractor.py`: agregado `headers={}` al `SimpleNamespace` de `request` en
    `test_fallo_de_api_es_error_tecnico_no_ilegible` por compatibilidad con la versión actual de `openai`
    (168 tests en verde).
  - `tesoreria/docs/diseno/echeqs.md`: propuesta de diseño (extractor con `medio_pago` y campos de eCheq,
    interfaz `CarteraEcheqs` con adaptador mock, `matcher_echeq.py`, dedup en la tabla local
    `confirmaciones_echeq`, textos del ticket, escenarios de prueba y orden de implementación en 5 PRs).
  - `tesoreria/docs/NOTES_PARA_DEFINIR.md`: sección nueva con las preguntas abiertas del diseño.
  - `README.md`: enlace a la propuesta de diseño y a esta bitácora.
  - `BITACORA.md`: este archivo (lo pide el traspaso).
- **Qué puede afectar:** no se tocó código productivo; solo documentación y un mock en un test. Suite completa en verde (168 passed).
- **Cómo volver atrás:** no mergear el PR, o revertir su commit de merge en `main`.
---

## 2026-12-07 — eCheqs Paso 1: modelo, extractor, frescura y smoke OCR real

- **Pedido:** avanzar con la implementación de eCheqs según el diseño aprobado y probar el OCR real con la
  API key cargada en `.env`.
- **Cambios (rama `feat/echeqs-paso1`, desde `diseno/echeqs`):**
  - `tesoreria/matching/modelos.py`: agregado `MedioPago` (`TRANSFERENCIA`, `ECHEQ`, `CHEQUE_FISICO`,
    `DESCONOCIDO`) y campos `medio_pago`, `numero_echeq`, `id_echeq`, `cuit_emisor`, `fecha_pago` en `Comprobante`.
  - `tesoreria/matching/normalizar.py`: validación módulo 11 de CUIT (`cuit_valido`, `normalizar_cuit`) y
    `normalizar_numero_echeq`.
  - `tesoreria/config.py` y `tesoreria/.env.example`: `REGLA_FRESCURA_DIAS_HABILES` bajado a `1` día hábil;
    agregado `CUITS_PROPIOS`.
  - `tesoreria/prompts/extractor.txt`, `tesoreria/ai_agents/extractor.py`, `tesoreria/ai_agents/extractor_mock.py`:
    clasificación de `medio_pago`, extracción de campos de eCheq y cheque físico, fallback regex, validación
    de CUIT emisor y descarte de `CUITS_PROPIOS`.
  - `tesoreria/matching/matcher.py`, `tesoreria/graph/state.py`, `tesoreria/servicedesk/motivos.py`:
    `datos_minimos` por medio de pago, serialización de `Comprobante` y etiquetas de faltantes.
  - `tesoreria/scripts/sembrar_mock.py` y `tesoreria/tests/`: ajustado `T-1006` al nuevo guardrail de 1 día
    hábil y agregados tests unitarios de CUIT, número de eCheq, parseo y `CUITS_PROPIOS`.
- **Verificación:** `pytest` → **170 passed**; smoke real con `OpenAIExtractor` (`gpt-4o`) sobre
  `comprobante_T-1001.pdf` ficticio → extracción 100 % correcta.
- **Cómo volver atrás:** no mergear el PR del Paso 1 o revertir en `main`.
---

## 2026-12-09 — eCheqs Paso 2: paquete cartera/ con adaptador mock

- **Pedido:** avanzar en paralelo con el Paso 2 del diseño de eCheqs.
- **Cambios (rama `feat/echeqs-paso2`, desde `feat/echeqs-paso1`):**
  - `tesoreria/cartera/`: nuevo paquete con `CarteraEcheqs`, `EcheqRecibido`, `CarteraError`,
    `CarteraNoDisponible` (`interfaz.py`), `MockCarteraEcheqs` (`adapters/mock.py`) y `crear_cartera` (`factory.py`).
  - `tesoreria/config.py` y `tesoreria/.env.example`: `CARTERA_KIND`, `CARTERA_ESTADOS_RECIBIDO`,
    `CARTERA_ESTADOS_INVALIDOS` y `REGLA_ECHEQ_FRESCURA_DIAS_HABILES=1`.
  - `tesoreria/scripts/sembrar_mock.py`: agregado `sembrar_cartera` para generar `runtime/mock/cartera_echeqs.json`.
  - `tesoreria/tests/test_cartera.py`: tests de lectura, filtrado por fecha, errores de sistema y config.
- **Verificación:** `pytest` → **173 passed**.
- **Cómo volver atrás:** no mergear el PR del Paso 2 o revertir en `main`.
---

## 2026-12-09 — eCheqs Paso 3: matcher_echeq y deduplicación local

- **Pedido:** continuar con el Paso 3 del diseño de eCheqs.
- **Cambios (rama `feat/echeqs-paso3`, desde `feat/echeqs-paso2`):**
  - `tesoreria/matching/matcher_echeq.py`: matching determinista por `numero + cuit_emisor + importe`,
    desempate opcional por `id_echeq`, estados recibidos/inválidos/desconocidos y guardrail de frescura.
  - `tesoreria/matching/modelos.py`: campos `echeq` y `candidatos_echeq` en `ResultadoMatch`.
  - `tesoreria/config.py`: exportadas las constantes `ESTADOS_RECIBIDO_DEFAULT` y `ESTADOS_INVALIDOS_DEFAULT`.
  - `tesoreria/scripts/create_tables.sql` y `tesoreria/data/db.py`: tabla `confirmaciones_echeq`
    (`clave` única) y métodos `clave_echeq`, `registrar_confirmacion_echeq`, `confirmaciones_echeq`,
    `borrar_confirmacion_echeq`.
  - `tesoreria/tests/test_matcher_echeq.py` y `tesoreria/tests/test_schema.py`: tests de escenarios E1..E8,
    desempate por `id_echeq`, frescura y dedup idempotente en SQLite.
- **Verificación:** `pytest` → **180 passed**.
- **Cómo volver atrás:** no mergear el PR del Paso 3 o revertir en `main`.
---

## 2026-12-09 — eCheqs Paso 4: integración en grafo, conflictos y motivos

- **Pedido:** continuar con el Paso 4 del diseño de eCheqs.
- **Cambios (rama `feat/echeqs-paso4`, desde `feat/echeqs-paso3`):**
  - `tesoreria/graph/state.py`: `medio_pago`, `echeq_match`, `candidatos_echeq` y helpers `echeq_a_dict`/`echeq_de_dict`.
  - `tesoreria/scripts/create_tables.sql` y `tesoreria/data/db.py`: columna `medio_pago` en `casos` (con migración automática).
  - `tesoreria/servicedesk/motivos.py`: plantillas de eCheq (CONFIRMADO, YA_CONFIRMADO, NO_FIGURA, DUDOSO, PENDIENTE)
    y `motivo_cheque_fisico`.
  - `tesoreria/graph/nodes.py`: `Contexto.cartera`, `CarteraNoDisponible` como error sistémico, despacho por
    `medio_pago` en `verificar` (`ECHEQ`, `CHEQUE_FISICO`, transferencia) y `write_back` (`confirmaciones_echeq`).
  - `tesoreria/graph/conflictos.py`: liberar conflictos de eCheq borrando `confirmaciones_echeq`.
  - `tesoreria/tests/test_motivos.py` y `tesoreria/tests/test_grafo_echeq.py`: cobertura end-to-end del grafo
    para eCheqs (`ACTIVO`, `EMITIDO-PENDIENTE`, duplicado, `REPUDIADO`, `CHEQUE_FISICO`, `CONFLICTO` y falla sistémica).
- **Verificación:** `pytest` → **183 passed**.
- **Cómo volver atrás:** no mergear el PR del Paso 4 o revertir en `main`.
---

## 2026-12-09 — eCheqs Paso 5: panel, chat local y documentación

- **Pedido:** completar el Paso 5 (último paso del soporte eCheqs v1).
- **Cambios (rama `feat/echeqs-paso5`, desde `feat/echeqs-paso4`):**
  - `tesoreria/data/db.py`, `tesoreria/server/consultas.py`, `tesoreria/server/dashboard.html`:
    conteos por `medio_pago`, columna «Medio» en la tabla de casos, desglose `eCheqs / transfs` en KPIs y ficha
    con datos del eCheq.
  - `tesoreria/server/chat.py`: soporte para consulta `echeqs` y medio de pago en detalle de ticket (sin LLM).
  - `tesoreria/tests/test_servidor.py`: test de KPIs, tabla y chat para casos de eCheq.
  - `README.md`, `tesoreria/docs/spec/tesoreria_spec.md`, `tesoreria/docs/plan/tesoreria_implementation_plan.md`,
    `tesoreria/docs/seguridad/respuesta_seguridad_infosec.md`: actualizados al estado actual (eCheqs v1 sobre mock,
    frescura a 1 día hábil, prueba real con `gpt-4o` y despliegue en servicio de Windows).
- **Verificación:** `pytest` → **184 passed**.
- **Cómo volver atrás:** no mergear el PR del Paso 5 o revertir en `main`.
- **Pendiente:** definir la fuente real de cartera (InterAPIs / export) y adaptador del service desk (InvGate) para
  pasar de mock a producción, más F7 (guía servicio de Windows) y F8 (smoke end-to-end).
