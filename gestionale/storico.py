"""Storico delle modifiche: ogni inserimento, modifica ed eliminazione sulle tabelle principali.

Lo scrivono i trigger del database, quindi vale per qualunque parte del programma (anche gli import).
Per ogni evento si salva la riga prima e dopo (JSON): le differenze si calcolano quando si mostrano.
Chi: 'dispositivo' (nome del PC, o IP e tipo per telefoni e altri PC) e 'utente' (il profilo, vuoto
finche' non ci saranno gli accessi con password, V4 del piano). Li legge dalla tabella chi_scrive, che db.Connessione aggiorna all'inizio di ogni scrittura.
I trigger si ricreano a ogni avvio, cosi' seguono le colonne aggiunte dalle migrazioni.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

# tabella -> (nome leggibile, colonne che descrivono la riga)
TABELLE = {
    "commesse": ("Commessa", ["numero", "cliente"]),
    "preventivi": ("Preventivo", ["numero", "cliente"]),
    "righe_preventivo": ("Riga di preventivo", ["descrizione"]),
    "fatture": ("Fattura", ["numero", "controparte"]),
    "scadenze_fattura": ("Scadenza di fattura", ["data", "importo"]),
    "movimenti_bilancio": ("Voce del Bilancio", ["descrizione", "importo"]),
    "voci_ricorrenti": ("Spesa ricorrente", ["descrizione"]),
    "categorie_bilancio": ("Categoria", ["nome"]),
    "gruppi_lavoro": ("Gruppo di lavoro", ["nome"]),
    "movimenti": ("Movimento di magazzino", ["note", "quantita"]),
    "articoli": ("Articolo", ["codice", "descrizione"]),
    "fornitori": ("Fornitore", ["nome"]),
    "clienti": ("Cliente", ["nome"]),
    "magazzini": ("Magazzino", ["codice"]),
    "dipendenti": ("Dipendente", ["nome"]),
    "buste_paga": ("Busta paga", ["mese", "netto"]),
    "ore_commesse": ("Ore su commessa", ["data", "ore"]),
    "impostazioni": ("Impostazione", ["chiave"]),
    "aliquote_iva": ("Aliquota IVA", ["pct", "descrizione"]),
    "posizioni": ("Serramento del preventivo", ["nome", "larghezza_mm", "altezza_mm"]),
    "cataloghi": ("Catalogo", ["nome", "versione"]),
    "cataloghi_fornitori": ("Fornitore del catalogo", ["catalogo_id", "fornitore_id"]),
    "serie": ("Serie del catalogo", ["nome"]),
    "schemi": ("Tipologia del catalogo", ["nome"]),
    "righe_schema": ("Riga di distinta del catalogo", ["descrizione", "misura"]),
    "serie_varianti": ("Variante della serie", ["tipo", "articolo_id"]),
    "vetri": ("Vetro", ["composizione"]),
    "kit": ("Kit di ferramenta", ["nome"]),
    "righe_kit": ("Riga di kit", ["descrizione", "quantita"]),
    "colori": ("Colore", ["nome"]),
    "tipologie": ("Tipologia salvata", ["nome"]),
    "documenti_catalogo": ("PDF del catalogo", ["nome_file", "pagine"]),
    "immagini_catalogo": ("Immagine dal PDF del catalogo", ["pagina", "descrizione"]),
    "spezzoni": ("Spezzone di profilo", ["articolo_id", "lunghezza_mm"]),
}
# colonne calcolate che non si tengono nello storico (grandi e ricavabili)
IGNORA_TABELLA = {"posizioni": {"calcolo", "calcolato_il"}}
AZIONI = {"I": "Inserito", "U": "Modificato", "D": "Eliminato"}
IGNORA = {"uid", "modificato_il"}           # cambiano da sole: non sono modifiche dell'utente
# pagina del gestionale per aprire la riga (se esiste)
LINK = {"commesse": ("commessa", "cid"), "preventivi": ("preventivo", "pid"), "fatture": ("fattura", "fid"),
        "articoli": ("articolo", "aid"), "fornitori": ("fornitore", "fid"), "dipendenti": ("dipendente", "did")}


def migra(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS storico (
        id       INTEGER PRIMARY KEY,
        il       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
        tabella  TEXT NOT NULL,
        riga_id  INTEGER NOT NULL,
        azione   TEXT NOT NULL CHECK (azione IN ('I','U','D')),
        prima    TEXT,
        dopo     TEXT,
        utente   TEXT,
        dispositivo TEXT)""")
    if "dispositivo" not in {r[1] for r in conn.execute("PRAGMA table_info(storico)")}:
        conn.execute("ALTER TABLE storico ADD COLUMN dispositivo TEXT")
    conn.execute("CREATE TABLE IF NOT EXISTS chi_scrive (id INTEGER PRIMARY KEY CHECK (id = 1), utente TEXT, "
                 "dispositivo TEXT)")
    conn.execute("INSERT OR IGNORE INTO chi_scrive (id) VALUES (1)")
    conn.execute("""CREATE TABLE IF NOT EXISTS annullabili (
        id            INTEGER PRIMARY KEY,
        il            TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
        aggiornata    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','localtime')),
        preventivo_id INTEGER NOT NULL REFERENCES preventivi(id) ON DELETE CASCADE,
        chiave        TEXT,
        descrizione   TEXT NOT NULL,
        storico_da    INTEGER NOT NULL,     -- eventi dello storico con id > storico_da ...
        storico_a     INTEGER NOT NULL,     -- ... e <= storico_a
        annullata     INTEGER NOT NULL DEFAULT 0)""")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_annullabili_pv ON annullabili(preventivo_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_storico_riga ON storico(tabella, riga_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_storico_il ON storico(il)")
    esistenti = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    attuali = {r[0]: r[1] for r in conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                                                "AND name LIKE 'storico_%'")}
    for t in TABELLE:
        if t not in esistenti:
            continue
        col = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')
               if r[1] not in IGNORA and r[1] not in IGNORA_TABELLA.get(t, ())]
        nuovo = "json_object(" + ", ".join(f"'{c}', NEW.\"{c}\"" for c in col) + ")"
        vecchio = "json_object(" + ", ".join(f"'{c}', OLD.\"{c}\"" for c in col) + ")"
        voluti = {
            f"storico_{t}_ins": f'''CREATE TRIGGER "storico_{t}_ins" AFTER INSERT ON "{t}" BEGIN
            INSERT INTO storico (tabella, riga_id, azione, dopo, utente, dispositivo)
            VALUES ('{t}', NEW.rowid, 'I', {nuovo}, (SELECT utente FROM chi_scrive WHERE id = 1), (SELECT dispositivo FROM chi_scrive WHERE id = 1)); END''',
            f"storico_{t}_upd": f'''CREATE TRIGGER "storico_{t}_upd" AFTER UPDATE ON "{t}" WHEN {vecchio} IS NOT {nuovo} BEGIN
            INSERT INTO storico (tabella, riga_id, azione, prima, dopo, utente, dispositivo)
            VALUES ('{t}', NEW.rowid, 'U', {vecchio}, {nuovo}, (SELECT utente FROM chi_scrive WHERE id = 1), (SELECT dispositivo FROM chi_scrive WHERE id = 1)); END''',
            f"storico_{t}_del": f'''CREATE TRIGGER "storico_{t}_del" AFTER DELETE ON "{t}" BEGIN
            INSERT INTO storico (tabella, riga_id, azione, prima, utente, dispositivo)
            VALUES ('{t}', OLD.rowid, 'D', {vecchio}, (SELECT utente FROM chi_scrive WHERE id = 1), (SELECT dispositivo FROM chi_scrive WHERE id = 1)); END'''}
        for nome, sql in voluti.items():      # si ricrea solo se le colonne della tabella sono cambiate
            if attuali.get(nome) != sql:
                conn.execute(f'DROP TRIGGER IF EXISTS "{nome}"')
                conn.execute(sql)
    conn.commit()


