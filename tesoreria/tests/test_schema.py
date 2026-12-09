import sqlite3
from pathlib import Path

import pytest

SQL = (Path(__file__).resolve().parent.parent / "scripts" / "create_tables.sql").read_text(encoding="utf-8")


@pytest.fixture
def db():
    con = sqlite3.connect(":memory:")
    con.executescript(SQL)
    con.executescript(SQL)  # idempotente
    yield con
    con.close()


def test_audit_events_es_append_only(db):
    db.execute("INSERT INTO audit_events (ticket_id, evento) VALUES ('T-1', 'TOMADO')")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE audit_events SET evento = 'X'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("DELETE FROM audit_events")


def test_un_caso_por_ticket(db):
    db.execute("INSERT INTO casos (thread_id, ticket_id, recibido_en, estado) VALUES ('a', 'T-1', '2026-10-27', 'TOMADO')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO casos (thread_id, ticket_id, recibido_en, estado) VALUES ('b', 'T-1', '2026-10-27', 'TOMADO')")


def test_confirmaciones_echeq_clave_unica(db):
    db.execute(
        "INSERT INTO confirmaciones_echeq (ticket_id, clave, numero, cuit_emisor, importe) "
        "VALUES ('T-1', '12345|30712345671|120000.00', '12345', '30712345671', '120000.00')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(
            "INSERT INTO confirmaciones_echeq (ticket_id, clave, numero, cuit_emisor, importe) "
            "VALUES ('T-2', '12345|30712345671|120000.00', '12345', '30712345671', '120000.00')"
        )
