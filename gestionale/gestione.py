"""Costi e ricavi unificati e gruppi di lavoro.

Tutti i movimenti economici stanno in una sola tabella (movimenti_bilancio): spese a mano,
spese ricorrenti, buste paga e scadenze delle fatture. Niente campi copiati:
- imponibile e IVA si calcolano da importo e aliquota (trigger), per le fatture dai loro totali;
- il documento di origine si ricava dai collegamenti (fattura, spesa ricorrente, busta paga);
- il gruppo di lavoro si prende dal movimento, oppure dalla fattura, dalla spesa ricorrente
  o dalla commessa a cui e' collegato;
- costo diretto o indiretto dipende dalla categoria (un costo con commessa e' sempre diretto).
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

GRUPPI_PROPOSTI = ["Serramenti", "Zanzariere", "Tende da sole", "Lavorazioni in ferro",
                   "Manutenzioni e riparazioni", "Costi generali aziendali"]
GENERALE = "Costi generali aziendali"
NATURE = {"diretto": "Costo diretto", "indiretto": "Costo indiretto (generale)",
          "escluso": "Non è un costo (IVA, giroconti)"}
DIRETTI = ("Profili", "Accessori e ferramenta", "Vetri", "Consumabili (silicone, schiume, viteria)",
           "Smaltimento infissi dismessi", "Collaboratori e posatori esterni")
ESCLUSI = ("IVA da versare",)


def _colonna(conn, tabella, colonna, definizione):
    if colonna not in {r[1] for r in conn.execute(f"PRAGMA table_info({tabella})")}:
        conn.execute(f"ALTER TABLE {tabella} ADD COLUMN {colonna} {definizione}")
        return True
    return False


def migra(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS gruppi_lavoro (
        id       INTEGER PRIMARY KEY,
        nome     TEXT NOT NULL,
        padre_id INTEGER REFERENCES gruppi_lavoro(id),
        generale INTEGER NOT NULL DEFAULT 0,   -- 1 = costi generali dell'azienda
        attivo   INTEGER NOT NULL DEFAULT 1,
        ordine   INTEGER NOT NULL DEFAULT 0,
        UNIQUE (nome, padre_id))""")
    if conn.execute("SELECT COUNT(*) FROM gruppi_lavoro").fetchone()[0] == 0:
        for i, nome in enumerate(GRUPPI_PROPOSTI):
            conn.execute("INSERT INTO gruppi_lavoro (nome, generale, ordine) VALUES (?,?,?)",
                         (nome, 1 if nome == GENERALE else 0, i))
    for tab in ("movimenti_bilancio", "fatture", "commesse", "voci_ricorrenti"):
        _colonna(conn, tab, "gruppo_lavoro_id", "INTEGER REFERENCES gruppi_lavoro(id)")
    nuova_imp = _colonna(conn, "movimenti_bilancio", "imponibile", "REAL")
    _colonna(conn, "movimenti_bilancio", "iva", "REAL")
    nuova_fat = _colonna(conn, "movimenti_bilancio", "fattura_id", "INTEGER")
    if _colonna(conn, "categorie_bilancio", "natura", "TEXT NOT NULL DEFAULT 'indiretto'"):
        conn.execute(f"UPDATE categorie_bilancio SET natura = 'diretto' WHERE tipo = 'uscita' AND nome IN "
                     f"({','.join('?' * len(DIRETTI))})", DIRETTI)
        conn.execute(f"UPDATE categorie_bilancio SET natura = 'escluso' WHERE nome IN "
                     f"({','.join('?' * len(ESCLUSI))})", ESCLUSI)
    from .bilancio import riordina_2425
    riordina_2425(conn)
    # imponibile e IVA calcolati da soli (le fatture li scrivono gia' dai loro totali)
    conn.executescript("""
    CREATE TRIGGER IF NOT EXISTS tr_mov_imponibile_ins AFTER INSERT ON movimenti_bilancio
    WHEN NEW.imponibile IS NULL BEGIN
      UPDATE movimenti_bilancio SET
        imponibile = CASE WHEN NEW.iva_pct > 0 THEN round(NEW.importo / (1 + NEW.iva_pct / 100.0), 2)
                     ELSE NEW.importo END,
        iva = CASE WHEN NEW.iva_pct > 0 THEN round(NEW.importo - NEW.importo / (1 + NEW.iva_pct / 100.0), 2)
              ELSE 0 END
      WHERE id = NEW.id;
    END;
    CREATE TRIGGER IF NOT EXISTS tr_mov_imponibile_upd AFTER UPDATE OF importo, iva_pct ON movimenti_bilancio
    WHEN NEW.fattura_id IS NULL BEGIN
      UPDATE movimenti_bilancio SET
        imponibile = CASE WHEN NEW.iva_pct > 0 THEN round(NEW.importo / (1 + NEW.iva_pct / 100.0), 2)
                     ELSE NEW.importo END,
        iva = CASE WHEN NEW.iva_pct > 0 THEN round(NEW.importo - NEW.importo / (1 + NEW.iva_pct / 100.0), 2)
              ELSE 0 END
      WHERE id = NEW.id;
    END;
    """)
    if nuova_fat:
        conn.execute("UPDATE movimenti_bilancio SET fattura_id = CAST(substr(note, 9) AS INTEGER) "
                     "WHERE note LIKE 'fattura:%'")
    if nuova_imp or nuova_fat:
        conn.execute("UPDATE movimenti_bilancio SET "
                     "imponibile = CASE WHEN iva_pct > 0 THEN round(importo / (1 + iva_pct / 100.0), 2) ELSE importo END, "
                     "iva = CASE WHEN iva_pct > 0 THEN round(importo - importo / (1 + iva_pct / 100.0), 2) ELSE 0 END "
                     "WHERE fattura_id IS NULL")
        imposta_imponibile_fatture(conn)
    conn.commit()


