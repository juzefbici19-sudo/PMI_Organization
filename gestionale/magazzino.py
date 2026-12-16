"""Magazzino avanzato: materiale impegnato dalle commesse, disponibile, da ordinare, prelievi e resi.

- Fabbisogno di una commessa = la sua distinta corrente.
- Prelevato = scarichi fatti per quella commessa, meno il materiale tornato dal cantiere.
- Impegnato = quello che le commesse accettate (non ancora finite) devono ancora prelevare.
- Disponibile = giacenza di tutti i magazzini - impegnato. Se e' negativo, va ordinato.

I resi non cambiano la tabella dei movimenti: sono carichi/scarichi con una causale.
"""
from __future__ import annotations

import sqlite3
from datetime import date

from . import servizi as s

# commesse che tengono "prenotato" il materiale: accettate ma con i lavori non ancora finiti
STATI_IMPEGNO = ("accettata", "produzione", "posa")
CAUSALI = {"reso_fornitore": "Reso al fornitore", "reso_cantiere": "Reso dal cantiere",
           "prelievo": "Prelievo per commessa"}
EPS = 1e-9


def migra(conn: sqlite3.Connection) -> None:
    col = {r[1] for r in conn.execute("PRAGMA table_info(movimenti)")}
    if "causale" not in col:
        conn.execute("ALTER TABLE movimenti ADD COLUMN causale TEXT")
    if "fornitore_id" not in col:
        conn.execute("ALTER TABLE movimenti ADD COLUMN fornitore_id INTEGER REFERENCES fornitori(id)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_movimenti_commessa ON movimenti(commessa_id, articolo_id)")
    if "scorta_minima" not in {r[1] for r in conn.execute("PRAGMA table_info(articoli)")}:
        conn.execute("ALTER TABLE articoli ADD COLUMN scorta_minima REAL")
    if "impegna_magazzino" not in {r[1] for r in conn.execute("PRAGMA table_info(preventivi)")}:
        conn.execute("ALTER TABLE preventivi ADD COLUMN impegna_magazzino INTEGER NOT NULL DEFAULT 0")
    conn.commit()


# ------------------------------------------------------------------ fabbisogno

def _richiesto(conn, cid: int) -> dict[int, float]:
    """Quantita' per articolo che la commessa deve prelevare (nell'unita' dell'articolo): la distinta corrente;
    senza distinta, i materiali dei suoi preventivi accettati che hanno "impegna il magazzino"."""
    d = conn.execute("SELECT id FROM distinte WHERE commessa_id = ? ORDER BY data_documento DESC, id DESC "
                     "LIMIT 1", (cid,)).fetchone()
    if d is not None:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT articolo_id, SUM(quantita) FROM righe_distinta WHERE distinta_id = ? GROUP BY articolo_id",
            (d["id"],))}
    out: dict[int, float] = {}
    for (pid,) in conn.execute("SELECT id FROM preventivi WHERE commessa_id = ? AND stato = 'accettato' "
                               "AND impegna_magazzino = 1", (cid,)):
        for aid, q in materiali_preventivo(conn, pid).items():
            out[aid] = out.get(aid, 0.0) + q
    return out


def materiali_preventivo(conn, pid: int) -> dict[int, float]:
    """Righe di materiale del preventivo legate a un articolo, convertite nell'unita' dell'articolo."""
    out: dict[int, float] = {}
    for r in conn.execute("SELECT articolo_id, quantita, um FROM righe_preventivo WHERE preventivo_id = ? "
                          "AND tipo = 'materiale' AND articolo_id IS NOT NULL", (pid,)).fetchall():
        art = conn.execute("SELECT * FROM articoli WHERE id = ?", (r["articolo_id"],)).fetchone()
        if art is None:
            continue
        q = r["quantita"] or 0.0
        if r["um"] and r["um"] != art["um"]:
            try:
                q = s.converti(q, r["um"], art["um"], art)
            except (ValueError, KeyError, TypeError):
                pass                      # unita' non convertibile: si tiene la quantita' scritta
        out[art["id"]] = out.get(art["id"], 0.0) + q
    from .configuratore import materiali as materiali_posizioni
    for aid, q in materiali_posizioni(conn, pid).items():     # serramenti calcolati dal configuratore
        out[aid] = out.get(aid, 0.0) + q
    return out