def _campo(nome: str) -> str:
    return nome.replace("_", " ").capitalize()


def _valore(v) -> str:
    if v is None or v == "":
        return "–"
    if isinstance(v, str) and len(v) == 10 and v[4] == "-" and v[7] == "-" and v[:4].isdigit():
        return f"{v[8:10]}/{v[5:7]}/{v[:4]}"
    if isinstance(v, float):
        testo = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        return testo[:-3] if testo.endswith(",00") else testo
    return str(v)


def descrivi(r: sqlite3.Row) -> dict:
    """Evento leggibile: cosa, quale riga, e le differenze campo per campo."""
    nome, chiavi = TABELLE.get(r["tabella"], (r["tabella"], []))
    prima = json.loads(r["prima"]) if r["prima"] else {}
    dopo = json.loads(r["dopo"]) if r["dopo"] else {}
    rif = dopo or prima
    etichetta = " · ".join(_valore(rif.get(k)) for k in chiavi if rif.get(k) not in (None, ""))
    mostra = lambda k: k != "id" and not k.endswith("_id")     # i collegamenti interni non dicono nulla
    if r["azione"] == "U":
        diff = [(_campo(k), _valore(prima.get(k)), _valore(v)) for k, v in dopo.items()
                if prima.get(k) != v and mostra(k)]
        if not diff:
            diff = [("Collegamenti", "", "modificati (gruppo, cliente, commessa...)")]
    elif r["azione"] == "I":
        diff = [(_campo(k), "", _valore(v)) for k, v in dopo.items() if v not in (None, "") and mostra(k)]
    else:
        diff = [(_campo(k), _valore(v), "") for k, v in prima.items() if v not in (None, "") and mostra(k)]
    link = LINK.get(r["tabella"]) if r["azione"] != "D" else None
    return {"id": r["id"], "il": r["il"], "tabella": r["tabella"], "cosa": nome, "riga_id": r["riga_id"],
            "azione": AZIONI[r["azione"]], "codice_azione": r["azione"], "etichetta": etichetta or f"n. {r['riga_id']}",
            "diff": diff, "link": link, "utente": r["utente"],
            "dispositivo": r["dispositivo"] if "dispositivo" in r.keys() else None}


