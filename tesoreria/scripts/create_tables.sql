-- Schema local (SQLite) del Agente Tesorería.
-- El estado del grafo vive en el checkpointer de LangGraph; estas tablas son el registro
-- consultable por el dashboard, la auditoría append-only y el espejo de confirmaciones.

CREATE TABLE IF NOT EXISTS casos (
    thread_id            TEXT PRIMARY KEY,
    ticket_id            TEXT NOT NULL UNIQUE,
    ticket_url           TEXT,
    solicitante          TEXT,
    recibido_en          TEXT NOT NULL,             -- ISO 8601
    estado               TEXT NOT NULL,             -- Status del spec §2
    veredicto            TEXT,                      -- CONFIRMADO | NO_FIGURA | YA_CONFIRMADO | DUDOSO | PENDIENTE | ILEGIBLE
    accion               TEXT,                      -- APROBAR | RECHAZAR | ESCALAR | ESPERAR
    motivo               TEXT,
    comprobante_json     TEXT,                      -- campos extraídos + confianza (nunca el Excel)
    medio_pago           TEXT,                      -- TRANSFERENCIA | ECHEQ | CHEQUE_FISICO | DESCONOCIDO
    movimiento_fila      INTEGER,
    confirmado_en_ticket TEXT,
    writeback_ok         INTEGER NOT NULL DEFAULT 0,
    reintentos           INTEGER NOT NULL DEFAULT 0,
    resuelto_por         TEXT,                      -- agente | humano | externo
    creado_en            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
    actualizado_en       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_casos_estado ON casos (estado);

-- Auditoría append-only: los triggers impiden modificar o borrar eventos.
CREATE TABLE IF NOT EXISTS audit_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
    thread_id    TEXT,
    ticket_id    TEXT,
    evento       TEXT NOT NULL,                     -- p. ej. TOMADO, VEREDICTO, WRITEBACK, TRANSICION, COMENTARIO, ERROR
    detalle_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_ticket ON audit_events (ticket_id);

CREATE TRIGGER IF NOT EXISTS audit_events_no_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events es append-only');
END;

CREATE TRIGGER IF NOT EXISTS audit_events_no_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'audit_events es append-only');
END;

-- Espejo de las marcas escritas en la columna de control del Excel (dedup rápido y respaldo
-- si alguien borra la marca en el Excel).
CREATE TABLE IF NOT EXISTS confirmaciones (
    ticket_id       TEXT PRIMARY KEY,
    fila            INTEGER NOT NULL,
    fecha           TEXT NOT NULL,
    importe         TEXT NOT NULL,                  -- Decimal como texto, nunca REAL
    contraparte     TEXT,
    referencia      TEXT,
    confirmado_en   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);

-- Deduplicación de eCheqs confirmados (la cartera es solo lectura, no se marca).
CREATE TABLE IF NOT EXISTS confirmaciones_echeq (
    ticket_id       TEXT PRIMARY KEY,
    clave           TEXT NOT NULL UNIQUE,           -- numero|cuit_emisor|importe normalizados
    id_echeq        TEXT,
    numero          TEXT NOT NULL,
    cuit_emisor     TEXT NOT NULL,
    importe         TEXT NOT NULL,                  -- Decimal como texto
    confirmado_en   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime'))
);
