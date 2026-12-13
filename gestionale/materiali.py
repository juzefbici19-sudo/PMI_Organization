"""Materiali: gruppi, fornitore preferito, confronto prezzi tra fornitori,
ricarichi di vendita, aumenti di listino e caricamento inventario da Excel."""
from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from . import servizi as s

ESEMPIO = "[ESEMPIO]"
TIPI_RICARICO = {
    "pct": "Ricarico %",
    "euro": "Aumento in €",
    "netto": "Prezzo finale netto",
    "lordo": "Prezzo finale lordo (IVA inclusa)",
}


def _aggiungi_colonna(conn, tabella, colonna, definizione):
    if colonna not in {r[1] for r in conn.execute(f"PRAGMA table_info({tabella})")}:
        conn.execute(f"ALTER TABLE {tabella} ADD COLUMN {colonna} {definizione}")


def migra(conn: sqlite3.Connection) -> None:
    _aggiungi_colonna(conn, "articoli", "gruppo", "TEXT")
    _aggiungi_colonna(conn, "articoli", "fornitore_id", "INTEGER REFERENCES fornitori(id)")
    _aggiungi_colonna(conn, "articoli", "ricarico_tipo", "TEXT")
    _aggiungi_colonna(conn, "articoli", "ricarico_valore", "REAL")
    _aggiungi_colonna(conn, "articoli", "iva_pct", "REAL NOT NULL DEFAULT 22")
    conn.commit()


# ------------------------------------------------------------------ prezzi

def prezzi_per_fornitore(conn, articolo_id: int, alla_data=None) -> list[sqlite3.Row]:
    """Ultimo prezzo valido di ogni fornitore, dal piu' conveniente."""
    return conn.execute(
        "SELECT p.*, f.nome AS fornitore FROM prezzi p LEFT JOIN fornitori f ON f.id = p.fornitore_id "
        "WHERE p.id IN (SELECT (SELECT p2.id FROM prezzi p2 WHERE p2.articolo_id = p1.articolo_id "
        "  AND COALESCE(p2.fornitore_id, 0) = COALESCE(p1.fornitore_id, 0) AND p2.valido_dal <= ? "
        "  ORDER BY p2.valido_dal DESC, p2.id DESC LIMIT 1) FROM prezzi p1 WHERE p1.articolo_id = ? "
        "  GROUP BY COALESCE(p1.fornitore_id, 0)) ORDER BY p.prezzo",
        (s._d(alla_data), articolo_id)).fetchall()


def prezzo_vendita(art, costo: float | None) -> tuple[float | None, float | None]:
    """(netto, lordo) di vendita per unita' di prezzo, secondo il ricarico dell'articolo."""
    iva = (art["iva_pct"] if art["iva_pct"] is not None else 22) / 100
    tipo, val = art["ricarico_tipo"], art["ricarico_valore"]
    if not tipo or val is None:
        return None, None
    if tipo == "netto":
        netto = val
    elif tipo == "lordo":
        netto = val / (1 + iva)
    elif costo is None:
        return None, None
    elif tipo == "pct":
        netto = costo * (1 + val / 100)
    else:  # euro
        netto = costo + val
    return round(netto, 4), round(netto * (1 + iva), 4)


def imposta_ricarico(conn, articolo_ids: list[int], tipo: str | None, valore: float | None,
                     iva_pct: float | None = None) -> int:
    if tipo and tipo not in TIPI_RICARICO:
        raise ValueError("Tipo di ricarico non valido")
    for aid in articolo_ids:
        conn.execute("UPDATE articoli SET ricarico_tipo = ?, ricarico_valore = ?, "
                     "iva_pct = COALESCE(?, iva_pct) WHERE id = ?", (tipo or None, valore, iva_pct, aid))
    conn.commit()
    return len(articolo_ids)


