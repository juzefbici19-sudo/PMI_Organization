"""Connessione al database SQLite del gestionale."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def cartella_programma() -> Path:
    """La cartella del programma (dove sta AVVIA_GESTIONALE.bat, o l'eseguibile se impacchettato):
    dati, archivio dei file e ditta.json stanno sotto di lei, qualunque sia la cartella di avvio."""
    if os.environ.get("GESTIONALE_CARTELLA"):
        return Path(os.environ["GESTIONALE_CARTELLA"]).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


CARTELLA_PROGRAMMA = cartella_programma()
DB_PREDEFINITO = Path(os.environ["GESTIONALE_DB"]) if os.environ.get("GESTIONALE_DB") \
    else CARTELLA_PROGRAMMA / "dati" / "gestionale.db"


def connetti(percorso: str | Path | None = None) -> sqlite3.Connection:
    percorso = Path(percorso or DB_PREDEFINITO)
    if str(percorso) != ":memory:":
        percorso.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(percorso))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    from .fatture import piva_pulita
    conn.create_function("PIVA", 1, piva_pulita, deterministic=True)   # confronto delle partite IVA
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
    from .preventivi import migra as migra_preventivi
    migra_preventivi(conn)
    from .magazzino import migra as migra_magazzino
    migra_magazzino(conn)
    from .sincro import migra as migra_sincro
    migra_sincro(conn)      # copre tutte le tabelle
    from .storico import migra as migra_storico
    migra_storico(conn)     # dopo tutte: i trigger seguono le colonne attuali
    return conn