# preventivi che tengono "prenotato" il materiale: con l'interruttore acceso, non ancora decisi,
# e non sostituiti da una revisione successiva (-R1, -R2...)
_PREVENTIVI_APERTI = ("SELECT p.id, p.numero, p.cliente, p.stato FROM preventivi p WHERE p.impegna_magazzino = 1 "
                      "AND p.stato IN ('bozza', 'inviato') AND NOT EXISTS "
                      "(SELECT 1 FROM preventivi r WHERE r.origine_id = p.id)")


# un movimento conta come "prelevato per la commessa" se e' uno scarico verso il cantiere
# o un reso dal cantiere (che lo riduce). Carichi da fattura per la commessa e resi al fornitore no.
_PRELEVATO = ("(mv.tipo = 'scarico' AND COALESCE(mv.causale, '') <> 'reso_fornitore' "
              "OR mv.causale = 'reso_cantiere')")


def _prelevato(conn, cid: int) -> dict[int, float]:
    return {r[0]: -r[1] for r in conn.execute(
        f"SELECT mv.articolo_id, SUM(mv.quantita) FROM movimenti mv WHERE mv.commessa_id = ? AND {_PRELEVATO} "
        "GROUP BY mv.articolo_id", (cid,))}


def giacenze_totali(conn, magazzino: str | None = None) -> dict[int, float]:
    sql = "SELECT mv.articolo_id, SUM(mv.quantita) FROM movimenti mv"
    par: list = []
    if magazzino:
        sql += " JOIN magazzini m ON m.id = mv.magazzino_id WHERE m.codice = ?"
        par.append(magazzino)
    return {r[0]: r[1] for r in conn.execute(sql + " GROUP BY mv.articolo_id", par)}


def fabbisogno_commessa(conn, cid: int) -> list[dict]:
    """Per ogni articolo della distinta: richiesto, prelevato, da prelevare, giacenza e disponibile."""
    richiesto, prelevato = _richiesto(conn, cid), _prelevato(conn, cid)
    ids = set(richiesto) | {k for k, v in prelevato.items() if abs(v) > EPS}
    if not ids:
        return []
    giac, imp = giacenze_totali(conn), impegnato(conn)
    arts = {a["id"]: a for a in conn.execute(
        f"SELECT * FROM articoli WHERE id IN ({','.join('?' * len(ids))})", list(ids))}
    out = []
    for aid in ids:
        a = arts[aid]
        ric, pre = richiesto.get(aid, 0.0), prelevato.get(aid, 0.0)
        out.append({"articolo_id": aid, "codice": a["codice"], "descrizione": a["descrizione"],
                    "famiglia": a["famiglia"], "um": a["um"], "richiesto": ric, "prelevato": pre,
                    "da_prelevare": max(0.0, ric - pre), "giacenza": giac.get(aid, 0.0),
                    "disponibile": giac.get(aid, 0.0) - sum(x["quantita"] for x in imp.get(aid, []))})
    return sorted(out, key=lambda r: (r["famiglia"], r["codice"]))