def aumenta_listino(conn, articolo_ids: list[int], *, pct: float | None = None,
                    euro: float | None = None, valido_dal: str, fornitore_id: int | None = None) -> int:
    """Nuovo prezzo d'acquisto (+% o +€) dal giorno indicato. Il vecchio resta nello storico."""
    car = s.registra_caricamento(conn, "listino", valido_dal,
                                 note=f"Aumento {'%s%%' % pct if pct else '%s €' % euro}")
    n = 0
    for aid in articolo_ids:
        p = s.prezzo_valido(conn, aid, valido_dal, fornitore_id)
        if p is None:
            continue
        nuovo = p["prezzo"] * (1 + pct / 100) if pct else p["prezzo"] + (euro or 0)
        conn.execute("INSERT INTO prezzi (articolo_id, fornitore_id, finitura, prezzo, um_prezzo, "
                     "valido_dal, caricamento_id) VALUES (?,?,?,?,?,?,?)",
                     (aid, p["fornitore_id"], p["finitura"], round(nuovo, 4), p["um_prezzo"],
                      valido_dal, car))
        n += 1
    conn.commit()
    return n


# ------------------------------------------------------------------ elenco

def elenco(conn, *, q: str = "", famiglia: str = "", gruppo: str = "", fornitore_id: int | None = None,
           alla_data=None) -> list[dict]:
    sql = ("SELECT a.*, f.nome AS fornitore_pref, "
           "(SELECT SUM(quantita) FROM movimenti m WHERE m.articolo_id = a.id AND m.data <= ?) AS giacenza "
           "FROM articoli a LEFT JOIN fornitori f ON f.id = a.fornitore_id WHERE 1=1 ")
    par: list = [s._d(alla_data)]
    if q:
        sql += "AND (a.codice LIKE ? OR a.descrizione LIKE ?) "
        par += [f"%{q}%", f"%{q}%"]
    if famiglia:
        sql += "AND a.famiglia = ? "
        par.append(famiglia)
    if gruppo:
        sql += "AND a.gruppo = ? "
        par.append(gruppo)
    if fornitore_id:
        sql += ("AND (a.fornitore_id = ? OR EXISTS (SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id "
                "AND p.fornitore_id = ?)) ")
        par += [fornitore_id, fornitore_id]
    out = []
    for a in conn.execute(sql + "ORDER BY a.famiglia, a.gruppo, a.codice", par).fetchall():
        p = s.prezzo_valido(conn, a["id"], alla_data, fornitore_id)
        netto, lordo = prezzo_vendita(a, p["prezzo"] if p else None)
        out.append({"a": a, "prezzo": p, "vendita_netto": netto, "vendita_lordo": lordo})
    return out


