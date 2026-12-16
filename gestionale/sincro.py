"""Preparazione alla sincronizzazione futura (database locale + database online).

Ogni riga di ogni tabella riceve:
- uid: identificativo unico e stabile (non cambia tra PC diversi, a differenza dell'id numerico);
- modificato_il: data e ora (UTC) dell'ultima modifica, aggiornata da sola dai trigger.
Le righe eliminate lasciano una traccia in 'eliminazioni', cosi' un altro PC sapra' toglierle.
Nessuna funzione del gestionale dipende da queste colonne: servono solo al futuro sincronizzatore.
"""
from __future__ import annotations

import sqlite3

ADESSO = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
UID = "lower(hex(randomblob(16)))"
ESCLUSE = {"eliminazioni", "storico", "chi_scrive", "annullabili"}   # tecniche, solo di questo PC


def migra(conn: sqlite3.Connection) -> None:
    conn.execute(f"""CREATE TABLE IF NOT EXISTS eliminazioni (
        id       INTEGER PRIMARY KEY,
        tabella  TEXT NOT NULL,
        uid      TEXT NOT NULL,
        il       TEXT NOT NULL DEFAULT ({ADESSO}))""")
    tabelle = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
    for t in tabelle:
        if t in ESCLUSE:
            continue
        col = {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')}
        if "uid" not in col:
            conn.execute(f'ALTER TABLE "{t}" ADD COLUMN uid TEXT')
        if "modificato_il" not in col:
            conn.execute(f'ALTER TABLE "{t}" ADD COLUMN modificato_il TEXT')
        conn.execute(f'UPDATE "{t}" SET uid = {UID} WHERE uid IS NULL')
        conn.execute(f'UPDATE "{t}" SET modificato_il = {ADESSO} WHERE modificato_il IS NULL')
        conn.execute(f'CREATE UNIQUE INDEX IF NOT EXISTS "ux_{t}_uid" ON "{t}"(uid)')
        conn.execute(f'''CREATE TRIGGER IF NOT EXISTS "sincro_{t}_ins" AFTER INSERT ON "{t}"
            BEGIN UPDATE "{t}" SET uid = COALESCE(NEW.uid, {UID}), modificato_il = {ADESSO}
                  WHERE rowid = NEW.rowid; END''')
        conn.execute(f'''CREATE TRIGGER IF NOT EXISTS "sincro_{t}_upd" AFTER UPDATE ON "{t}"
            WHEN NEW.modificato_il IS OLD.modificato_il
            BEGIN UPDATE "{t}" SET modificato_il = {ADESSO} WHERE rowid = NEW.rowid; END''')
        conn.execute(f'''CREATE TRIGGER IF NOT EXISTS "sincro_{t}_del" AFTER DELETE ON "{t}"
            WHEN OLD.uid IS NOT NULL
            BEGIN INSERT INTO eliminazioni (tabella, uid) VALUES ('{t}', OLD.uid); END''')
    conn.commit()
