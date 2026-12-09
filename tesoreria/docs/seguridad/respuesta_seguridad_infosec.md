# Respuesta a Seguridad de la Información — Agente de Tesorería

Documento de respuesta al requerimiento previo a la aprobación. Cada punto se responde de forma
exacta y trazable contra el diseño aprobado ([spec](../spec/tesoreria_spec.md) + [plan](../plan/tesoreria_implementation_plan.md)).

> **Estado de la solución:** Fases 0 a 6 y soporte eCheqs v1 construidos y validados con **datos mockeados**
> (180+ tests automatizados). **Aún NO desplegada en producción.** Pendiente: adaptador real del service desk,
> fuente real de cartera de eCheqs, guía de servicio de Windows y revisión de seguridad previa a producción.

---

## 1. Finalidad de la aplicación

Automatizar la **verificación de pagos reportados** en Tesorería. Ante un pedido creado en el service
desk (con un comprobante adjunto), el agente extrae los datos del comprobante, los **verifica contra el
Excel unificado de movimientos bancarios** y **aprueba o rechaza** el pedido, dejando el motivo.

- **No ejecuta pagos ni mueve fondos.** No opera cuentas ni inicia transferencias. Es una función de
  **conciliación/verificación** que solo lee movimientos y resuelve el estado de un documento.
- Casos que resuelve: pago confirmado (aprueba), no figura (rechaza), comprobante ya confirmado antes
  (rechaza citando el ticket previo), coincidencia dudosa (escala a una persona), sin datos legibles
  (rechaza/pide reenvío), período aún no cargado (espera y reintenta).

## 2. Desarrollador / proveedor responsable

- **Responsable:** el sector de **Tesorería** (desarrollo **interno**; no interviene un proveedor externo).
- **Modo de desarrollo:** construido **bajo supervisión de los empleados**, con herramientas de
  **No-code / "Vibe Coding" asistido por Claude Code**.
- **Datos durante el desarrollo:** **en ningún momento se usan datos reales.** El sistema se arma y valida
  únicamente con **datos mockeados**. La solución **offline** recién opera con el **Excel real** una vez validada.
- **Evolución del almacenamiento:** el Excel podrá **migrarse a una base local SQLite/PostgreSQL** según las
  sugerencias de Seguridad.
- **Revisión de seguridad:** la solución **se somete a revisión de seguridad antes de la puesta en producción.**
- **Modelo de ejecución:** **on-premise** (contenedor en infraestructura de la empresa), con documentación
  técnica y transferencia de conocimiento (KT).

## 3. Tipo de información procesada

- **Información financiera (sensible):**
  - **Movimientos bancarios unificados** (el Excel): fecha, importe, contraparte, CBU/cuenta, referencia.
  - **Cartera de eCheqs recibidos** (solo lectura local): número, CUIT emisor, importe, estado, fechas.
  - **Comprobantes de pago** adjuntos al pedido: importe, fecha, nro de operación/referencia/eCheq, contraparte, CBU/CUIT, banco.
- **Datos operativos:** identificador del pedido/ticket y solicitante (los provee el service desk).
- **Alcance del tratamiento:**
  - El **Excel completo de movimientos y la cartera de eCheqs se procesan solo localmente** (lectura) y **nunca salen** del entorno del cliente.
  - Lo único que se envía a un servicio externo (proveedor LLM) son **los campos de un (1) comprobante por caso**, para su extracción/lectura (OCR). No se envían movimientos bancarios ni el Excel.
- No se procesan datos de tarjetas, contraseñas de home-banking ni credenciales bancarias.

## 4. Ubicación de almacenamiento de los datos

Todo el almacenamiento es **on-premise**, dentro del contenedor en infraestructura del cliente. **No hay base de datos ni backend en la nube.**

| Dato | Ubicación | Notas |
|---|---|---|
| Excel de movimientos | Carpeta sincronizada del cliente (OneDrive/SharePoint), montada en el contenedor | Se **lee** local; el agente **escribe solo una columna de control** (marca "chequeado · ticket #N"). No se copia ni se sube. |
| Estado de casos + auditoría | Base local (SQLite o PostgreSQL) dentro del contenedor | Traza append-only de cada acción (`audit_events`). |
| Comprobantes descargados | Carpeta temporal local del contenedor (`data/`) | No se reenvían a terceros salvo los campos extraídos (ver punto 3). |
| Egreso externo | Proveedor LLM (nube) | **Solo** los campos de un comprobante por caso. Sujeto a la política de datos del proveedor. **Opción de mitigación:** reemplazable por un **LLM local** (sin egreso) si Seguridad lo requiere. |

- **Durante el desarrollo NO se usan datos reales** (solo datos mockeados). El **Excel real** se incorpora únicamente en la solución **offline** ya validada.
- **Migración prevista:** los movimientos podrán migrarse del Excel a una **base local SQLite/PostgreSQL** según las sugerencias de Seguridad.

## 5. Mecanismo de autenticación

- **Panel de operación (dashboard):** acceso por **SSO** — pase **JWT firmado (HS256)** emitido por el
  portal y validado con secreto compartido (`WF_SSO_SECRET`), exigiendo que el pase corresponda a este
  agente (`agent == "tesoreria"`). Con pase válido abre una **sesión propia** por **cookie httpOnly +
  secure + samesite=lax** firmada con secreto propio (`AGENT_SESSION_SECRET`). Sin pase válido → acceso
  denegado. La API del panel queda **detrás de la misma sesión** (o un token Bearer para acceso
  programático); sin sesión no hay acceso anónimo.