def gruppi(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT gruppo FROM articoli WHERE gruppo IS NOT NULL AND gruppo != '' ORDER BY gruppo")]


def fornitori(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM fornitori ORDER BY nome").fetchall()


def salva_articolo(conn, aid: int, *, descrizione: str, famiglia: str, gruppo: str | None, um: str,
                   fornitore: str | None) -> None:
    conn.execute("UPDATE articoli SET descrizione = ?, famiglia = ?, gruppo = ?, um = ?, fornitore_id = ? "
                 "WHERE id = ?", (descrizione, famiglia, gruppo or None, um,
                                  s.assicura_fornitore(conn, fornitore), aid))
    conn.commit()


def nuovo_articolo(conn, *, codice: str, descrizione: str = "", famiglia: str = "altro", um: str = "pz",
                   gruppo: str | None = None, fornitore: str | None = None, prezzo: float | None = None,
                   valido_dal: str | None = None, ricarico_tipo: str | None = None,
                   ricarico_valore: float | None = None, iva_pct: float | None = None) -> int:
    codice = codice.strip()
    if conn.execute("SELECT 1 FROM articoli WHERE codice = ?", (codice,)).fetchone():
        raise ValueError(f"Esiste gia' un articolo con codice {codice}")
    aid = s.assicura_articolo(conn, codice, um=um, famiglia=famiglia, descrizione=descrizione)
    conn.execute("UPDATE articoli SET gruppo = ?, fornitore_id = ? WHERE id = ?",
                 (gruppo or None, s.assicura_fornitore(conn, fornitore), aid))
    if prezzo is not None:
        s.aggiungi_prezzo(conn, codice, prezzo, um, valido_dal or date.today().isoformat(),
                          fornitore=fornitore)
    if ricarico_tipo:
        imposta_ricarico(conn, [aid], ricarico_tipo, ricarico_valore, iva_pct)
    conn.commit()
    return aid


# --------------------------------------------------------------- inventario

def modello_inventario(conn, magazzino: str | None = None) -> list[dict]:
    """Righe per il foglio da compilare durante il conteggio."""
    giac = {(g["codice"], g["magazzino"]): g["giacenza"] for g in s.giacenze(conn, None, magazzino)}
    righe = []
    for a in conn.execute("SELECT * FROM articoli ORDER BY famiglia, gruppo, codice"):
        mags = [m for (c, m) in giac if c == a["codice"]] or [magazzino or ""]
        for m in mags:
            righe.append({"codice": a["codice"], "descrizione": a["descrizione"], "gruppo": a["gruppo"],
                          "um": a["um"], "magazzino": m, "giacenza_attuale": giac.get((a["codice"], m), 0),
                          "quantita": None})
    return righe


def importa_inventario(conn, percorso: str | Path, data: str, magazzino: str) -> dict:
    """Carica un conteggio da Excel/CSV (colonne: codice, quantita; facoltative: magazzino,
    descrizione, um, famiglia, gruppo). Righe con quantita' vuota vengono saltate.
    Gli articoli nuovi vengono creati. Ritorna un riepilogo."""
    percorso = Path(percorso)
    per_mag: dict[str, dict[str, float]] = {}
    creati = 0
    for r in s._leggi_tabella(percorso):
        codice = str(r.get("codice") or "").strip()
        qta = r.get("quantita", r.get("quantità"))
        if not codice or qta in (None, ""):
            continue
        if isinstance(qta, str):
            qta = float(qta.replace(".", "").replace(",", ".")) if "," in qta else float(qta)
        if not conn.execute("SELECT 1 FROM articoli WHERE codice = ?", (codice,)).fetchone():
            s.assicura_articolo(conn, codice, um=(r.get("um") or "pz"), famiglia=(r.get("famiglia") or "altro"),
                                descrizione=r.get("descrizione") or "")
            if r.get("gruppo"):
                conn.execute("UPDATE articoli SET gruppo = ? WHERE codice = ?", (r["gruppo"], codice))
            creati += 1
        mag = str(r.get("magazzino") or magazzino or "SEDE").strip().upper()
        per_mag.setdefault(mag, {})[codice] = float(qta)
    rettifiche = 0
    for mag, conteggi in per_mag.items():
        s.assicura_magazzino(conn, mag)
        rettifiche += s.registra_inventario_fisico(conn, mag, conteggi, data)
    conn.execute("UPDATE caricamenti SET file_nome = ? WHERE id = (SELECT MAX(id) FROM caricamenti "
                 "WHERE tipo = 'inventario')", (percorso.name,))
    conn.commit()
    return {"righe": sum(len(v) for v in per_mag.values()), "rettifiche": rettifiche, "creati": creati,
            "magazzini": sorted(per_mag)}


# ------------------------------------------------------------------- esempi

def carica_esempi(conn) -> int:
    elimina_esempi(conn)
    oggi = date.today()
    inizio = date(oggi.year, 1, 1).isoformat()
    fa, fb = f"{ESEMPIO} Fornitore Alluminio", f"{ESEMPIO} Ferramenta Rossi"
    articoli = [
        # codice, descrizione, famiglia, gruppo, um, fornitore, prezzo, prezzo altro fornitore, ricarico
        ("ES-PR01", "Telaio fisso 70 mm", "profilo", "Serie 70 taglio termico", "barre", fa, 9.60, None, ("pct", 35)),
        ("ES-PR02", "Anta mobile 70 mm", "profilo", "Serie 70 taglio termico", "barre", fa, 10.20, None, ("pct", 35)),
        ("ES-AC01", "Cerniera a scomparsa", "accessorio", "Ferramenta", "pz", fb, 14.50, 13.90, ("euro", 6)),
        ("ES-AC02", "Maniglia DK alluminio", "accessorio", "Ferramenta", "pz", fb, 8.20, 8.90, ("lordo", 19.90)),
        ("ES-GU01", "Guarnizione EPDM battuta", "guarnizione", "Guarnizioni", "m", fb, 0.85, None, ("pct", 50)),
        ("ES-VE01", "Vetrocamera 4/16/4 basso emissivo", "riempimento", "Vetri", "m2", fa, 38.00, None, ("netto", 62)),
        ("ES-CO01", "Silicone neutro trasparente", "altro", "Consumabili", "pz", fb, 4.10, 3.80, ("pct", 40)),
    ]
    for cod, descr, fam, gr, um, forn, prezzo, alt, (rt, rv) in articoli:
        aid = nuovo_articolo(conn, codice=cod, descrizione=f"{ESEMPIO} {descr}", famiglia=fam, um=um,
                             gruppo=gr, fornitore=forn, prezzo=prezzo, valido_dal=inizio,
                             ricarico_tipo=rt, ricarico_valore=rv)
        if fam == "profilo":
            conn.execute("UPDATE articoli SET lunghezza_barra_m = 6.5, peso_kg_m = 1.35, um = 'barre' "
                         "WHERE id = ?", (aid,))
            conn.execute("UPDATE prezzi SET um_prezzo = 'kg' WHERE articolo_id = ?", (aid,))
        if alt:
            altro = fa if forn == fb else fb
            s.aggiungi_prezzo(conn, cod, alt, um, inizio, fornitore=altro)
    # aumento di listino a luglio del fornitore alluminio
    ids = [r[0] for r in conn.execute("SELECT id FROM articoli WHERE codice LIKE 'ES-PR%'")]
    luglio = date(oggi.year, 7, 1).isoformat()
    if luglio <= oggi.isoformat():
        aumenta_listino(conn, ids, pct=4, valido_dal=luglio)
    # giacenze iniziali
    s.assicura_magazzino(conn, "SEDE")
    for cod, q in [("ES-PR01", 24), ("ES-PR02", 18), ("ES-AC01", 120), ("ES-AC02", 40),
                   ("ES-GU01", 300), ("ES-CO01", 60)]:
        s.carico(conn, cod, q, "SEDE", data=inizio, note=f"{ESEMPIO} giacenza iniziale")
    conn.commit()
    return len(articoli)


def elimina_esempi(conn) -> None:
    ids = [r[0] for r in conn.execute("SELECT id FROM articoli WHERE descrizione LIKE ?", (ESEMPIO + "%",))]
    for aid in ids:
        conn.execute("DELETE FROM movimenti WHERE articolo_id = ?", (aid,))
        conn.execute("DELETE FROM prezzi WHERE articolo_id = ?", (aid,))
        conn.execute("DELETE FROM righe_distinta WHERE articolo_id = ?", (aid,))
        conn.execute("DELETE FROM articoli WHERE id = ?", (aid,))
    conn.execute("UPDATE articoli SET fornitore_id = NULL WHERE fornitore_id IN "
                 "(SELECT id FROM fornitori WHERE nome LIKE ?)", (ESEMPIO + "%",))
    conn.execute("DELETE FROM prezzi WHERE fornitore_id IN (SELECT id FROM fornitori WHERE nome LIKE ?)",
                 (ESEMPIO + "%",))
    conn.execute("DELETE FROM fornitori WHERE nome LIKE ?", (ESEMPIO + "%",))
    conn.commit()