def impegnato(conn) -> dict[int, list[dict]]:
    """articolo_id -> chi lo impegna: commesse accettate (non ancora finite) e preventivi aperti
    con "impegna il magazzino". Ogni voce: {tipo, id, numero, cliente, stato, quantita}."""
    out: dict[int, list[dict]] = {}
    for co in conn.execute(f"SELECT id, numero, cliente, stato, consegna_prevista FROM commesse "
                           f"WHERE stato IN ({','.join('?' * len(STATI_IMPEGNO))}) ORDER BY numero",
                           STATI_IMPEGNO).fetchall():
        richiesto, prelevato = _richiesto(conn, co["id"]), _prelevato(conn, co["id"])
        for aid, q in richiesto.items():
            resto = q - prelevato.get(aid, 0.0)
            if resto > EPS:
                out.setdefault(aid, []).append({"tipo": "commessa", "id": co["id"], "commessa_id": co["id"],
                                                "numero": co["numero"], "cliente": co["cliente"], "stato": co["stato"],
                                                "consegna": co["consegna_prevista"], "quantita": resto})
    for p in conn.execute(_PREVENTIVI_APERTI + " ORDER BY p.numero").fetchall():
        for aid, q in materiali_preventivo(conn, p["id"]).items():
            if q > EPS:
                out.setdefault(aid, []).append({"tipo": "preventivo", "id": p["id"], "numero": p["numero"],
                                                "cliente": p["cliente"], "stato": p["stato"], "quantita": q})
    return out


def _riga_disponibilita(a, g: float, chi: list[dict]) -> dict:
    i = sum(x["quantita"] for x in chi)
    disp = g - i
    scorta = a["scorta_minima"] or 0.0
    return {"articolo_id": a["id"], "codice": a["codice"], "descrizione": a["descrizione"],
            "famiglia": a["famiglia"], "um": a["um"], "fornitore": a["fornitore"], "giacenza": g,
            "impegnato": i, "disponibile": disp, "scorta_minima": a["scorta_minima"],
            "sotto_scorta": bool(scorta) and disp < scorta - EPS,
            # si ordina quanto serve per coprire gli impegni e tornare alla scorta minima
            "da_ordinare": max(0.0, scorta - disp), "commesse": chi}


def disponibilita(conn, *, q: str = "", famiglia: str = "", solo: str = "") -> list[dict]:
    """Un rigo per articolo con giacenza, impegni o scorta minima: giacenza, impegnato, disponibile,
    da ordinare. solo: '' tutti, 'impegnati', 'da_ordinare', 'sotto_scorta'."""
    giac, imp = giacenze_totali(conn), impegnato(conn)
    ids = {k for k, v in giac.items() if abs(v) > EPS} | set(imp) | \
        {r[0] for r in conn.execute("SELECT id FROM articoli WHERE scorta_minima > 0")}
    if not ids:
        return []
    sql = (f"SELECT a.*, f.nome AS fornitore FROM articoli a LEFT JOIN fornitori f ON f.id = a.fornitore_id "
           f"WHERE a.id IN ({','.join('?' * len(ids))})")
    par: list = list(ids)
    if q:
        sql += " AND (a.codice LIKE ? OR a.descrizione LIKE ?)"
        par += [f"%{q}%", f"%{q}%"]
    if famiglia:
        sql += " AND a.famiglia = ?"
        par.append(famiglia)
    out = []
    for a in conn.execute(sql + " ORDER BY a.famiglia, a.codice", par):
        r = _riga_disponibilita(a, giac.get(a["id"], 0.0), imp.get(a["id"], []))
        if solo == "impegnati" and r["impegnato"] <= EPS:
            continue
        if solo == "da_ordinare" and r["da_ordinare"] <= EPS:
            continue
        if solo == "sotto_scorta" and not r["sotto_scorta"]:
            continue
        out.append(r)
    return out


