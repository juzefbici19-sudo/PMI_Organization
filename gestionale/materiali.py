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
    for col in ("piva", "referente", "telefono", "email", "indirizzo", "note"):
        _aggiungi_colonna(conn, "fornitori", col, "TEXT")
    _aggiungi_colonna(conn, "fornitori", "attivo", "INTEGER NOT NULL DEFAULT 1")
    _aggiungi_colonna(conn, "articoli", "attivo", "INTEGER NOT NULL DEFAULT 1")
    conn.commit()


# ------------------------------------------------------------ elimina / disattiva

# dove puo' essere usato un articolo: (uno, tanti). L'elenco delle tabelle si legge dal database
# (db.riferimenti_a), qui solo i nomi da mostrare; i prezzi non contano: si eliminano con l'articolo.
USI_ARTICOLO = {
    "movimenti": ("movimento di magazzino", "movimenti di magazzino"),
    "righe_fattura": ("riga di fattura", "righe di fattura"),
    "righe_distinta": ("riga di distinta (commesse)", "righe di distinta (commesse)"),
    "righe_preventivo": ("voce di preventivo", "voci di preventivo"),
    "posizioni": ("serramento nei preventivi", "serramenti nei preventivi"),
    "spezzoni": ("spezzone in magazzino", "spezzoni in magazzino"),
    "righe_schema": ("riga di distinta dei cataloghi", "righe di distinta dei cataloghi"),
    "serie_varianti": ("fermavetro o guarnizione dei cataloghi", "fermavetri o guarnizioni dei cataloghi"),
    "righe_kit": ("riga di kit dei cataloghi", "righe di kit dei cataloghi"),
    "vetri": ("vetro dei cataloghi", "vetri dei cataloghi"),
    "immagini_catalogo": ("ritaglio del PDF di un catalogo", "ritagli dei PDF dei cataloghi"),
}
TABELLE_CATALOGO = ("righe_schema", "serie_varianti", "righe_kit", "vetri", "immagini_catalogo")


def dipendenze_articolo(conn, aid: int, *, anche_cataloghi: bool = True) -> list[dict]:
    """Dove e' usato l'articolo. Se c'e' qualcosa, non si elimina: si disattiva (resta nello storico)."""
    from .db import riferimenti_a
    ordine = list(USI_ARTICOLO)
    rif = sorted((x for x in riferimenti_a(conn, "articoli") if x[0] not in ("prezzi", "articoli")),
                 key=lambda x: ordine.index(x[0]) if x[0] in ordine else len(ordine))
    out = []
    for t, col in rif:
        if not anche_cataloghi and t in TABELLE_CATALOGO:
            continue
        n = conn.execute(f'SELECT COUNT(*) FROM "{t}" WHERE "{col}" = ?', (aid,)).fetchone()[0]
        if n:
            uno, tanti = USI_ARTICOLO.get(t, (f"riga di {t}", f"righe di {t}"))
            out.append({"cosa": uno if n == 1 else tanti, "n": n})
    return out


def cataloghi_articolo(conn, aid: int) -> list[str]:
    """I cataloghi che usano l'articolo (distinte, fermavetri, kit, vetri, ritagli del PDF)."""
    try:
        return [r[0] for r in conn.execute("""SELECT nome FROM cataloghi WHERE id IN (
            SELECT s.catalogo_id FROM righe_schema r JOIN schemi sc ON sc.id = r.schema_id
              JOIN serie s ON s.id = sc.serie_id WHERE r.articolo_id = :a
            UNION SELECT s.catalogo_id FROM serie_varianti v JOIN serie s ON s.id = v.serie_id WHERE v.articolo_id = :a
            UNION SELECT k.catalogo_id FROM righe_kit rk JOIN kit k ON k.id = rk.kit_id WHERE rk.articolo_id = :a
            UNION SELECT catalogo_id FROM vetri WHERE articolo_id = :a
            UNION SELECT d.catalogo_id FROM immagini_catalogo i JOIN documenti_catalogo d ON d.id = i.documento_id
              WHERE i.articolo_id = :a) ORDER BY nome""", {"a": aid})]
    except sqlite3.OperationalError:          # database senza cataloghi
        return []


