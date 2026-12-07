# Notas para definir — Agente Tesorería

Decisiones que requieren criterio humano (cliente, Seguridad, Tesorería), separadas del backlog
técnico. En el código, los puntos afectados llevan `[VERIFICAR]` / `[ABIERTO]`.

Prioridad: 🔴 bloqueante de producción · 🟠 seguridad · 🟡 negocio · 🔵 fuera de alcance.

_Última actualización: 2026-12-07 (diseño de eCheqs definido; ver §eCheqs y §14)._

---

## Decisiones del 2026-12-06 (Mauro, con lo que contó Laureano)

- **Medios de pago:** ~70 % transferencias, ~30 % eCheqs. Los eCheqs entran en la primera versión, no son un caso borde.
- **eCheq recibido = está en la cartera**, aunque Garantizar todavía no lo haya aceptado ni depositado. El estado
  **pendiente de aceptación ya cuenta como recibido**. Se verifica contra la **cartera de eCheqs**, no contra los
  movimientos de la cuenta. Clave: número de eCheq (único) + CUIT de quien lo emite + importe.
- **eCheq anulado o repudiado después de aprobar:** es otro circuito, **fuera del agente**. Tesorería avisa al área
  interesada y se le pide al cliente un cheque nuevo. El agente no reabre el pedido.
- **Dónde se mira la cartera hoy:** en la banca online de cada banco, **no en Interbanking**. Se podría empezar a
  mirar en Interbanking si sirve.
- **Pendiente con Interbanking:** ¿InterAPIs devuelve la cartera de eCheqs recibidos (número, estado, CUIT de quien
  lo emite, importe, fecha de pago)? Su web solo menciona «Depósitos echeq» en los planes. Si no la devuelve: exportar
  la cartera a un archivo, o como puente un botón «Recibido en cartera» en el panel con los datos ya extraídos.
- **Movimientos de las transferencias:** todos los bancos que usan están en Interbanking. Se propone traerlos por
  InterAPIs consultivas a una base local en la VM, en vez del Excel en SharePoint (ver la respuesta a Seguridad).
- **Service desk:** probablemente **InvGate** (por confirmar con una captura). Las personas entran con doble factor;
  el agente necesita **credenciales OAuth de aplicación** creadas por Sistemas, con permisos mínimos.

---

## eCheqs — decisiones y pendientes del diseño (2026-12-07)

Diseño aprobado en [`docs/diseno/echeqs.md`](diseno/echeqs.md), listo para implementar desde el adaptador `mock`.

**Definido el 2026-12-07:**
- **Fuente inicial:** desarrollar contra el adaptador `mock` mientras se confirma con Interbanking si InterAPIs devuelve la cartera.
- **Comprobante eCheq:** trae número de eCheq, CUIT emisor, importe y fecha; a veces trae `id_echeq` (opcional para corroborar/desempatar).
- **Repudiado / anulado antes de aprobar:** escalar a Tesorería (`DUDOSO`), no rechazar directo.
- **Cheques en papel:** leerlos con OCR como un comprobante más (`CHEQUE_FISICO` extrayendo todos sus campos).
- **Frescura:** **1 día hábil** para cartera de eCheqs y bajar también a **1 día hábil** en transferencias (§14).
- **Estados «recibido»:** lista configurable por env (`EMITIDO-PENDIENTE`, `ACTIVO`, `ACTIVO-PENDIENTE`, `CUSTODIA`, `DEPOSITADO`, `PAGADO`, `ENDOSADO`); cualquier estado desconocido escala como `DUDOSO`.

**Pendiente:**
- 🔴 **Fuente real de la cartera:** confirmar si InterAPIs la devuelve; si no, definir export de la banca online (formato) o botón «Recibido en cartera» en el panel.
- 🟡 **Capturas de ejemplo:** conseguir 2 o 3 comprobantes de eCheq (con datos tapados o ficticios) para ajustar el prompt.
- 🟠 **Seguridad:** la cartera es una fuente nueva de datos financieros (queda en la VM, no va al LLM). Informarlo junto con el cambio a servicio de Windows (§7).