def verifica_preventivo(conn, pid: int) -> list[dict]:
    """Per ogni materiale del preventivo: basta il magazzino? Confronta con quanto resta libero
    (giacenza meno gli impegni degli altri) e con la scorta minima."""
    p = conn.execute("SELECT id, commessa_id FROM preventivi WHERE id = ?", (pid,)).fetchone()
    mat = materiali_preventivo(conn, pid)
    if not mat:
        return []
    giac, imp = giacenze_totali(conn), impegnato(conn)
    out = []
    for aid, q in mat.items():
        a = conn.execute("SELECT * FROM articoli WHERE id = ?", (aid,)).fetchone()
        altri = sum(x["quantita"] for x in imp.get(aid, [])
                    if not (x["tipo"] == "preventivo" and x["id"] == pid)
                    and not (x["tipo"] == "commessa" and p["commessa_id"] and x["id"] == p["commessa_id"]))
        libero = giac.get(aid, 0.0) - altri
        dopo = libero - q
        scorta = a["scorta_minima"] or 0.0
        out.append({"articolo_id": aid, "codice": a["codice"], "descrizione": a["descrizione"], "um": a["um"],
                    "richiesto": q, "giacenza": giac.get(aid, 0.0), "impegnato_altri": altri, "libero": libero,
                    "dopo": dopo, "scorta_minima": a["scorta_minima"], "manca": max(0.0, -dopo),
                    "da_rifornire": max(0.0, scorta - dopo)})
    return sorted(out, key=lambda r: (-r["da_rifornire"], r["codice"]))


def esporta_tutto(conn) -> list[dict]:
    """Tutto il magazzino in una tabella: ogni articolo, anche a zero, con giacenza per magazzino,
    impegnato, disponibile, scorta minima, prezzo e valore."""
    mags = [r["codice"] for r in conn.execute("SELECT codice FROM magazzini ORDER BY codice")]
    per_mag = {(r[0], r[1]): r[2] for r in conn.execute(
        "SELECT mv.articolo_id, m.codice, SUM(mv.quantita) FROM movimenti mv JOIN magazzini m "
        "ON m.id = mv.magazzino_id GROUP BY mv.articolo_id, m.id")}
    giac, imp = giacenze_totali(conn), impegnato(conn)
    out = []
    for a in conn.execute("SELECT a.*, f.nome AS fornitore FROM articoli a LEFT JOIN fornitori f "
                          "ON f.id = a.fornitore_id ORDER BY a.famiglia, a.codice").fetchall():
        r = _riga_disponibilita(a, giac.get(a["id"], 0.0), imp.get(a["id"], []))
        prezzo, valore = s.valore(conn, a, r["giacenza"])
        riga = {"codice": a["codice"], "descrizione": a["descrizione"], "famiglia": a["famiglia"],
                "gruppo": a["gruppo"], "um": a["um"], "fornitore_preferito": a["fornitore"]}
        for m in mags:
            riga[f"giacenza_{m}"] = round(per_mag.get((a["id"], m), 0.0), 3)
        riga.update({"giacenza_totale": round(r["giacenza"], 3), "impegnato": round(r["impegnato"], 3),
                     "disponibile": round(r["disponibile"], 3), "scorta_minima": a["scorta_minima"],
                     "da_ordinare": round(r["da_ordinare"], 3),
                     "prezzo": prezzo["prezzo"] if prezzo else None,
                     "um_prezzo": prezzo["um_prezzo"] if prezzo else None, "valore": valore})
        out.append(riga)
    return out


def da_ordinare_excel(conn) -> list[dict]:
    """Righe per l'Excel degli ordini, raggruppabili per fornitore preferito."""
    righe = disponibilita(conn, solo="da_ordinare")
    return [{"fornitore": r["fornitore"] or "(nessun fornitore preferito)", "codice": r["codice"],
             "descrizione": r["descrizione"], "da_ordinare": round(r["da_ordinare"], 3), "um": r["um"],
             "giacenza": round(r["giacenza"], 3), "impegnato": round(r["impegnato"], 3),
             "scorta_minima": r["scorta_minima"],
             "per": ", ".join(("prev. " if c["tipo"] == "preventivo" else "") + c["numero"] for c in r["commesse"])}
            for r in sorted(righe, key=lambda r: (r["fornitore"] or "~", r["codice"]))]