- **Service desk:** el conector se autentica contra la API del service desk con **credencial/token de una
  cuenta de servicio**, almacenada solo en el contenedor.
- **Scheduler/cron:** interno al contenedor, sin endpoint público. Si se expusiera alguno, protegido por secreto (`CRON_SECRET`).
- **Proveedor LLM:** API key propia, en el contenedor.
- **Gestión de secretos:** todas las credenciales viven en **variables de entorno montadas** (no horneadas en la imagen, no en el repositorio; `.env` y credenciales en `.gitignore`).

## 6. Tecnologías utilizadas

- **Lenguaje:** Python 3.
- **Orquestación de flujo:** LangGraph (estado por caso, checkpointer local).
- **IA:** modelo con visión de **OpenAI** — usado **solo** para extraer los datos del comprobante.
- **Lectura/escritura de datos:** openpyxl / pandas (Excel local).
- **Servidor / API:** FastAPI + Uvicorn. **Scheduler:** APScheduler.
- **Base de datos:** SQLite o PostgreSQL **local** (en el contenedor).
- **Integración service desk:** conector vía **API REST** contra el **"Service Desk"** interno de la empresa;
  el conector es modular y se implementa contra la API que exponga esa plataforma.
- **Empaquetado / ejecución:** Servicio de Windows con entorno virtual de Python (actualización desde diseño inicial Docker; VM Windows sin Docker).
- **No utiliza** servicios de nube para hosting/estado/correo (no Vercel, no base en la nube, no envío de correo por el agente; las notificaciones las dispara el propio service desk).

## 7. Requerimientos de instalación y permisos

- **Host:** un equipo/servidor con **Docker**. **Sin IP pública entrante** (el agente hace *polling*
  **saliente**; no expone servicios a Internet salvo el panel interno, que puede restringirse a la red interna).
- **Acceso a archivos:** lectura/escritura sobre la **carpeta sincronizada del Excel**, montada como
  volumen. La escritura se limita a la **columna de control** (no modifica los datos de movimientos).
- **Conectividad saliente (HTTPS):** hacia la **API del service desk** (interna) y hacia la **API del
  proveedor LLM** (nube). *(Si se opta por LLM local, se elimina el segundo destino.)*
- **Cuenta de servicio del service desk (mínimo privilegio):** permisos solo para **leer la cola de
  Tesorería, descargar adjuntos, comentar y cambiar el estado** de esos tickets. Nada más.
- **Permisos del sistema:** ejecutar el contenedor y montar los volúmenes. **No requiere privilegios de
  administrador** adicionales en el equipo.
- **Volúmenes persistentes:** carpeta del Excel (RW acotado) + volumen de la base de datos local.

## 8. Evidencia de pruebas o revisión de seguridad

- **Situación actual (declarada con transparencia):** las fases 0 a 6 y el soporte eCheqs v1 ya están
  construidos y validados contra **datos ficticios/mockeados**. **No se han procesado datos reales ni se ha
  desplegado en la VM productiva**, y **todavía no se realizó la revisión de seguridad previa a producción.**
- **Desarrollo y validación con datos mockeados:** el sistema se construye y prueba **sin datos reales**;
  el Excel real solo se usa en la solución offline ya validada. **Antes del pase a producción, la solución
  se somete a una revisión de seguridad.**
- **Plan de pruebas comprometido (Fase 8 del plan, smoke end-to-end):** pago real → aprobado; mismo
  comprobante repetido → rechazado citando el ticket previo; pago inexistente con período cargado →
  rechazado ("no figura"); pago de período no cargado → pendiente y re-verificación; doble candidato →
  dudoso + escalado; comprobante ilegible/sin adjunto → rechazado/pide reenvío. Verificaciones de
  seguridad incluidas: que el Excel **no se copió ni salió**, que **solo el comprobante** tocó el LLM, que
  el write-back quedó **solo** en la columna de control, y limpieza de datos de prueba antes de producción.
- **Controles de seguridad ya incorporados por diseño** (auditables en spec/plan):
  1. Residencia de datos **on-premise**; mínimo egreso (solo un comprobante por caso; opción LLM local).
  2. Secretos fuera del repositorio y de la imagen (variables de entorno).
  3. **Autenticación** del panel por SSO + sesión firmada; sin acceso anónimo a datos.
  4. **Mínimo privilegio** de la cuenta de servicio del service desk.
  5. **Trazabilidad**: auditoría append-only de cada verificación/acción.
  6. **Integridad de la fuente**: escritura acotada a una columna de control; no altera los movimientos.
  7. **Idempotencia / anti-carrera** en las transiciones (no re-procesa ni pisa resoluciones humanas).
- **Propuesta a Seguridad:** coordinar una **revisión de seguridad previa a producción** (revisión de
  configuración del contenedor, gestión de secretos y del flujo de datos) como condición de pase a
  productivo. Se entregará el código fuente y esta documentación para su evaluación.

---

### Punto abierto para decisión de Seguridad
- **Egreso al LLM en la nube vs. LLM local** (puntos 3 y 4): definir si Seguridad acepta que los campos de
  **un comprobante** se procesen en un **LLM en la nube**, o si se exige un **modelo local** (sin egreso).
  El diseño soporta ambas opciones; es la decisión de seguridad más relevante y se **deja asentada para que
  la defina Seguridad**.