def imposta_imponibile_fatture(conn, fattura_id: int | None = None) -> None:
    """Per le scadenze delle fatture: imponibile e IVA in proporzione ai totali della fattura."""
    sql = ("SELECT m.id, m.importo, f.imponibile, f.totale FROM movimenti_bilancio m "
           "JOIN fatture f ON f.id = m.fattura_id")
    righe = conn.execute(sql + (" WHERE f.id = ?" if fattura_id else ""),
                         (fattura_id,) if fattura_id else ()).fetchall()
    for r in righe:
        if r["totale"]:
            imp = round(r["importo"] * (r["imponibile"] or r["totale"]) / r["totale"], 2)
        else:
            imp = r["importo"]
        conn.execute("UPDATE movimenti_bilancio SET imponibile = ?, iva = ? WHERE id = ?",
                     (imp, round(r["importo"] - imp, 2), r["id"]))


# ================================================================ gruppi di lavoro

def gruppi(conn, solo_attivi: bool = True) -> list[dict]:
    """Gruppi in ordine, ognuno seguito dai suoi sottogruppi (con 'livello' e 'percorso')."""
    tutti = conn.execute("SELECT * FROM gruppi_lavoro" + (" WHERE attivo = 1" if solo_attivi else "") +
                         " ORDER BY ordine, nome").fetchall()
    out = []
    for p in (g for g in tutti if g["padre_id"] is None):
        out.append(dict(p) | {"livello": 0, "percorso": p["nome"]})
        for s in (g for g in tutti if g["padre_id"] == p["id"]):
            out.append(dict(s) | {"livello": 1, "percorso": f"{p['nome']} › {s['nome']}"})
    return out


def salva_gruppo(conn, nome: str, padre_id: int | None = None, gid: int | None = None,
                 attivo: bool = True) -> int:
    nome = nome.strip()
    if not nome:
        raise ValueError("Scrivi il nome del gruppo.")
    if gid:
        if padre_id == gid:
            raise ValueError("Un gruppo non può essere sottogruppo di sé stesso.")
        conn.execute("UPDATE gruppi_lavoro SET nome = ?, padre_id = ?, attivo = ? WHERE id = ?",
                     (nome, padre_id, 1 if attivo else 0, gid))
    else:
        ordine = conn.execute("SELECT COALESCE(MAX(ordine), 0) + 1 FROM gruppi_lavoro").fetchone()[0]
        gid = conn.execute("INSERT INTO gruppi_lavoro (nome, padre_id, ordine) VALUES (?,?,?)",
                           (nome, padre_id, ordine)).lastrowid
    conn.commit()
    return gid


def uso_gruppi(conn) -> dict[int, int]:
    uso: dict[int, int] = {}
    for tab in ("movimenti_bilancio", "fatture", "commesse", "voci_ricorrenti"):
        for gid, n in conn.execute(f"SELECT gruppo_lavoro_id, COUNT(*) FROM {tab} "
                                   "WHERE gruppo_lavoro_id IS NOT NULL GROUP BY gruppo_lavoro_id"):
            uso[gid] = uso.get(gid, 0) + n
    return uso