---

## 🔴 Bloqueantes de producción

1. **Plataforma del service desk.** Sin confirmar (Jira SM / ServiceNow / GLPI / otra). Hoy corre
   contra `servicedesk/adapters/mock.py`. Para el adaptador real hace falta:
   - URL base de la API accesible desde la VM y documentación de la API.
   - Cuenta de servicio con **mínimo privilegio**: leer la cola de Tesorería, bajar adjuntos,
     comentar y cambiar estado. Nada más.
   - Id de la cola/proyecto y **mapeo de estados** (cuál es "pendiente de Tesorería", cuál
     "Aprobado", cuál "Rechazado") y si el rechazo exige un campo de motivo además del comentario.
   - Confirmar que la plataforma **dispara el mail** adelante/atrás al cambiar el estado (el agente no envía correo).

2. **Cómo llega el Excel a la VM.** La VM es Windows y el agente corre como servicio. Si el Excel se
   sincroniza con el cliente de OneDrive, ese cliente **solo sincroniza con un usuario con sesión
   iniciada**; un servicio con otra cuenta puede no ver el archivo actualizado. Opciones:
   (a) carpeta de red compartida (SMB) donde Tesorería guarda el Excel, (b) usuario dedicado con
   sesión y OneDrive activo, (c) lectura vía SharePoint/Graph API. Definir con IT.

3. **Estructura del Excel real** (sin datos: basta una plantilla vacía con los mismos encabezados):
   nombre de la hoja, fila de encabezado, nombres de las columnas de fecha / importe / contraparte /
   CBU / referencia. Tesorería debe **agregar una columna `Control Agente`** (exclusiva del agente).
   Confirmar además que **CBU y contraparte del Excel son los del pagador** (cuenta de origen), que es lo
   que el extractor lee del comprobante. Cargar en `CUENTAS_PROPIAS` las cuentas de Garantizar: si el
   modelo lee por error la cuenta de destino, se descarta como identidad.

4. **Fidelidad del write-back con openpyxl.** Al guardar, openpyxl reescribe el archivo completo:
   - Las celdas con **fórmulas pierden su valor calculado en caché** hasta que alguien abra y guarde
     el archivo en Excel → si la columna de importe o fecha son fórmulas, las lecturas siguientes las
     verían vacías, esas filas se omitirían y un pago real podría dar **NO_FIGURA** (rechazo indebido).
   - Puede perder **tablas dinámicas, gráficos, imágenes o validaciones** del libro.
   Validar con una copia de la estructura real antes de producción. Si hay pérdida, alternativa:
   escribir la marca en un **libro de control aparte** (o solo en la DB local) y dejar el Excel de
   movimientos en solo-lectura.

5. **Respuesta de Seguridad sobre el LLM en la nube.** Se recibió un "aprobado" general, pero no una
   respuesta explícita al punto abierto (¿pueden los campos de **un** comprobante ir a OpenAI, o se
   exige un modelo local?). Pedir confirmación **por escrito** antes de procesar comprobantes reales.
   El extractor se construye detrás de una interfaz para poder cambiar a un modelo local.

6. **Revisión de seguridad previa a producción**, comprometida en la respuesta a Seguridad
   (`docs/seguridad/`). Entregar código + documentación.

4b. **`RUNTIME_DIR` fuera de carpetas sincronizadas.** La base local, los checkpoints y los comprobantes
   descargados no deben vivir en OneDrive/SharePoint: la sincronización puede bloquear o corromper SQLite
   y subiría los comprobantes a la nube. En la VM, `RUNTIME_DIR` apunta a una carpeta local (p. ej.
   `C:\AgenteTesoreria\runtime`). (En desarrollo el repo está en OneDrive, pero con datos ficticios.)

## 🟠 Seguridad