def elimina_articolo(conn, aid: int) -> None:
    """Elimina l'articolo e i suoi prezzi, solo se non e' usato altrove."""
    if dipendenze_articolo(conn, aid):
        raise ValueError("L'articolo è usato in movimenti, fatture, distinte o preventivi: si può solo disattivare.")
    with conn:
        conn.execute("DELETE FROM prezzi WHERE articolo_id = ?", (aid,))
        conn.execute("DELETE FROM articoli WHERE id = ?", (aid,))


def imposta_articolo_attivo(conn, aid: int, attivo: bool) -> None:
    conn.execute("UPDATE articoli SET attivo = ? WHERE id = ?", (1 if attivo else 0, aid))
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


def prezzi_attuali_tutti(conn, alla_data=None) -> dict[int, list[sqlite3.Row]]:
    """Come prezzi_per_fornitore, ma per tutti gli articoli con una sola query (elenchi lunghi)."""
    out: dict[int, list] = {}
    for r in conn.execute(
            "SELECT p.*, f.nome AS fornitore FROM (SELECT p.*, ROW_NUMBER() OVER (PARTITION BY p.articolo_id, "
            "COALESCE(p.fornitore_id, 0) ORDER BY p.valido_dal DESC, p.id DESC) AS rn FROM prezzi p "
            "WHERE p.valido_dal <= ?) p LEFT JOIN fornitori f ON f.id = p.fornitore_id WHERE p.rn = 1 "
            "ORDER BY p.prezzo", (s._d(alla_data),)):
        out.setdefault(r["articolo_id"], []).append(r)
    return out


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


def _prezzo_fornitore(conn, aid: int, data: str, fornitore_id: int):
    """Ultimo prezzo di quel fornitore (senza ripiegare su altri)."""
    return conn.execute(
        "SELECT p.*, f.nome AS fornitore FROM prezzi p LEFT JOIN fornitori f ON f.id = p.fornitore_id "
        "WHERE p.articolo_id = ? AND p.fornitore_id = ? AND p.valido_dal <= ? "
        "ORDER BY p.valido_dal DESC, p.id DESC LIMIT 1", (aid, fornitore_id, data)).fetchone()


def _prezzi_attuali(conn, aid: int, fornitore_id: int | None):
    """Prezzo piu' recente di ogni fornitore dell'articolo (o solo di quello indicato):
    e' la base su cui si calcola l'aumento."""
    righe = prezzi_per_fornitore(conn, aid, "9999-12-31")
    if fornitore_id:
        righe = [r for r in righe if r["fornitore_id"] == fornitore_id]
    return righe


def anteprima_aumento(conn, articolo_ids: list[int], *, pct: float | None = None,
                      euro: float | None = None, valido_dal: str,
                      fornitore_id: int | None = None) -> list[dict]:
    """Cosa succederebbe con l'aumento, senza salvare nulla.
    La base e' il prezzo d'acquisto attuale (l'ultimo inserito) di ogni fornitore;
    il nuovo prezzo vale dal giorno indicato."""
    out = []
    for aid in dict.fromkeys(articolo_ids):
        a = conn.execute("SELECT codice, descrizione, gruppo FROM articoli WHERE id = ?", (aid,)).fetchone()
        for p in _prezzi_attuali(conn, aid, fornitore_id):
            nuovo = p["prezzo"] * (1 + pct / 100) if pct else p["prezzo"] + (euro or 0)
            out.append({"articolo_id": aid, "codice": a["codice"], "descrizione": a["descrizione"],
                        "gruppo": a["gruppo"], "fornitore": p["fornitore"], "fornitore_id": p["fornitore_id"],
                        "finitura": p["finitura"], "prezzo": p["prezzo"], "nuovo": round(nuovo, 4),
                        "um_prezzo": p["um_prezzo"], "dal_attuale": p["valido_dal"],
                        "superato": p["valido_dal"] > valido_dal})
    return out