# ================================================================ costi e ricavi

# Il gruppo effettivo e l'origine si ricavano dai collegamenti, senza copiarli.
GRUPPO_EFFETTIVO = ("COALESCE(m.gruppo_lavoro_id, fa.gruppo_lavoro_id, vr.gruppo_lavoro_id, "
                    "co.gruppo_lavoro_id)")
ORIGINE = ("CASE WHEN m.fattura_id IS NOT NULL THEN 'fattura' "
           "WHEN m.ricorrente_id IS NOT NULL THEN 'ricorrente' "
           "WHEN EXISTS (SELECT 1 FROM buste_paga bp WHERE m.id IN (bp.mov_netto_id, bp.mov_inps_id, "
           "bp.mov_irpef_id)) THEN 'busta paga' ELSE 'manuale' END")
NATURA = ("CASE WHEN m.tipo = 'entrata' THEN 'ricavo' WHEN c.natura = 'escluso' THEN 'escluso' "
          "WHEN g.generale = 1 OR gp.generale = 1 THEN 'indiretto' "
          "WHEN m.commessa_id IS NOT NULL THEN 'diretto' ELSE c.natura END")

SELECT_MOVIMENTI = f"""
SELECT m.*, c.nome AS categoria, c.gruppo, c.natura AS natura_categoria, co.numero AS commessa,
       {GRUPPO_EFFETTIVO} AS gruppo_lavoro, g.nome AS gruppo_lavoro_nome, g.padre_id AS gruppo_padre_id,
       gp.nome AS gruppo_padre_nome, COALESCE(gp.id, g.id) AS gruppo_principale_id,
       {ORIGINE} AS origine, {NATURA} AS natura, fa.numero AS fattura_numero, fa.data AS fattura_data
FROM movimenti_bilancio m
JOIN categorie_bilancio c ON c.id = m.categoria_id
LEFT JOIN commesse co ON co.id = m.commessa_id
LEFT JOIN fatture fa ON fa.id = m.fattura_id
LEFT JOIN voci_ricorrenti vr ON vr.id = m.ricorrente_id
LEFT JOIN gruppi_lavoro g ON g.id = {GRUPPO_EFFETTIVO}
LEFT JOIN gruppi_lavoro gp ON gp.id = g.padre_id
"""


def movimenti(conn, dal: str, al: str, *, tipo: str | None = None, categoria_id: int | None = None,
              solo_da_pagare: bool = False, gruppo_id: int | None = None,
              natura: str | None = None, origine: str | None = None,
              controparte: str | None = None, commessa_id: int | None = None,
              stato: str | None = None, articolo: str | None = None) -> list[sqlite3.Row]:
    sql = SELECT_MOVIMENTI + " WHERE m.data BETWEEN ? AND ? "
    par: list = [dal, al]
    if tipo:
        sql += "AND m.tipo = ? "
        par.append(tipo)
    if isinstance(categoria_id, str) and categoria_id.startswith("g:"):   # tutta una macro-voce
        sql += "AND c.gruppo = ? "
        par.append(categoria_id[2:])
    elif categoria_id:
        sql += "AND m.categoria_id = ? "
        par.append(categoria_id)
    if solo_da_pagare:
        sql += "AND m.pagato = 0 "
    if gruppo_id == -1:                # come la riga "Da assegnare" dei margini
        sql += f"AND {GRUPPO_EFFETTIVO} IS NULL AND ({NATURA}) IN ('ricavo', 'diretto') "
    elif gruppo_id:
        sql += f"AND ({GRUPPO_EFFETTIVO} = ? OR g.padre_id = ?) "
        par += [gruppo_id, gruppo_id]
    if natura == "economico":          # ricavi e costi veri (senza IVA versata, giroconti)
        sql += f"AND {NATURA} <> 'escluso' "
    elif natura == "costo":
        sql += f"AND m.tipo = 'uscita' AND {NATURA} <> 'escluso' "
    elif natura:
        sql += f"AND {NATURA} = ? "
        par.append(natura)
    if origine:
        sql += f"AND {ORIGINE} = ? "
        par.append(origine)
    if controparte:
        sql += "AND (m.controparte LIKE ? OR fa.controparte LIKE ?) "
        par += [f"%{controparte}%"] * 2
    if commessa_id:
        sql += "AND m.commessa_id = ? "
        par.append(commessa_id)
    if stato == "pagato":
        sql += "AND m.pagato = 1 "
    elif stato == "aperto":
        sql += "AND m.pagato = 0 "
    elif stato == "scaduto":
        sql += "AND m.pagato = 0 AND m.data < date('now') "
    if articolo:
        sql += ("AND EXISTS (SELECT 1 FROM righe_fattura rf WHERE rf.fattura_id = m.fattura_id "
                "AND (rf.codice LIKE ? OR rf.descrizione LIKE ?)) ")
        par += [f"%{articolo}%"] * 2
    return conn.execute(sql + "ORDER BY m.data, m.id", par).fetchall()


