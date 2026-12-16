"""Commesse: avanzamento per stati (dalla richiesta alla chiusura) e conto economico.

Il conto economico non ha tabelle sue: legge le voci del Bilancio collegate alla commessa
(direttamente o tramite la fattura), la distinta valorizzata e le ore dei dipendenti.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import dipendenti as dp
from . import gestione as ge
from . import servizi as s

STATI = [
    ("richiesta", "Richiesta"),
    ("sopralluogo", "Sopralluogo"),
    ("preventivo", "Preventivo inviato"),
    ("accettata", "Accettata"),
    ("produzione", "In produzione"),
    ("posa", "In posa"),
    ("completata", "Lavori finiti"),
    ("fatturata", "Fatturata"),
    ("chiusa", "Chiusa e incassata"),
]
ANNULLATA = ("annullata", "Annullata")
NOMI_STATI = dict(STATI + [ANNULLATA])
APERTI = [k for k, _ in STATI if k not in ("chiusa",)]


def migra(conn: sqlite3.Connection) -> None:
    col = {r[1] for r in conn.execute("PRAGMA table_info(commesse)")}
    for nome, tipo in [("stato", "TEXT NOT NULL DEFAULT 'richiesta'"), ("descrizione", "TEXT"),
                       ("cliente_id", "INTEGER REFERENCES clienti(id)"), ("indirizzo", "TEXT"),
                       ("data_apertura", "TEXT"), ("consegna_prevista", "TEXT"),
                       ("valore_previsto", "REAL"), ("costo_previsto", "REAL")]:
        if nome not in col:
            conn.execute(f"ALTER TABLE commesse ADD COLUMN {nome} {tipo}")
    conn.execute("""CREATE TABLE IF NOT EXISTS commesse_stati (
        id          INTEGER PRIMARY KEY,
        commessa_id INTEGER NOT NULL REFERENCES commesse(id) ON DELETE CASCADE,
        stato       TEXT NOT NULL,
        data        TEXT NOT NULL,
        nota        TEXT,
        inserito_il TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    # le commesse nate prima degli stati: se hanno gia' una fattura di vendita sono fatturate
    if "stato" not in col:
        conn.execute("UPDATE commesse SET stato = 'fatturata' WHERE id IN "
                     "(SELECT commessa_id FROM fatture WHERE tipo = 'vendita' AND commessa_id IS NOT NULL)")
    conn.commit()


# ------------------------------------------------------------------ anagrafica

def prossimo_numero(conn, anno: int | None = None) -> str:
    anno = anno or date.today().year
    n = 0
    for (num,) in conn.execute("SELECT numero FROM commesse WHERE numero LIKE ?", (f"%/{anno}",)):
        testa = num.split("/")[0]
        if testa.isdigit():
            n = max(n, int(testa))
    return f"{n + 1}/{anno}"


def crea(conn, numero: str, *, cliente: str | None = None, descrizione: str | None = None,
         gruppo_lavoro_id: int | None = None, valore_previsto: float | None = None,
         stato: str = "richiesta", data: str | None = None, **altri) -> int:
    numero = numero.strip()
    if not numero:
        raise ValueError("Scrivi il numero della commessa.")
    if conn.execute("SELECT 1 FROM commesse WHERE numero = ?", (numero,)).fetchone():
        raise ValueError(f"La commessa {numero} esiste già.")
    data = data or date.today().isoformat()
    cid = conn.execute(
        "INSERT INTO commesse (numero, cliente, descrizione, gruppo_lavoro_id, valore_previsto, stato, "
        "data_apertura, cliente_id, indirizzo, consegna_prevista) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (numero, cliente, descrizione, gruppo_lavoro_id, valore_previsto, stato, data,
         _cliente_id(conn, cliente), altri.get("indirizzo"), altri.get("consegna_prevista"))).lastrowid
    conn.execute("INSERT INTO commesse_stati (commessa_id, stato, data, nota) VALUES (?,?,?,?)",
                 (cid, stato, data, "Commessa aperta"))
    conn.commit()
    return cid


def _cliente_id(conn, nome: str | None) -> int | None:
    if not nome:
        return None
    r = conn.execute("SELECT id FROM clienti WHERE LOWER(TRIM(nome)) = LOWER(TRIM(?))", (nome,)).fetchone()
    return r["id"] if r else None


def aggiorna(conn, cid: int, dati: dict) -> None:
    conn.execute(
        "UPDATE commesse SET cliente = ?, cliente_id = ?, descrizione = ?, indirizzo = ?, note = ?, "
        "gruppo_lavoro_id = ?, valore_previsto = ?, costo_previsto = ?, consegna_prevista = ? WHERE id = ?",
        (dati.get("cliente"), _cliente_id(conn, dati.get("cliente")), dati.get("descrizione"),
         dati.get("indirizzo"), dati.get("note"), dati.get("gruppo_lavoro_id"), dati.get("valore_previsto"),
         dati.get("costo_previsto"), dati.get("consegna_prevista"), cid))
    conn.commit()


def cambia_stato(conn, cid: int, stato: str, data: str | None = None, nota: str | None = None) -> None:
    if stato not in NOMI_STATI:
        raise ValueError("Stato sconosciuto.")
    conn.execute("UPDATE commesse SET stato = ? WHERE id = ?", (stato, cid))
    conn.execute("INSERT INTO commesse_stati (commessa_id, stato, data, nota) VALUES (?,?,?,?)",
                 (cid, stato, data or date.today().isoformat(), nota or None))
    conn.commit()


def storico_stati(conn, cid: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM commesse_stati WHERE commessa_id = ? ORDER BY data DESC, id DESC",
                        (cid,)).fetchall()