def elenco(conn, *, tabella: str = "", riga_id: int | None = None, azione: str = "", q: str = "",
           dal: str = "", al: str = "", chi: str = "", limite: int = 200) -> list[dict]:
    sql, par = "SELECT * FROM storico WHERE 1=1", []
    if chi:
        sql += " AND (COALESCE(utente, '') || ' ' || COALESCE(dispositivo, '')) LIKE ?"
        par.append(f"%{chi}%")
    if tabella:
        sql += " AND tabella = ?"
        par.append(tabella)
    if riga_id is not None:
        sql += " AND riga_id = ?"
        par.append(riga_id)
    if azione in AZIONI:
        sql += " AND azione = ?"
        par.append(azione)
    if q:
        sql += " AND (COALESCE(prima,'') || COALESCE(dopo,'')) LIKE ?"
        par.append(f"%{q}%")
    if dal:
        sql += " AND il >= ?"
        par.append(dal)
    if al:
        sql += " AND il < date(?, '+1 day')"
        par.append(al)
    return [descrivi(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT ?", par + [limite])]


def conteggio(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM storico").fetchone()[0]


def dispositivi(conn) -> list[str]:
    """Chi ha fatto modifiche, per il filtro."""
    return [r[0] for r in conn.execute("SELECT DISTINCT dispositivo FROM storico WHERE dispositivo IS NOT NULL "
                                       "ORDER BY 1")]


# ------------------------------------------------------------------ annulla (preventivi)
# Ogni operazione su un preventivo (salvare o togliere un serramento, modificarne tanti insieme, il
# salvataggio automatico...) segna quali eventi dello storico ha prodotto. "Annulla" rimette quelle righe
# com'erano, dall'evento piu' recente al piu' vecchio. Si annulla sempre l'ultima operazione ancora valida,
# come Ctrl+Z; se nel frattempo quelle righe sono cambiate per altre vie non si tocca niente.
TABELLE_ANNULLA = ("preventivi", "righe_preventivo", "posizioni")
# colonne che si rifanno ricalcolando: non contano per capire se una riga e' cambiata dopo
CALCOLATE = {"posizioni": {"costo_materiali", "costo_lavorazione", "costo_posa", "spese_generali",
                           "prezzo_unitario", "prezzo_posa", "avvisi"}}
UNISCI_SECONDI = 90         # i salvataggi automatici della stessa cosa entro 90 s sono un solo passo
TIENI_PASSI = 30            # passi di annulla tenuti per preventivo
_DEL_PREVENTIVO = ("((tabella = 'preventivi' AND riga_id = :pid) OR (tabella IN ('righe_preventivo', 'posizioni') "
                   "AND json_extract(COALESCE(dopo, prima), '$.preventivo_id') = :pid))")


def ultimo_evento(conn) -> int:
    return conn.execute("SELECT COALESCE(MAX(id), 0) FROM storico").fetchone()[0]


def registra_operazione(conn, preventivo_id: int, descrizione: str, da: int, chiave: str | None = None) -> int | None:
    """Segna come un passo di annulla gli eventi del preventivo dopo `da`. None se non e' cambiato niente."""
    a = ultimo_evento(conn)
    if not conn.execute(f"SELECT 1 FROM storico WHERE id > :da AND id <= :a AND {_DEL_PREVENTIVO} LIMIT 1",
                        {"da": da, "a": a, "pid": preventivo_id}).fetchone():
        return None
    adesso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with conn:
        ultima = conn.execute("SELECT * FROM annullabili WHERE preventivo_id = ? ORDER BY id DESC LIMIT 1",
                              (preventivo_id,)).fetchone()
        if (chiave and ultima is not None and not ultima["annullata"] and ultima["chiave"] == chiave
                and (datetime.now() - datetime.fromisoformat(ultima["aggiornata"])).total_seconds() < UNISCI_SECONDI):
            conn.execute("UPDATE annullabili SET storico_a = ?, aggiornata = ? WHERE id = ?", (a, adesso, ultima["id"]))
            return ultima["id"]
        oid = conn.execute("INSERT INTO annullabili (preventivo_id, chiave, descrizione, storico_da, storico_a, il, "
                           "aggiornata) VALUES (?,?,?,?,?,?,?)",
                           (preventivo_id, chiave, descrizione, da, a, adesso, adesso)).lastrowid
        conn.execute("DELETE FROM annullabili WHERE preventivo_id = ? AND id NOT IN (SELECT id FROM annullabili "
                     "WHERE preventivo_id = ? ORDER BY id DESC LIMIT ?)", (preventivo_id, preventivo_id, TIENI_PASSI))
    return oid


@contextmanager
def operazione(conn, preventivo_id: int, descrizione: str, chiave: str | None = None):
    """with operazione(conn, pid, "Salvato Pos. 3"): ...  -> diventa un passo di annulla (se va a buon fine)."""
    da = ultimo_evento(conn)
    yield
    registra_operazione(conn, preventivo_id, descrizione, da, chiave)


def da_annullare(conn, preventivo_id: int) -> sqlite3.Row | None:
    """L'ultima operazione che si puo' annullare."""
    return conn.execute("SELECT * FROM annullabili WHERE preventivo_id = ? AND annullata = 0 ORDER BY id DESC "
                        "LIMIT 1", (preventivo_id,)).fetchone()


def annulla(conn, preventivo_id: int) -> dict:
    """Annulla l'ultima operazione del preventivo. Restituisce descrizione e serramenti da ricalcolare."""
    op = da_annullare(conn, preventivo_id)
    if op is None:
        raise ValueError("Non c'è niente da annullare.")
    toccate: set[int] = set()
    with conn:
        conn.execute("UPDATE annullabili SET annullata = 1 WHERE id = ?", (op["id"],))
        eventi = conn.execute(f"SELECT * FROM storico WHERE id > :da AND id <= :a AND {_DEL_PREVENTIVO} "
                              "ORDER BY id DESC", {"da": op["storico_da"], "a": op["storico_a"],
                                                   "pid": preventivo_id}).fetchall()
        ultimo: dict = {}
        for e in eventi:
            ultimo.setdefault((e["tabella"], e["riga_id"]), e)
        for (t, rid), e in ultimo.items():          # le righe devono essere ancora come le ha lasciate
            ora = conn.execute(f'SELECT * FROM "{t}" WHERE rowid = ?', (rid,)).fetchone()
            dopo = json.loads(e["dopo"]) if e["dopo"] else None
            if dopo is None:
                cambiata = ora is not None
            else:
                salta = IGNORA | CALCOLATE.get(t, set())
                cambiata = ora is None or any(ora[k] != v for k, v in dopo.items() if k not in salta and k in ora.keys())
            if cambiata:
                nome = TABELLE.get(t, (t,))[0].lower()
                raise ValueError(f"Non si può annullare \"{op['descrizione']}\": un {nome} è stato cambiato "
                                 "dopo, da un'altra pagina o da un altro dispositivo.")
        for e in eventi:
            t, rid = e["tabella"], e["riga_id"]
            colonne = {r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')}
            if e["azione"] == "I":
                conn.execute(f'DELETE FROM "{t}" WHERE rowid = ?', (rid,))
            else:
                prima = {k: v for k, v in json.loads(e["prima"]).items() if k in colonne}
                if e["azione"] == "U":
                    conn.execute(f'UPDATE "{t}" SET {", ".join(f"{chr(34)}{k}{chr(34)} = ?" for k in prima)} '
                                 "WHERE rowid = ?", list(prima.values()) + [rid])
                else:
                    conn.execute(f'INSERT INTO "{t}" ({", ".join(f"{chr(34)}{k}{chr(34)}" for k in prima)}) '
                                 f'VALUES ({", ".join("?" * len(prima))})', list(prima.values()))
            if t == "posizioni":
                toccate.add(rid)
    esistono = [r[0] for r in conn.execute(
        f"SELECT id FROM posizioni WHERE id IN ({', '.join('?' * len(toccate))})", list(toccate))] if toccate else []
    return {"descrizione": op["descrizione"], "posizioni": esistono}