def aumenta_listino(conn, articolo_ids: list[int], *, pct: float | None = None,
                    euro: float | None = None, valido_dal: str, fornitore_id: int | None = None) -> int:
    """Nuovo prezzo d'acquisto = prezzo attuale +% o +€, valido dal giorno indicato.
    Senza fornitore aumenta i prezzi di tutti i fornitori dell'articolo.
    I prezzi precedenti restano nello storico. Ritorna quanti prezzi ha creato."""
    nome = None
    if fornitore_id:
        r = conn.execute("SELECT nome FROM fornitori WHERE id = ?", (fornitore_id,)).fetchone()
        nome = r["nome"] if r else None
    righe = anteprima_aumento(conn, articolo_ids, pct=pct, euro=euro, valido_dal=valido_dal,
                              fornitore_id=fornitore_id)
    car = s.registra_caricamento(conn, "listino", valido_dal,
                                 note=f"Aumento {'%s%%' % pct if pct else '%s €' % euro}"
                                      + (f" listino {nome}" if nome else " tutti i fornitori"))
    for r in righe:
        conn.execute("INSERT INTO prezzi (articolo_id, fornitore_id, finitura, prezzo, um_prezzo, "
                     "valido_dal, caricamento_id) VALUES (?,?,?,?,?,?,?)",
                     (r["articolo_id"], r["fornitore_id"], r["finitura"], r["nuovo"], r["um_prezzo"],
                      max(valido_dal, r["dal_attuale"]), car))
    conn.commit()
    return len(righe)


# ------------------------------------------------------------------ elenco

def elenco(conn, *, q: str = "", famiglia: str = "", gruppo: str = "", fornitore_id: int | None = None,
           alla_data=None, disattivati: bool = False, senza_prezzo: bool = False,
           senza_ricarico: bool = False, prezzo_vecchio: bool = False) -> list[dict]:
    """Una riga per ogni coppia articolo-fornitore (con il prezzo di quel fornitore).
    Con un fornitore scelto, solo i suoi prezzi. Articoli senza prezzo: una riga sola."""
    sql = ("SELECT a.*, f.nome AS fornitore_pref, "
           "(SELECT SUM(quantita) FROM movimenti m WHERE m.articolo_id = a.id AND m.data <= ?) AS giacenza "
           "FROM articoli a LEFT JOIN fornitori f ON f.id = a.fornitore_id WHERE 1=1 ")
    par: list = [s._d(alla_data)]
    if not disattivati:
        sql += "AND a.attivo = 1 "
    if senza_prezzo:
        sql += "AND NOT EXISTS (SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id) "
    if senza_ricarico:
        sql += "AND a.ricarico_tipo IS NULL "
    if prezzo_vecchio:       # ha prezzi, ma nessuno dell'ultimo anno
        sql += ("AND EXISTS (SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id) AND NOT EXISTS (SELECT 1 FROM "
                "prezzi p WHERE p.articolo_id = a.id AND p.valido_dal >= date('now', '-1 year')) ")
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
    tutti = prezzi_attuali_tutti(conn, alla_data)
    for a in conn.execute(sql + "ORDER BY a.famiglia, a.gruppo, a.codice", par).fetchall():
        prezzi = tutti.get(a["id"], [])
        if fornitore_id:
            prezzi = [p for p in prezzi if p["fornitore_id"] == fornitore_id]
        if not prezzi:
            out.append({"a": a, "prezzo": None, "vendita_netto": None, "vendita_lordo": None,
                        "preferito": False, "primo": True, "n_fornitori": 0})
            continue
        prezzi = sorted(prezzi, key=lambda p: (p["fornitore_id"] != a["fornitore_id"], p["prezzo"]))
        for i, p in enumerate(prezzi):
            netto, lordo = prezzo_vendita(a, p["prezzo"])
            out.append({"a": a, "prezzo": p, "vendita_netto": netto, "vendita_lordo": lordo,
                        "preferito": a["fornitore_id"] is not None and p["fornitore_id"] == a["fornitore_id"],
                        "primo": i == 0, "n_fornitori": len(prezzi)})
    return out