FILTRI = ("tipo", "categoria_id", "gruppo_id", "natura", "origine", "controparte", "commessa_id",
          "stato", "articolo")


def riepilogo(conn, dal: str, al: str, **filtri) -> dict:
    """Numeri del cruscotto per il periodo e i filtri scelti (importi senza IVA, salvo 'lordo')."""
    righe = movimenti(conn, dal, al, **filtri)
    oggi = date.today().isoformat()
    val = lambda r: r["imponibile"] if r["imponibile"] is not None else r["importo"]
    ricavi = [r for r in righe if r["tipo"] == "entrata"]
    costi = [r for r in righe if r["tipo"] == "uscita" and r["natura"] != "escluso"]
    k = {
        "ricavi_netto": sum(val(r) for r in ricavi),
        "ricavi_lordo": sum(r["importo"] for r in ricavi),
        "costi": sum(val(r) for r in costi),
        "costi_diretti": sum(val(r) for r in costi if r["natura"] == "diretto"),
        "costi_indiretti": sum(val(r) for r in costi if r["natura"] == "indiretto"),
        "crediti": sum(r["importo"] for r in ricavi if not r["pagato"]),
        "debiti": sum(r["importo"] for r in righe if r["tipo"] == "uscita" and not r["pagato"]),
        "crediti_scaduti": sum(r["importo"] for r in ricavi if not r["pagato"] and r["data"] < oggi),
        "debiti_scaduti": sum(r["importo"] for r in righe if r["tipo"] == "uscita" and not r["pagato"]
                              and r["data"] < oggi),
        "n_voci": len(righe),
    }
    k["margine"] = k["ricavi_netto"] - k["costi"]
    k["margine_pct"] = k["margine"] / k["ricavi_netto"] * 100 if k["ricavi_netto"] else None
    # andamento per mese
    mesi: dict[str, dict] = {}
    d = date.fromisoformat(dal).replace(day=1)
    fine = date.fromisoformat(al)
    while d <= fine and len(mesi) < 36:
        mesi[d.isoformat()[:7]] = {"mese": d.isoformat()[:7], "ricavi": 0.0, "costi": 0.0}
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    for r in ricavi:
        if r["data"][:7] in mesi:
            mesi[r["data"][:7]]["ricavi"] += val(r)
    for r in costi:
        if r["data"][:7] in mesi:
            mesi[r["data"][:7]]["costi"] += val(r)
    # costi per gruppo di categoria (dove vanno i soldi)
    per_cat: dict[str, float] = {}
    for r in costi:
        per_cat[r["gruppo"]] = per_cat.get(r["gruppo"], 0) + val(r)
    return {"kpi": k, "mesi": list(mesi.values()),
            "costi_per_gruppo": sorted(per_cat.items(), key=lambda kv: -kv[1])}