# ------------------------------------------------------------ conto economico

def voci(conn, cid: int) -> list[sqlite3.Row]:
    """Voci del Bilancio della commessa (anche quelle arrivate con una sua fattura)."""
    return conn.execute(ge.SELECT_MOVIMENTI + " WHERE COALESCE(m.commessa_id, fa.commessa_id) = ? "
                        "ORDER BY m.data, m.id", (cid,)).fetchall()


def _netto(r) -> float:
    return r["imponibile"] if r["imponibile"] is not None else r["importo"]


def conto_economico(conn, cid: int, data_prezzi: str | None = None) -> dict:
    """Previsto e consuntivo, importi senza IVA.
    - ricavi: fatture di vendita e incassi collegati (consuntivo) / valore previsto;
    - materiali e acquisti: costi collegati (consuntivo) / distinta valorizzata o costo previsto;
    - manodopera: ore registrate per il costo orario di ogni dipendente (entra in entrambi)."""
    co = conn.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
    righe = voci(conn, cid)
    ricavi = sum(_netto(r) for r in righe if r["tipo"] == "entrata")
    incassato = sum(r["importo"] for r in righe if r["tipo"] == "entrata" and r["pagato"])
    da_incassare = sum(r["importo"] for r in righe if r["tipo"] == "entrata" and not r["pagato"])
    acquisti: dict[str, float] = {}
    for r in righe:
        if r["tipo"] == "uscita" and r["natura"] != "escluso":
            acquisti[r["categoria"]] = acquisti.get(r["categoria"], 0.0) + _netto(r)
    costi_acquisti = sum(acquisti.values())
    distinta = s.distinta_valorizzata(conn, co["numero"], data_prezzi or date.today().isoformat()) \
        if conn.execute("SELECT 1 FROM distinte WHERE commessa_id = ?", (cid,)).fetchone() else []
    costo_distinta = sum(r["valore"] or 0 for r in distinta)
    manodopera = dp.manodopera_commessa(conn, cid)
    costo_mano = sum(m["costo"] for m in manodopera)

    prev_ricavi = co["valore_previsto"]
    prev_materiali = co["costo_previsto"] if co["costo_previsto"] is not None else (costo_distinta or None)
    prev_mano = co["manodopera_prevista"] if "manodopera_prevista" in co.keys() \
        and co["manodopera_prevista"] is not None else costo_mano
    prev_costi = (prev_materiali or 0) + prev_mano
    cons_costi = costi_acquisti + costo_mano

    def margine(ric, cos):
        if not ric:
            return None, None
        return ric - cos, (ric - cos) / ric * 100

    pm, pp = margine(prev_ricavi, prev_costi)
    cm, cp = margine(ricavi, cons_costi)
    return {
        "voci": righe, "acquisti": sorted(acquisti.items(), key=lambda x: -x[1]),
        "previsto": {"ricavi": prev_ricavi, "materiali": prev_materiali, "manodopera": prev_mano,
                     "costi": prev_costi, "margine": pm, "margine_pct": pp,
                     "manodopera_da": "preventivo" if prev_mano is not costo_mano else "ore registrate",
                     "materiali_da": "costo previsto" if co["costo_previsto"] is not None else
                     ("distinta" if costo_distinta else None)},
        "consuntivo": {"ricavi": ricavi, "materiali": costi_acquisti, "manodopera": costo_mano,
                       "costi": cons_costi, "margine": cm, "margine_pct": cp},
        "incassato": incassato, "da_incassare": da_incassare,
        "da_fatturare": (prev_ricavi - ricavi) if prev_ricavi and prev_ricavi > ricavi else 0.0,
        "manodopera": manodopera, "distinta": distinta, "costo_distinta": costo_distinta,
        "senza_prezzo": sum(1 for r in distinta if r["valore"] is None),
    }


def elenco(conn, stato: str | None = None, q: str | None = None) -> list[dict]:
    sql = ("SELECT c.*, g.nome AS gruppo_lavoro, (SELECT MAX(data) FROM commesse_stati st "
           "WHERE st.commessa_id = c.id) AS data_stato FROM commesse c "
           "LEFT JOIN gruppi_lavoro g ON g.id = c.gruppo_lavoro_id WHERE 1=1 ")
    par: list = []
    if stato == "aperte":
        sql += f"AND c.stato IN ({','.join('?' * len(APERTI))}) "
        par += APERTI
    elif stato:
        sql += "AND c.stato = ? "
        par.append(stato)
    if q:
        sql += "AND (c.numero LIKE ? OR c.cliente LIKE ? OR c.descrizione LIKE ?) "
        par += [f"%{q}%"] * 3
    out = []
    for r in conn.execute(sql + "ORDER BY c.id DESC", par).fetchall():
        d = dict(r)
        ce = _riassunto(conn, r["id"])
        d.update(ce)
        out.append(d)
    return out


def _riassunto(conn, cid: int) -> dict:
    """Numeri veloci per l'elenco: ricavi e costi a consuntivo (senza la distinta)."""
    ricavi = costi = 0.0
    for r in voci(conn, cid):
        if r["natura"] == "escluso":
            continue
        if r["tipo"] == "entrata":
            ricavi += _netto(r)
        else:
            costi += _netto(r)
    costi += sum(m["costo"] for m in dp.manodopera_commessa(conn, cid))
    return {"ricavi": ricavi, "costi": costi, "margine": ricavi - costi if ricavi else None}


def conteggio_stati(conn) -> dict[str, int]:
    return {r[0]: r[1] for r in conn.execute("SELECT stato, COUNT(*) FROM commesse GROUP BY stato")}