def bozze_ordine(conn) -> list[dict]:
    """Il "da ordinare" diviso per fornitore preferito, pronto da stampare o mandare per email.
    Non registra nulla: e' solo una bozza da controllare (quantita' a pezzi arrotondate per eccesso)."""
    import math
    per: dict = {}
    for r in disponibilita(conn, solo="da_ordinare"):
        fo = conn.execute("SELECT f.* FROM articoli a JOIN fornitori f ON f.id = a.fornitore_id WHERE a.id = ?",
                          (r["articolo_id"],)).fetchone()
        chiave = fo["id"] if fo else 0
        if chiave not in per:
            per[chiave] = {"fornitore": dict(fo) if fo else None, "righe": []}
        q = r["da_ordinare"]
        q = math.ceil(q - EPS) if (r["um"] or "pz") == "pz" else round(q, 3)
        per[chiave]["righe"].append({"codice": r["codice"], "descrizione": r["descrizione"], "quantita": q,
                                     "um": r["um"] or "pz", "giacenza": r["giacenza"], "impegnato": r["impegnato"],
                                     "per": ", ".join(("prev. " if c["tipo"] == "preventivo" else "") + c["numero"]
                                                      for c in r["commesse"])})
    return sorted(per.values(), key=lambda b: (b["fornitore"] is None, (b["fornitore"] or {}).get("nome", "")))


# ------------------------------------------------------------------ prelievo

def anteprima_prelievo(conn, cid: int, magazzino: str) -> list[dict]:
    """Cosa si scaricherebbe dal magazzino per la commessa: il da prelevare, fin dove c'e' giacenza."""
    giac = giacenze_totali(conn, magazzino)
    out = []
    for r in fabbisogno_commessa(conn, cid):
        if r["da_prelevare"] <= EPS:
            continue
        nel_mag = giac.get(r["articolo_id"], 0.0)
        prelevabile = max(0.0, min(r["da_prelevare"], nel_mag))
        out.append({**r, "nel_magazzino": nel_mag, "prelevabile": round(prelevabile, 3),
                    "mancante": round(r["da_prelevare"] - prelevabile, 3)})
    return out


def preleva(conn, cid: int, magazzino: str, quantita: dict[int, float], data: str | None = None) -> int:
    """Scarica dal magazzino per la commessa le quantita' confermate. Ritorna i movimenti creati."""
    co = conn.execute("SELECT numero FROM commesse WHERE id = ?", (cid,)).fetchone()
    mid = s.assicura_magazzino(conn, magazzino)
    data = data or date.today().isoformat()
    n = 0
    with conn:
        for aid, q in quantita.items():
            if q is None or q <= EPS:
                continue
            conn.execute("INSERT INTO movimenti (data, tipo, articolo_id, magazzino_id, quantita, commessa_id, "
                         "causale, note) VALUES (?,?,?,?,?,?,?,?)",
                         (data, "scarico", aid, mid, -abs(q), cid, "prelievo", f"Prelievo per commessa {co['numero']}"))
            n += 1
    return n


# ------------------------------------------------------------------ resi

def _movimento_con_causale(conn, codice, quantita, magazzino, causale, *, data=None, commessa=None,
                           fornitore_id=None, note=None) -> int:
    art = s.articolo(conn, codice)
    cid = None
    if commessa:
        r = conn.execute("SELECT id FROM commesse WHERE numero = ?", (commessa,)).fetchone()
        if r is None:
            raise ValueError(f"La commessa {commessa} non esiste.")
        cid = r["id"]
    with conn:
        return conn.execute(
            "INSERT INTO movimenti (data, tipo, articolo_id, magazzino_id, quantita, commessa_id, causale, "
            "fornitore_id, note) VALUES (?,?,?,?,?,?,?,?,?)",
            (data or date.today().isoformat(), "carico" if quantita > 0 else "scarico", art["id"],
             s.assicura_magazzino(conn, magazzino), quantita, cid, causale, fornitore_id, note)).lastrowid