def gruppi(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT gruppo FROM articoli WHERE gruppo IS NOT NULL AND gruppo != '' ORDER BY gruppo")]


def fornitori(conn, anche_disattivi: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM fornitori " + ("" if anche_disattivi else "WHERE attivo = 1 ")
    return conn.execute(sql + "ORDER BY attivo DESC, nome").fetchall()


def imposta_fornitore_attivo(conn, fid: int, attivo: bool) -> None:
    """Un fornitore disattivato non compare piu' nelle scelte; prezzi e storico restano."""
    conn.execute("UPDATE fornitori SET attivo = ? WHERE id = ?", (1 if attivo else 0, fid))
    conn.commit()


def articoli_fornitore(conn, fornitore_id: int, gruppo: str | None = None) -> list[dict]:
    """Prodotti che hanno un prezzo di questo fornitore, con il suo prezzo attuale."""
    sql = ("SELECT DISTINCT a.* FROM articoli a JOIN prezzi p ON p.articolo_id = a.id "
           "WHERE p.fornitore_id = ? ")
    par: list = [fornitore_id]
    if gruppo:
        sql += "AND a.gruppo = ? "
        par.append(gruppo)
    out = []
    oggi = date.today().isoformat()
    for a in conn.execute(sql + "ORDER BY a.gruppo, a.codice", par).fetchall():
        p = _prezzo_fornitore(conn, a["id"], "9999-12-31", fornitore_id)
        out.append({"a": a, "prezzo": p, "futuro": p is not None and p["valido_dal"] > oggi,
                    "attuale": _prezzo_fornitore(conn, a["id"], oggi, fornitore_id),
                    "preferito": a["fornitore_id"] == fornitore_id})
    return out


def fornitore_con_piva(conn, piva: str | None, escludi: int | None = None):
    """Il fornitore che ha gia' questa partita IVA (confronto senza spazi e prefisso IT)."""
    from .fatture import piva_pulita
    p = piva_pulita(piva)
    if not p:
        return None
    for r in conn.execute("SELECT id, nome, piva FROM fornitori WHERE piva IS NOT NULL AND id <> ?", (escludi or -1,)):
        if piva_pulita(r["piva"]) == p:
            return r
    return None


def fornitori_omonimi(conn, nome: str | None, escludi: int | None = None) -> list:
    """Altri fornitori con lo stesso nome (ammessi, ma meglio avvisare)."""
    return conn.execute("SELECT id, nome, piva FROM fornitori WHERE lower(trim(nome)) = lower(trim(?)) AND id <> ?",
                        (nome or "", escludi or -1)).fetchall()


def salva_fornitore(conn, dati: dict, fid: int | None = None) -> int:
    campi = ("nome", "piva", "referente", "telefono", "email", "indirizzo", "note")
    valori = [(dati.get(c) or None) for c in campi]
    if not valori[0]:
        raise ValueError("Il nome del fornitore e' obbligatorio")
    gia = fornitore_con_piva(conn, dati.get("piva"), escludi=fid)
    if gia is not None:      # la partita IVA identifica la ditta: niente doppioni
        raise ValueError(f"La partita IVA è già di {gia['nome']}.")
    if fid is None:
        fid = conn.execute(f"INSERT INTO fornitori ({', '.join(campi)}) VALUES ({', '.join('?' * len(campi))})",
                           valori).lastrowid
    else:
        conn.execute(f"UPDATE fornitori SET {', '.join(c + ' = ?' for c in campi)} WHERE id = ?",
                     [*valori, fid])
    conn.commit()
    return fid


def riepilogo_fornitori(conn) -> list[dict]:
    out = []
    for f in fornitori(conn, anche_disattivi=True):
        n = conn.execute("SELECT COUNT(DISTINCT articolo_id) FROM prezzi WHERE fornitore_id = ?",
                         (f["id"],)).fetchone()[0]
        ultimo = conn.execute("SELECT MAX(valido_dal) FROM prezzi WHERE fornitore_id = ?",
                              (f["id"],)).fetchone()[0]
        pref = conn.execute("SELECT COUNT(*) FROM articoli WHERE fornitore_id = ?", (f["id"],)).fetchone()[0]
        out.append({"f": f, "prodotti": n, "ultimo": ultimo, "preferito": pref})
    return out


def salva_articolo(conn, aid: int, *, descrizione: str, famiglia: str, gruppo: str | None, um: str,
                   fornitore: str | None) -> None:
    conn.execute("UPDATE articoli SET descrizione = ?, famiglia = ?, gruppo = ?, um = ?, fornitore_id = ? "
                 "WHERE id = ?", (descrizione, famiglia, gruppo or None, um,
                                  s.assicura_fornitore(conn, fornitore), aid))
    conn.commit()


FAMIGLIE = ["profilo", "accessorio", "guarnizione", "riempimento", "altro"]

# campi che si possono cambiare insieme su piu' articoli: nome da mostrare
CAMPI_GRUPPO = {"famiglia": "Famiglia", "gruppo": "Gruppo", "um": "Unità", "scorta_minima": "Scorta minima",
                "fornitore_id": "Fornitore preferito", "ricarico_tipo": "Tipo di ricarico",
                "ricarico_valore": "Valore del ricarico", "iva_pct": "IVA %", "attivo": "Attivo"}


def valori_comuni(conn, ids: list[int]) -> dict:
    """Per ogni campo modificabile in gruppo: il valore se e' uguale per tutti, altrimenti DIVERSI."""
    righe = conn.execute(f"SELECT * FROM articoli WHERE id IN ({','.join('?' * len(ids))})", ids).fetchall()
    out = {}
    for k in CAMPI_GRUPPO:
        vals = {r[k] for r in righe}
        out[k] = vals.pop() if len(vals) == 1 else DIVERSI
    return out


DIVERSI = object()


def modifica_gruppo(conn, ids: list[int], valori: dict) -> int:
    """Cambia SOLO i campi indicati, uguali per tutti gli articoli scelti; il resto resta com'e'.
    Tutto o niente: se un valore non va bene non si cambia nessun articolo."""
    if not ids:
        raise ValueError("Seleziona almeno un articolo.")
    if not valori:
        raise ValueError("Non hai cambiato nessun campo.")
    for k in valori:
        if k not in CAMPI_GRUPPO:
            raise ValueError(f"Campo non modificabile: {k}")
    v = dict(valori)
    if "famiglia" in v and v["famiglia"] not in FAMIGLIE:
        raise ValueError("Famiglia non valida.")
    if "ricarico_tipo" in v:
        v["ricarico_tipo"] = v["ricarico_tipo"] or None
        if v["ricarico_tipo"] and v["ricarico_tipo"] not in TIPI_RICARICO:
            raise ValueError("Tipo di ricarico non valido.")
    if v.get("scorta_minima") is not None and v["scorta_minima"] < 0:
        raise ValueError("La scorta minima non può essere negativa.")
    if "scorta_minima" in v and not v["scorta_minima"]:
        v["scorta_minima"] = None
    if "gruppo" in v:
        v["gruppo"] = (v["gruppo"] or "").strip() or None
    if v.get("fornitore_id") and not conn.execute("SELECT 1 FROM fornitori WHERE id = ?",
                                                  (v["fornitore_id"],)).fetchone():
        raise ValueError("Fornitore non trovato.")
    if "attivo" in v:
        v["attivo"] = 1 if v["attivo"] else 0
    sets = ", ".join(f"{k} = ?" for k in v)
    with conn:                                   # un'unica transazione
        n = conn.execute(f"UPDATE articoli SET {sets} WHERE id IN ({','.join('?' * len(ids))})",
                         [*v.values(), *ids]).rowcount
    return n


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
        fid = conn.execute("SELECT id FROM fornitori WHERE nome = ?", (fa,)).fetchone()[0]
        aumenta_listino(conn, ids, pct=4, valido_dal=luglio, fornitore_id=fid)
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


# ------------------------------------------------------------------ storico prezzi e fornitori
def _fattura_del_prezzo(conn, pid: int):
    return conn.execute("SELECT fa.id, fa.numero FROM prezzi p JOIN fatture fa ON fa.caricamento_id = p.caricamento_id "
                        "WHERE p.id = ? AND p.caricamento_id IS NOT NULL", (pid,)).fetchone()


def modifica_prezzo(conn, pid: int, prezzo: float, um_prezzo: str, valido_dal: str, fornitore: str | None) -> bool:
    """Corregge un prezzo dello storico. Quelli nati da una fattura si correggono dalla fattura.
    Ritorna True se e' cambiato qualcosa."""
    from .servizi import assicura_fornitore
    fa = _fattura_del_prezzo(conn, pid)
    if fa:
        raise ValueError(f"Il prezzo viene dalla fattura {fa['numero']}: si corregge dalla fattura.")
    if prezzo is None or prezzo < 0:
        raise ValueError("Prezzo non valido.")
    fid = assicura_fornitore(conn, (fornitore or "").strip() or None)
    cur = conn.execute("UPDATE prezzi SET prezzo = ?, um_prezzo = ?, valido_dal = ?, fornitore_id = ? WHERE id = ? "
                       "AND NOT (abs(prezzo - ?) < 0.000001 AND um_prezzo = ? AND valido_dal = ? "
                       "AND fornitore_id IS ?)", (prezzo, um_prezzo, valido_dal, fid, pid,
                                                  prezzo, um_prezzo, valido_dal, fid))
    return cur.rowcount > 0


def elimina_prezzo(conn, pid: int) -> int | None:
    """Toglie un prezzo dallo storico. Ritorna il fornitore della riga (per proporre di eliminarlo)."""
    r = conn.execute("SELECT fornitore_id FROM prezzi WHERE id = ?", (pid,)).fetchone()
    if r is None:
        return None
    fa = _fattura_del_prezzo(conn, pid)
    if fa:
        raise ValueError(f"Il prezzo viene dalla fattura {fa['numero']}: si toglie eliminando o correggendo la fattura.")
    conn.execute("DELETE FROM prezzi WHERE id = ?", (pid,))
    conn.commit()
    return r["fornitore_id"]


def dipendenze_fornitore(conn, fid: int, *, anche_prezzi: bool = True) -> list[dict]:
    """Dove e' usato il fornitore. Fatture e movimenti bloccano l'eliminazione (si disattiva);
    i prezzi no: si eliminano con lui (vedi anteprima_elimina_fornitore)."""
    out = []
    for uno, tanti, sql in ([("prezzo", "prezzi", "SELECT COUNT(*) FROM prezzi WHERE fornitore_id = ?")] if anche_prezzi else []) + [
        ("fattura", "fatture", "SELECT COUNT(*) FROM fatture WHERE fornitore_id = ?"),
        ("movimento di magazzino", "movimenti di magazzino", "SELECT COUNT(*) FROM movimenti WHERE fornitore_id = ?"),
        ("serramento in rivendita nei preventivi", "serramenti in rivendita nei preventivi",
         "SELECT COUNT(*) FROM posizioni WHERE fornitore_id = ?"),
    ]:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                            (sql.split(" FROM ")[1].split()[0],)).fetchone():
            continue
        n = conn.execute(sql, (fid,)).fetchone()[0]
        if n:
            out.append({"cosa": uno if n == 1 else tanti, "n": n})
    return out


def anteprima_elimina_fornitore(conn, fid: int) -> dict:
    """Cosa succede eliminando il fornitore con i suoi prezzi:
    - articoli che ha solo lui: eliminati, o disattivati se usati altrove;
    - articoli che hanno anche altri fornitori: perdono solo i suoi prezzi."""
    blocchi = dipendenze_fornitore(conn, fid, anche_prezzi=False)
    arts = conn.execute("SELECT DISTINCT a.* FROM articoli a WHERE a.fornitore_id = ? "
                        "OR a.id IN (SELECT articolo_id FROM prezzi WHERE fornitore_id = ?) ORDER BY a.codice",
                        (fid, fid)).fetchall()
    eliminati, disattivati, restano = [], [], []
    for a in arts:
        altri = [r[0] or "senza fornitore" for r in conn.execute(
            "SELECT DISTINCT f.nome FROM prezzi p LEFT JOIN fornitori f ON f.id = p.fornitore_id "
            "WHERE p.articolo_id = ? AND COALESCE(p.fornitore_id, 0) != ? ORDER BY f.nome", (a["id"], fid))]
        # usato da un catalogo: resta (il catalogo ne ha bisogno), senza i prezzi di questo fornitore
        altri += [f"catalogo {n}" for n in cataloghi_articolo(conn, a["id"])]
        dip = dipendenze_articolo(conn, a["id"])
        if altri:
            restano.append({"a": a, "altri": altri})
        elif dip:
            disattivati.append({"a": a, "dove": ", ".join(f"{d['n']} {d['cosa']}" for d in dip)})
        else:
            eliminati.append({"a": a})
    n_prezzi = conn.execute("SELECT COUNT(*) FROM prezzi WHERE fornitore_id = ?", (fid,)).fetchone()[0]
    cataloghi = [r[0] for r in conn.execute(
        "SELECT c.nome FROM cataloghi_fornitori cf JOIN cataloghi c ON c.id = cf.catalogo_id "
        "WHERE cf.fornitore_id = ? ORDER BY c.nome", (fid,))] if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'cataloghi_fornitori'").fetchone() else []
    return {"blocchi": blocchi, "eliminati": eliminati, "disattivati": disattivati, "restano": restano,
            "n_prezzi": n_prezzi, "cataloghi": cataloghi}


def elimina_fornitore(conn, fid: int) -> dict:
    """Elimina il fornitore e i suoi prezzi (vedi anteprima_elimina_fornitore). Con fatture o movimenti no."""
    an = anteprima_elimina_fornitore(conn, fid)
    if an["blocchi"]:
        raise ValueError("Il fornitore ha " + ", ".join(f"{d['n']} {d['cosa']}" for d in an["blocchi"])
                         + ": si può solo disattivare.")
    with conn:
        for r in an["restano"]:      # il preferito passa al fornitore con il prezzo piu' recente
            if r["a"]["fornitore_id"] == fid:
                nuovo = conn.execute("SELECT fornitore_id FROM prezzi WHERE articolo_id = ? AND fornitore_id IS NOT NULL "
                                     "AND fornitore_id != ? ORDER BY valido_dal DESC, id DESC LIMIT 1",
                                     (r["a"]["id"], fid)).fetchone()
                conn.execute("UPDATE articoli SET fornitore_id = ? WHERE id = ?", (nuovo[0] if nuovo else None, r["a"]["id"]))
        conn.execute("DELETE FROM prezzi WHERE fornitore_id = ?", (fid,))
        for r in an["eliminati"]:
            conn.execute("DELETE FROM prezzi WHERE articolo_id = ?", (r["a"]["id"],))
            conn.execute("DELETE FROM articoli WHERE id = ?", (r["a"]["id"],))
        for r in an["disattivati"]:
            conn.execute("UPDATE articoli SET attivo = 0 WHERE id = ?", (r["a"]["id"],))
        conn.execute("UPDATE articoli SET fornitore_id = NULL WHERE fornitore_id = ?", (fid,))
        if an["cataloghi"]:      # i cataloghi restano, con gli altri fornitori
            conn.execute("DELETE FROM cataloghi_fornitori WHERE fornitore_id = ?", (fid,))
        conn.execute("DELETE FROM fornitori WHERE id = ?", (fid,))
    return an