7. **Cambio del modelo de ejecución: de Docker a servicio de Windows.** La respuesta a Seguridad
   describe un **contenedor Docker**; la VM de Garantizar es **Windows sin Docker**, así que el agente
   corre como **servicio de Windows** en un entorno virtual de Python. Hay que **informarlo a
   Seguridad** y actualizar los puntos 4, 6 y 7 de esa respuesta. Definir la **cuenta Windows** del
   servicio (sin privilegios de administrador, acceso R/W solo a la carpeta del Excel y a `runtime/`).

8. **Exposición del panel.** Por defecto escucha solo en `127.0.0.1:8800` (`SERVIDOR_HOST`/`SERVIDOR_PUERTO`).
   Para que Tesorería lo abra desde sus equipos hay que decidir con IT: (a) escuchar en la IP interna de la VM
   con regla de firewall que solo admita la red de Tesorería, o (b) un proxy inverso con **HTTPS** delante.
   - El gate está **cerrado por defecto**: sin `WF_SSO_SECRET` no entra nadie (salvo `DASHBOARD_TOKEN`).
     Con el portal on-prem: `WF_SSO_SECRET` compartido con el portal, `AGENT_SESSION_SECRET` propio, ambos de
     **32 caracteres o más** y aleatorios. En el portal, el `base_url` del agente apunta a `<host>/sso`.
   - `WF_ALLOWED_CLIENTS` es **obligatoria** (id de Garantizar en el portal): con la lista vacía no entra nadie.
     Evita que el pase del agente de tesorería de otro cliente del portal abra este panel. Pedir el id exacto.
   - La cookie de sesión es `secure` (solo viaja por HTTPS). Si se elige (a) sin HTTPS, hay que poner
     `SESSION_COOKIE_SECURE=0`, aceptando que la sesión viaje sin cifrar por la LAN. Recomendado: (b).
   - `ALLOW_OPEN_ACCESS` **nunca** en la VM.

9. **Retención de comprobantes descargados** (`runtime/`). Definir cuántos días se conservan
   antes de borrarlos.

10. **Acceso de la VM a GitHub.** El repo es privado: usar una **deploy key de solo lectura** (o un
    token de alcance mínimo) para el `git pull`; el `.env` vive solo en la VM y nunca se versiona.

## 🟡 Negocio (Tesorería)

11. **Idioma de los comentarios en el ticket.** El spec dice español de España formal; el cliente es
    argentino. Confirmar si se mantiene España o se usa español rioplatense formal («usted», sin voseo).
    Los textos están en `servicedesk/motivos.py` (plantillas, no LLM: ver plan Fase 3); cambiar la variante
    es editar ese archivo. Validar también con Tesorería el contenido: el comentario lo lee el solicitante
    y solo lleva importe, fechas y nº de ticket.

11b. **ILEGIBLE: ¿rechazar o pedir reenvío?** Hoy el texto rechaza y pide abrir un nuevo pedido con un
    comprobante legible. Alternativa del spec: comentar pidiendo reenvío y dejar el ticket abierto.

12. **Signo de los movimientos** (`REGLA_SIGNO_MOVIMIENTO`, default `creditos`). Se asume que los
    comprobantes son **cobros** (créditos en el Excel): nunca se confirma contra un débito del mismo
    importe. Si Tesorería también verifica pagos salientes, hay que guardar la dirección esperada por
    ticket en vez de usar `ambos` (que compara valor absoluto). `[ABIERTO]`

12b. **Identidad por cuenta.** Se exige CBU/CVU completo (22 dígitos) o el número de cuenta exacto
    contra el tramo de cuenta del CBU; no se aceptan fragmentos. Si los comprobantes del cliente
    muestran la cuenta enmascarada (p. ej. `****7370`), la identidad tendrá que salir de la
    contraparte/CUIT.