def margini_per_gruppo(conn, dal: str, al: str, **filtri) -> dict:
    """Ricavi, costi diretti, margine di contribuzione per gruppo; costi indiretti a parte.
    Valori al netto dell'IVA (imponibile)."""
    righe = movimenti(conn, dal, al, **filtri)
    elenco = {g["id"]: g for g in gruppi(conn, solo_attivi=False)}
    out: dict[object, dict] = {}

    def voce(chiave, nome, generale=False):
        return out.setdefault(chiave, {"id": chiave, "nome": nome, "generale": generale, "ricavi": 0.0,
                                       "diretti": 0.0, "indiretti": 0.0, "sotto": {}})

    for r in righe:
        if r["natura"] == "escluso":
            continue
        val = r["imponibile"] if r["imponibile"] is not None else r["importo"]
        gid = r["gruppo_principale_id"]
        if gid:
            g = elenco.get(gid)
            v = voce(gid, g["nome"] if g else "?", bool(g and g["generale"]))
        elif r["natura"] == "indiretto":
            gen = next((x for x in elenco.values() if x["generale"] and x["padre_id"] is None), None)
            v = voce(gen["id"], gen["nome"], True) if gen else voce(0, "Costi generali", True)
        else:
            v = voce(-1, "Da assegnare")
        campo = {"ricavo": "ricavi", "diretto": "diretti", "indiretto": "indiretti"}[r["natura"]]
        v[campo] += val
        if r["gruppo_padre_id"]:
            s = v["sotto"].setdefault(r["gruppo_lavoro_nome"], {"ricavi": 0.0, "diretti": 0.0, "indiretti": 0.0})
            s[campo] += val
    gruppi_out = sorted(out.values(), key=lambda x: (x["generale"], x["id"] == -1,
                                                     elenco.get(x["id"], {}).get("ordine", 99)))
    for v in gruppi_out:
        v["margine"] = v["ricavi"] - v["diretti"]
        v["margine_pct"] = (v["margine"] / v["ricavi"] * 100) if v["ricavi"] else None
        v["sotto"] = sorted(v["sotto"].items())
    tot = {k: sum(v[k] for v in gruppi_out) for k in ("ricavi", "diretti", "indiretti")}
    tot["contribuzione"] = tot["ricavi"] - tot["diretti"]
    tot["margine"] = tot["contribuzione"] - tot["indiretti"]
    tot["margine_pct"] = (tot["margine"] / tot["ricavi"] * 100) if tot["ricavi"] else None
    return {"gruppi": gruppi_out, "totali": tot}


def scaduti(conn) -> list[sqlite3.Row]:
    """Voci non pagate o non incassate con data gia' passata, dalla piu' vecchia."""
    return conn.execute(SELECT_MOVIMENTI + " WHERE m.pagato = 0 AND m.data < date('now','localtime') "
                        "ORDER BY m.data, m.id").fetchall()


def assegna_gruppo(conn, movimento_id: int, gruppo_id: int | None) -> None:
    """Assegna il gruppo di lavoro: se la voce viene da una fattura lo si mette sulla fattura,
    cosi' vale per tutte le sue scadenze."""
    m = conn.execute("SELECT fattura_id FROM movimenti_bilancio WHERE id = ?", (movimento_id,)).fetchone()
    if m is None:
        return
    if m["fattura_id"]:
        conn.execute("UPDATE fatture SET gruppo_lavoro_id = ? WHERE id = ?", (gruppo_id, m["fattura_id"]))
        conn.execute("UPDATE movimenti_bilancio SET gruppo_lavoro_id = NULL WHERE fattura_id = ?", (m["fattura_id"],))
    else:
        conn.execute("UPDATE movimenti_bilancio SET gruppo_lavoro_id = ? WHERE id = ?", (gruppo_id, movimento_id))
    conn.commit()


def da_assegnare(conn, dal: str | None = None, al: str | None = None) -> list[dict]:
    """Ricavi e costi diretti senza gruppo di lavoro, una riga per fattura (tutte le sue scadenze)
    o per voce manuale, con il gruppo consigliato in base alla stessa controparte."""
    righe = movimenti(conn, dal or "0000-01-01", al or "9999-12-31", gruppo_id=-1)
    consigli = {}
    for r in conn.execute(
            f"SELECT LOWER(TRIM(COALESCE(fa.controparte, m.controparte))) AS chi, {GRUPPO_EFFETTIVO} AS gid, "
            "COUNT(*) AS n FROM movimenti_bilancio m LEFT JOIN fatture fa ON fa.id = m.fattura_id "
            "LEFT JOIN voci_ricorrenti vr ON vr.id = m.ricorrente_id LEFT JOIN commesse co ON co.id = m.commessa_id "
            f"WHERE {GRUPPO_EFFETTIVO} IS NOT NULL AND COALESCE(fa.controparte, m.controparte, '') <> '' "
            "GROUP BY chi, gid ORDER BY n DESC"):
        consigli.setdefault(r["chi"], r["gid"])
    nomi = {g["id"]: g["nome"] for g in gruppi(conn, solo_attivi=False)}
    out: dict[str, dict] = {}
    for r in righe:
        chiave = f"f{r['fattura_id']}" if r["fattura_id"] else f"m{r['id']}"
        v = out.get(chiave)
        if v is None:
            chi = r["controparte"] or ""
            if r["fattura_id"]:
                fa = conn.execute("SELECT controparte FROM fatture WHERE id = ?", (r["fattura_id"],)).fetchone()
                chi = (fa["controparte"] if fa else None) or chi
            gid = consigli.get(chi.strip().lower()) if chi else None
            v = out[chiave] = {
                "chiave": chiave, "data": r["fattura_data"] or r["data"], "tipo": r["tipo"],
                "descrizione": (f"Fattura {r['fattura_numero']}" if r["fattura_id"] else r["descrizione"]),
                "controparte": chi, "categoria": r["categoria"], "natura": r["natura"], "origine": r["origine"],
                "fattura_id": r["fattura_id"], "mov_id": r["id"], "importo": 0.0, "imponibile": 0.0, "voci": 0,
                "consigliato": gid, "consigliato_nome": nomi.get(gid)}
        v["importo"] += r["importo"]
        v["imponibile"] += r["imponibile"] if r["imponibile"] is not None else r["importo"]
        v["voci"] += 1
    return sorted(out.values(), key=lambda x: (x["data"] or "", x["chiave"]))


