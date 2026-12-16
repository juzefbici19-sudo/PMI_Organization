"""Connessione al database SQLite del gestionale."""
from __future__ import annotations

import os
import contextvars
import socket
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


# Chi sta facendo le modifiche, per lo storico: lo imposta il web a ogni richiesta.
# utente = profilo (quando ci saranno gli accessi con password), dispositivo = nome del PC o IP del telefono.
_chi: contextvars.ContextVar[tuple[str | None, str | None]] = contextvars.ContextVar("chi", default=(None, None))


def nome_pc() -> str:
    try:
        return socket.gethostname() or "questo PC"
    except OSError:
        return "questo PC"


def imposta_chi(utente: str | None = None, dispositivo: str | None = None) -> None:
    _chi.set((utente, dispositivo))


def registra_funzioni(conn: sqlite3.Connection) -> None:
    """Funzioni SQL usate dalle query (non dai trigger: il database resta apribile con qualsiasi programma)."""
    from .fatture import piva_pulita
    conn.create_function("PIVA", 1, piva_pulita, deterministic=True)   # confronto delle partite IVA


_DML = ("INSERT", "UPDATE", "DELETE", "REPLAC")


class Connessione(sqlite3.Connection):
    """Prima di ogni scrittura scrive 'chi' nella tabella chi_scrive, dentro la stessa transazione:
    finche' la transazione e' aperta nessun altro puo' scrivere, quindi i trigger dello storico leggono
    sempre il valore giusto, anche con piu' dispositivi collegati insieme."""
    chi_pronto = False

    def _segna_chi(self, sql: str) -> None:
        if self.chi_pronto and not self.in_transaction and sql.lstrip()[:6].upper() in _DML:
            utente, disp = _chi.get()
            super().execute("UPDATE chi_scrive SET utente = ?, dispositivo = ? WHERE id = 1",
                            (utente, disp or nome_pc()))

    def execute(self, sql, *args, **kw):
        self._segna_chi(sql)
        return super().execute(sql, *args, **kw)

    def executemany(self, sql, *args, **kw):
        self._segna_chi(sql)
        return super().executemany(sql, *args, **kw)


def riferimenti_a(conn, tabella: str) -> list[tuple[str, str]]:
    """Le colonne (tabella, colonna) che puntano alla tabella indicata, lette dai riferimenti dichiarati
    nel database: cosi' i controlli "dove e' usato" non dimenticano le tabelle aggiunte dopo."""
    out = []
    for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                             "ORDER BY name").fetchall():
        for fk in conn.execute(f'PRAGMA foreign_key_list("{t}")').fetchall():
            if fk[2] == tabella:
                out.append((t, fk[3]))
    return out


def connetti(percorso: str | Path | None = None) -> sqlite3.Connection:
    percorso = Path(percorso or DB_PREDEFINITO)
    if str(percorso) != ":memory:":
        percorso.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(percorso), factory=Connessione)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    registra_funzioni(conn)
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
    from .cataloghi import migra as migra_cataloghi
    migra_cataloghi(conn)
    from .catalogo_pdf import migra as migra_catalogo_pdf
    migra_catalogo_pdf(conn)
    from .configuratore import migra as migra_configuratore
    migra_configuratore(conn)
    from .sincro import migra as migra_sincro
    migra_sincro(conn)      # copre tutte le tabelle
    from .storico import migra as migra_storico
    migra_storico(conn)     # dopo tutte: i trigger seguono le colonne attuali
    conn.chi_pronto = True
    return conn