13. **"Diferencia pequeña" de importe** (`REGLA_DIFERENCIA_DUDOSO_PCT`, hoy 2 %). El spec no la
    cuantifica: hasta ese porcentaje el caso se escala como DUDOSO en vez de rechazarse. `[VERIFICAR]`

14. **Guardrail de frescura.** Se definió el 2026-12-07 en **1 día hábil** (`REGLA_FRESCURA_DIAS_HABILES=1`,
    bajado desde 3) tanto para transferencias como para eCheqs: un `NO_FIGURA` firme exige movimientos hasta
    **fecha del pago + 1 día hábil** (evita rechazar un pago cuya acreditación todavía no se cargó).

15. **Dos pagos iguales, uno ya confirmado.** Si el comprobante coincide con un movimiento libre
    **y** con otro ya marcado (mismo importe y contraparte, sin referencia que los distinga), se
    escala como DUDOSO en lugar de aprobar. Decisión conservadora; confirmar.

15b. **Casos que resuelve una persona** (escalados, o el ticket aprobado a mano). El agente no sabe qué fila
    eligió Tesorería, así que **no marca el Excel**. Si se aprueba a mano, Tesorería debe escribir la marca en
    `Control Agente` (cualquier texto sirve; ver §16) o el pago podría volver a confirmarse en otro ticket.
    Posible mejora: acción "confirmar fila N" desde el panel (no construida; decidir si hace falta).

15c. **CONFLICTO.** Si el agente marcó el Excel y, antes de aprobar, una persona resolvió el ticket, el caso
    queda en `CONFLICTO` en el panel: Tesorería decide si la marca se mantiene o se borra. Mientras tanto,
    otro pedido por ese mismo pago se **escala** (no se rechaza como duplicado). El panel ofrece dos acciones:
    **Mantener marca** (el pago queda imputado a ese ticket) o **Liberar marca** (se borra del Excel y de la base
    local y el movimiento vuelve a estar libre). Ambas quedan en la auditoría con el usuario del portal.

15e. **Marca borrada en el Excel.** La base local guarda cada confirmación y la repone en memoria si la marca
    desaparece del Excel (sincronización pisada, hoja re-exportada): el pago sigue contando como confirmado
    y queda el evento `MARCA_AUSENTE_EN_EXCEL` en la auditoría. Consecuencia: borrar la marca a mano **no**
    libera el movimiento.

15f. **Ticket aprobado que vuelve a la cola.** No se re-aprueba ni se imputa otro comprobante a la misma
    fila: se comenta y se escala a Tesorería.

15d. **Tickets reabiertos.** Si un ticket rechazado vuelve a la cola de Tesorería (p. ej. el solicitante
    adjunta otro comprobante), el agente lo procesa de nuevo desde cero. Confirmar que el flujo de la
    plataforma funciona así (o si el reenvío crea un ticket nuevo).

16. **Marca manual en la columna de control.** Cualquier valor no vacío cuenta como "ya confirmado".
    Si Tesorería escribe en esa columna a mano, el agente lo tomará como marca.

17. **Feriados** (`FERIADOS`) para el cálculo de días hábiles: cargar el calendario argentino.

18. **Días en PENDIENTE antes de escalar** (`REGLA_DIAS_PENDIENTE_MAX`, hoy 5) y **horario del poll**
    (hoy: cada hora en punto, lunes a viernes de 9 a 18, hora de Buenos Aires; `POLL_DIAS`, `POLL_HORAS`,
    `ZONA_HORARIA`). Confirmar el horario laboral real de Tesorería.

18b. **Chat del panel.** Responde sin LLM (consultas frecuentes por palabras clave), porque sus datos derivan del
    Excel. Si se quisiera un chat con lenguaje libre, haría falta un modelo local o la aprobación de Seguridad.

## 🔵 Fuera de alcance (por ahora)

- Migración del Excel de movimientos a una base local SQLite/PostgreSQL (prevista en la respuesta a Seguridad).
- Extracción con LLM local (solo si Seguridad lo exige; ver punto 5).