def reso_fornitore(conn, codice: str, quantita: float, magazzino: str, fornitore_id: int | None, *,
                   data: str | None = None, commessa: str | None = None, note: str | None = None) -> int:
    """Materiale che torna al fornitore: esce dal magazzino. La nota di credito arriva poi con le fatture."""
    if not fornitore_id:
        raise ValueError("Scegli il fornitore a cui torna il materiale.")
    _verifica_giacenza(conn, codice, quantita, magazzino)
    nome = conn.execute("SELECT nome FROM fornitori WHERE id = ?", (fornitore_id,)).fetchone()
    return _movimento_con_causale(conn, codice, -abs(quantita), magazzino, "reso_fornitore", data=data,
                                  commessa=commessa, fornitore_id=fornitore_id,
                                  note=note or f"Reso al fornitore {nome['nome'] if nome else ''}".strip())


def reso_cantiere(conn, codice: str, quantita: float, magazzino: str, commessa: str, *,
                  data: str | None = None, note: str | None = None) -> int:
    """Materiale avanzato che torna dal cantiere: rientra in magazzino e non pesa piu' sulla commessa."""
    if not commessa:
        raise ValueError("Scrivi la commessa da cui torna il materiale.")
    s.articolo(conn, codice)
    return _movimento_con_causale(conn, codice, abs(quantita), magazzino, "reso_cantiere", data=data,
                                  commessa=commessa, note=note or f"Reso dal cantiere {commessa}")


def _verifica_giacenza(conn, codice: str, quantita: float, magazzino: str) -> None:
    art = s.articolo(conn, codice)
    g = giacenze_totali(conn, magazzino).get(art["id"], 0.0)
    if abs(quantita) > g + EPS:
        raise ValueError(f"In {magazzino} ci sono solo {g:g} {art['um']} di {codice}.")


# ------------------------------------------------------------------ elenco movimenti

def movimenti(conn, *, tipo: str = "", q: str = "", magazzino: str = "", dal: str = "", al: str = "",
              limite: int = 300) -> list[sqlite3.Row]:
    sql = ("SELECT mv.*, a.codice, a.descrizione, a.um, m.codice AS magazzino, co.numero AS commessa, "
           "co.id AS cid, f.nome AS fornitore FROM movimenti mv JOIN articoli a ON a.id = mv.articolo_id "
           "JOIN magazzini m ON m.id = mv.magazzino_id LEFT JOIN commesse co ON co.id = mv.commessa_id "
           "LEFT JOIN fornitori f ON f.id = mv.fornitore_id WHERE 1=1")
    par: list = []
    if tipo in ("reso_fornitore", "reso_cantiere", "prelievo"):
        sql += " AND mv.causale = ?"
        par.append(tipo)
    elif tipo == "resi":
        sql += " AND mv.causale IN ('reso_fornitore', 'reso_cantiere')"
    elif tipo:
        sql += " AND mv.tipo = ?"
        par.append(tipo)
    if q:
        sql += " AND (a.codice LIKE ? OR a.descrizione LIKE ? OR co.numero LIKE ? OR mv.note LIKE ?)"
        par += [f"%{q}%"] * 4
    if magazzino:
        sql += " AND m.codice = ?"
        par.append(magazzino)
    if dal:
        sql += " AND mv.data >= ?"
        par.append(dal)
    if al:
        sql += " AND mv.data <= ?"
        par.append(al)
    return conn.execute(sql + " ORDER BY mv.data DESC, mv.id DESC LIMIT ?", par + [limite]).fetchall()


def nome_movimento(r) -> str:
    if r["causale"] in CAUSALI:
        return CAUSALI[r["causale"]]
    return {"carico": "Carico", "scarico": "Scarico", "trasferimento": "Trasferimento",
            "rettifica": "Rettifica inventario"}.get(r["tipo"], r["tipo"])
