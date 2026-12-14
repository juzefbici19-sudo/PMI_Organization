"""Connessione al database SQLite del gestionale."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
DB_PREDEFINITO = Path(os.environ.get("GESTIONALE_DB", "dati/gestionale.db"))


def connetti(percorso: str | Path | None = None) -> sqlite3.Connection:
    percorso = Path(percorso or DB_PREDEFINITO)
    if str(percorso) != ":memory:":
        percorso.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(percorso))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    from .bilancio import inizializza
    from .materiali import migra
    from .fatture import migra as migra_fatture
    inizializza(conn)
    migra(conn)
    migra_fatture(conn)
    from .gestione import migra as migra_gestione
    migra_gestione(conn)
    from .commesse import migra as migra_commesse
    migra_commesse(conn)
    return conn