def assegna_gruppo_multiplo(conn, assegnazioni: dict[str, int]) -> int:
    """{'f12': gruppo, 'm40': gruppo}: f = fattura (vale per tutte le sue scadenze), m = voce."""
    n = 0
    for chiave, gid in assegnazioni.items():
        if not gid:
            continue
        num = int(chiave[1:])
        if chiave[0] == "f":
            conn.execute("UPDATE fatture SET gruppo_lavoro_id = ? WHERE id = ?", (gid, num))
            conn.execute("UPDATE movimenti_bilancio SET gruppo_lavoro_id = NULL WHERE fattura_id = ?", (num,))
        else:
            conn.execute("UPDATE movimenti_bilancio SET gruppo_lavoro_id = ? WHERE id = ?", (gid, num))
        n += 1
    conn.commit()
    return n


# ================================================================ niente doppioni

def _stesso_soggetto(a: str | None, b: str | None) -> bool:
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    if not a or not b:
        return True          # se manca il nome basta l'importo
    return a in b or b in a or a.split()[0] == b.split()[0]


def simili_per_fattura(conn, tipo_mov: str, controparte: str | None, scadenze: list[dict],
                       totale: float | None, data_fattura: str, escludi_fattura: int | None = None) -> list[dict]:
    """Voci inserite a mano (o ricorrenti) che sembrano la stessa spesa della fattura:
    stesso tipo, stesso importo di una scadenza o del totale, date vicine (45 giorni)."""
    importi = {round(s["importo"], 2) for s in scadenze if s.get("importo") is not None}
    if totale is not None:
        importi.add(round(totale, 2))
    if not importi or not data_fattura:
        return []
    d = date.fromisoformat(data_fattura)
    date_rif = [d] + [date.fromisoformat(s["data"]) for s in scadenze if s.get("data")]
    dal = (min(date_rif) - timedelta(days=45)).isoformat()
    al = (max(date_rif) + timedelta(days=45)).isoformat()
    out = []
    for r in conn.execute(
            "SELECT m.*, c.nome AS categoria FROM movimenti_bilancio m JOIN categorie_bilancio c "
            "ON c.id = m.categoria_id WHERE m.tipo = ? AND m.fattura_id IS NULL AND m.data BETWEEN ? AND ? "
            "AND NOT EXISTS (SELECT 1 FROM buste_paga bp WHERE m.id IN (bp.mov_netto_id, bp.mov_inps_id, "
            "bp.mov_irpef_id))", (tipo_mov, dal, al)):
        if round(r["importo"], 2) in importi and _stesso_soggetto(r["controparte"], controparte):
            out.append(dict(r))
    return out


def simili_manuale(conn, tipo_mov: str, importo: float, data_mov: str,
                   controparte: str | None) -> list[dict]:
    """Prima di aggiungere una voce a mano: c'e' gia' una fattura o una voce uguale?"""
    d = date.fromisoformat(data_mov)
    righe = conn.execute(
        SELECT_MOVIMENTI + " WHERE m.tipo = ? AND abs(m.importo - ?) < 0.005 AND m.data BETWEEN ? AND ?",
        (tipo_mov, importo, (d - timedelta(days=45)).isoformat(), (d + timedelta(days=45)).isoformat())
    ).fetchall()
    return [dict(r) for r in righe if _stesso_soggetto(r["controparte"], controparte)]
