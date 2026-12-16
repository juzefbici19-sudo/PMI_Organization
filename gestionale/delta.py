"""Ripristino di un database tenendo le modifiche fatte dopo (il "delta").

Quando si carica un file (.db o .zip) o si torna a una copia di sicurezza, si confronta il
database attuale con quello del file riga per riga, grazie a uid e modificato_il (vedi sincro):

- nuovo:      la riga c'e' adesso ma non nel file (e il file non dice di averla eliminata);
- modificato: la riga c'e' in tutti e due, e' diversa e la versione attuale e' piu' recente;
- eliminato:  la riga e' nel file ma qui e' stata eliminata dopo.

L'utente sceglie cosa tenere; tutto il resto viene dal file. Le righe "figlie" (righe di
fattura, scadenze, righe di preventivo...) seguono la loro testata, e una riga tenuta porta con se'
quelle a cui si riferisce (es. una fattura tenuta porta il fornitore nuovo).
Il calcolo lavora su una copia del file: il database attuale cambia solo con ripristina().
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

from . import storico as st

SALTA = {"eliminazioni", "storico", "sqlite_sequence", "annullabili"}
IGNORA = {"uid", "modificato_il"}
# righe che seguono la loro testata: tabella -> (tabella della testata, colonna)
FIGLIE = {
    "righe_fattura": ("fatture", "fattura_id"), "scadenze_fattura": ("fatture", "fattura_id"),
    "fatture_collegate": ("fatture", "fattura_id"), "righe_preventivo": ("preventivi", "preventivo_id"),
    "righe_distinta": ("distinte", "distinta_id"), "commesse_stati": ("commesse", "commessa_id"),
    "ubicazioni": ("magazzini", "magazzino_id"), "posizioni": ("preventivi", "preventivo_id"),
    "righe_schema": ("schemi", "schema_id"), "righe_kit": ("kit", "kit_id"),
    "serie_varianti": ("serie", "serie_id"), "cataloghi_fornitori": ("cataloghi", "catalogo_id"),
    "documenti_catalogo": ("cataloghi", "catalogo_id"), "pagine_catalogo": ("documenti_catalogo", "documento_id"),
    "immagini_catalogo": ("documenti_catalogo", "documento_id"),
}
# tabelle tecniche: si tengono solo se servono a una riga tenuta
TECNICHE = {"caricamenti"}
# riferimenti senza FOREIGN KEY dichiarata
RIFERIMENTI_EXTRA = {
    "fatture_collegate": {"fattura_id": "fatture", "collegata_id": "fatture"},
    "movimenti_bilancio": {"fattura_id": "fatture"},
    "scadenze_fattura": {"movimento_id": "movimenti_bilancio"},
    "buste_paga": {"mov_netto_id": "movimenti_bilancio", "mov_inps_id": "movimenti_bilancio",
                   "mov_irpef_id": "movimenti_bilancio"},
}
GRUPPI = [
    ("Commesse", ["commesse", "distinte", "ore_commesse"]),
    ("Preventivi", ["preventivi"]),
    ("Fatture", ["fatture"]),
    ("Bilancio", ["movimenti_bilancio", "voci_ricorrenti", "categorie_bilancio", "gruppi_lavoro"]),
    ("Magazzino", ["movimenti", "magazzini", "spezzoni"]),
    ("Cataloghi", ["cataloghi", "serie", "schemi", "vetri", "kit", "colori", "tipologie"]),
    ("Articoli e prezzi", ["articoli", "prezzi"]),
    ("Fornitori e clienti", ["fornitori", "clienti"]),
    ("Dipendenti", ["dipendenti", "buste_paga"]),
    ("Impostazioni", ["impostazioni", "aliquote_iva"]),
]
ETICHETTE = {**{t: v for t, v in st.TABELLE.items()},
             "distinte": ("Distinta", ["nome_file", "commessa_id"]),
             "prezzi": ("Prezzo", ["articolo_id", "prezzo"])}


def _tabelle(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            if r[0] not in SALTA and not r[0].startswith("sqlite_")]


def _colonne(conn, t) -> list[str]:
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]


def riferimenti(conn, t) -> dict[str, str]:
    """colonna -> tabella a cui si riferisce."""
    rif = {r[3]: r[2] for r in conn.execute(f'PRAGMA foreign_key_list("{t}")')}
    rif.update(RIFERIMENTI_EXTRA.get(t, {}))
    return rif


def _righe(conn, t, cols) -> dict[str, dict]:
    sel = ", ".join(f'"{c}"' for c in cols)
    return {r["uid"]: r for r in (dict(zip(cols, x)) for x in conn.execute(f'SELECT {sel} FROM "{t}"'))
            if r["uid"]}


def _eliminati(conn) -> dict[tuple[str, str], str]:
    return {(r[0], r[1]): r[2] for r in conn.execute("SELECT tabella, uid, MAX(il) FROM eliminazioni GROUP BY tabella, uid")}


def _uguali(a: dict, b: dict) -> bool:
    return all(a.get(k) == b.get(k) for k in a if k not in IGNORA and k != "id")


def _contenuto(r: dict) -> tuple:
    return tuple((k, v) for k, v in r.items() if k not in IGNORA and k != "id")


def _norm_ts(v: str | None) -> str:
    return (v or "").replace(" ", "T").rstrip("Z")


def _chiavi_uniche(conn, t) -> list[list[str]]:
    """Le colonne UNIQUE della tabella (oltre a uid): es. codice dell'articolo, nome del fornitore."""
    out = []
    for idx in conn.execute(f'PRAGMA index_list("{t}")').fetchall():
        if idx[2] and not idx[1].startswith("ux_"):
            cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{idx[1]}")')]
            if cols and "uid" not in cols:
                out.append(cols)
    return out


def _modifiche(adesso, file) -> tuple[list[dict], dict]:
    """Le righe diverse, una per (tabella, uid), e i dati che servono ad applicarle.
    Una riga con uid diverso ma stessa chiave unica (stesso codice, nome...) e' la stessa riga:
    succede con un database creato su un altro PC (categorie predefinite, magazzino SEDE...)."""
    righe_a, righe_f, alias, out = {}, {}, {}, []
    el_a, el_f = _eliminati(adesso), _eliminati(file)
    tab_f = set(_tabelle(file))
    for t in _tabelle(adesso):
        if t not in tab_f:
            continue
        cols = [c for c in _colonne(adesso, t) if c in set(_colonne(file, t))]
        if "uid" not in cols:
            continue
        a, f = _righe(adesso, t, cols), _righe(file, t, cols)
        righe_a[t], righe_f[t] = a, f
        chiavi = [k for k in _chiavi_uniche(adesso, t) if all(c in cols for c in k)]
        per_chiave = [{tuple(r[c] for c in k): uid for uid, r in f.items()} for k in chiavi]
        per_contenuto = {_contenuto(r): uid for uid, r in f.items() if uid not in a}
        al = alias.setdefault(t, {})
        for uid, r in a.items():
            fu = uid if uid in f else next((pk.get(tuple(r[c] for c in k)) for k, pk in zip(chiavi, per_chiave)
                                            if pk.get(tuple(r[c] for c in k)) and pk.get(tuple(r[c] for c in k)) not in a), None)
            if fu is None:     # stesso contenuto (es. aliquote predefinite create su un altro PC)
                fu = per_contenuto.get(_contenuto(r))
                if fu in a:
                    fu = None
            if fu is None:
                if (t, uid) not in el_f:
                    out.append({"tabella": t, "uid": uid, "azione": "nuovo", "ora": r, "file": None})
                continue
            if fu != uid:
                al[uid] = fu
            if not _uguali(r, f[fu]) and _norm_ts(r.get("modificato_il")) > _norm_ts(f[fu].get("modificato_il")):
                out.append({"tabella": t, "uid": uid, "azione": "modificato", "ora": r, "file": f[fu]})
        abbinati = set(al.values())
        for uid, r in f.items():
            if uid not in a and uid not in abbinati and (t, uid) in el_a \
                    and _norm_ts(el_a[(t, uid)]) > _norm_ts(r.get("modificato_il")):
                out.append({"tabella": t, "uid": uid, "azione": "eliminato", "ora": None, "file": r})
    return out, {"a": righe_a, "f": righe_f, "alias": alias}


def _per_id(righe: dict[str, dict]) -> dict[int, dict]:
    return {r["id"]: r for r in righe.values() if "id" in r}


def _testata(m: dict, dati: dict) -> tuple[str, str] | None:
    """(tabella, uid) della testata a cui appartiene una riga figlia."""
    if m["tabella"] not in FIGLIE:
        return None
    pt, col = FIGLIE[m["tabella"]]
    lato, riga = ("f", m["file"]) if m["azione"] == "eliminato" else ("a", m["ora"])
    padre = _per_id(dati[lato].get(pt, {})).get(riga.get(col))
    if padre is None and lato == "f":
        return None
    if padre is None:      # testata eliminata qui: la cerco nel file
        padre = _per_id(dati["f"].get(pt, {})).get(riga.get(col))
    return (pt, padre["uid"]) if padre else None


def _etichetta(t: str, r: dict) -> str:
    nome, campi = ETICHETTE.get(t, (t.replace("_", " ").capitalize(), []))
    valori = [st._valore(r.get(c)) for c in campi if r.get(c) not in (None, "") and not c.endswith("_id")]
    return " · ".join([nome] + valori)


def _campi_cambiati(m: dict) -> list[tuple]:
    if m["azione"] != "modificato":
        return []
    return [(st._campo(k), st._valore(m["file"].get(k)), st._valore(v)) for k, v in m["ora"].items()
            if k not in IGNORA and k != "id" and not k.endswith("_id") and v != m["file"].get(k)]


def confronta(adesso: sqlite3.Connection, file_db: Path) -> list[dict]:
    """Le modifiche fatte qui e non presenti nel file, raggruppate per la schermata di scelta.
    [{gruppo, voci: [{chiave, azione, etichetta, campi, dettagli}]}]"""
    file = sqlite3.connect(str(file_db))
    try:
        mods, dati = _modifiche(adesso, file)
    finally:
        file.close()
    voci: dict[tuple, dict] = {}
    for m in mods:
        t = m["tabella"]
        if t in TECNICHE:
            continue
        chiave = _testata(m, dati) if t in FIGLIE else (t, m["uid"])
        if chiave is None:
            continue
        v = voci.get(chiave)
        if v is None:
            pt, puid = chiave
            padre = dati["a"].get(pt, {}).get(puid) or dati["f"].get(pt, {}).get(puid) or {}
            v = voci[chiave] = {"chiave": f"{pt}:{puid}", "tabella": pt, "azione": "modificato",
                                "etichetta": _etichetta(pt, padre), "campi": [], "dettagli": 0,
                                "il": padre.get("modificato_il") or ""}
        if t == chiave[0] and m["uid"] == chiave[1]:
            v["azione"] = m["azione"]
            v["campi"] = _campi_cambiati(m)
        else:
            v["dettagli"] += 1
    gruppi, usate = [], set()
    for nome, tabelle in GRUPPI + [("Altro", None)]:
        lista = [v for v in voci.values() if (tabelle is None and v["tabella"] not in usate)
                 or (tabelle and v["tabella"] in tabelle)]
        usate.update(tabelle or [])
        if lista:
            gruppi.append({"gruppo": nome, "voci": sorted(lista, key=lambda v: v["il"], reverse=True)})
    return gruppi


def unisci(adesso: sqlite3.Connection, file_db: Path, tieni: set[str], destinazione: Path) -> dict:
    """Crea in 'destinazione' il database del file con in piu' le modifiche scelte (chiavi "tabella:uid").
    Restituisce {"tenute": n, "aggiunte_per_dipendenza": n, "saltate": [etichette]}."""
    shutil.copyfile(file_db, destinazione)
    out = sqlite3.connect(str(destinazione))
    try:
        mods, dati = _modifiche(adesso, out)
        per_chiave = {(m["tabella"], m["uid"]): m for m in mods}
        scelte = {tuple(k.split(":", 1)) for k in tieni}
        tenute = set()
        for m in mods:
            k = (m["tabella"], m["uid"])
            if m["tabella"] in TECNICHE:
                continue
            capo = _testata(m, dati) if m["tabella"] in FIGLIE else k
            if capo in scelte:
                tenute.add(k)
        # le righe tenute portano con se' quelle nuove a cui si riferiscono
        id_a = {t: _per_id(r) for t, r in dati["a"].items()}
        rif = {t: riferimenti(adesso, t) for t in dati["a"]}
        aggiunte, da_vedere = 0, [per_chiave[k] for k in tenute]
        while da_vedere:
            m = da_vedere.pop()
            if m["ora"] is None:
                continue
            for col, pt in rif.get(m["tabella"], {}).items():
                padre = id_a.get(pt, {}).get(m["ora"].get(col))
                if padre:
                    k = (pt, padre["uid"])
                    if k in per_chiave and k not in tenute and per_chiave[k]["azione"] != "eliminato":
                        tenute.add(k)
                        aggiunte += 1 if pt not in TECNICHE else 0
                        da_vedere.append(per_chiave[k])
                        # una testata portata dentro porta anche le sue righe
                        for m2 in mods:
                            if m2["tabella"] in FIGLIE and _testata(m2, dati) == k and (m2["tabella"], m2["uid"]) not in tenute:
                                tenute.add((m2["tabella"], m2["uid"]))
                                da_vedere.append(m2)
        # niente trigger durante l'unione: si ricreano all'apertura (db.connetti)
        for (nome,) in out.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall():
            out.execute(f'DROP TRIGGER "{nome}"')
        out.execute("PRAGMA foreign_keys = OFF")
        saltate, nuove_ids = [], {}
        scelte_m = [per_chiave[k] for k in tenute]
        for m in scelte_m:
            t = m["tabella"]
            if m["azione"] == "eliminato":
                out.execute(f'DELETE FROM "{t}" WHERE uid = ?', (m["uid"],))
                out.execute("INSERT INTO eliminazioni (tabella, uid) VALUES (?, ?)", (t, m["uid"]))
            elif m["azione"] == "modificato":
                cols = [c for c in m["ora"] if c not in ("id", "uid")]
                out.execute(f'UPDATE "{t}" SET {", ".join(f"{chr(34)}{c}{chr(34)} = ?" for c in cols)} WHERE uid = ?',
                            [m["ora"][c] for c in cols] + [m["file"]["uid"]])
            else:
                riga = dict(m["ora"])
                if "id" in riga and out.execute(f'SELECT 1 FROM "{t}" WHERE id = ?', (riga["id"],)).fetchone():
                    riga.pop("id")     # id gia' usato nel file da un'altra riga: ne prende uno nuovo
                cols = list(riga)
                try:
                    cur = out.execute(f'INSERT INTO "{t}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) '
                                      f'VALUES ({", ".join("?" * len(cols))})', [riga[c] for c in cols])
                    nuove_ids[(t, m["uid"])] = cur.lastrowid
                except sqlite3.IntegrityError:
                    saltate.append(_etichetta(t, m["ora"]))
        # riferimenti: dagli id di adesso agli id del file (stesso uid)
        id_f = {t: {u: i for i, u in out.execute(f'SELECT id, uid FROM "{t}"').fetchall()}
                for t in dati["a"] if "id" in _colonne(out, t)}
        for m in scelte_m:
            if m["ora"] is None:
                continue
            t = m["tabella"]
            agg = {}
            for col, pt in rif.get(t, {}).items():
                v = m["ora"].get(col)
                padre = id_a.get(pt, {}).get(v)
                if padre is not None:
                    nuovo = id_f.get(pt, {}).get(dati["alias"].get(pt, {}).get(padre["uid"], padre["uid"]))
                    if nuovo is not None and nuovo != v:
                        agg[col] = nuovo
            if agg:
                out.execute(f'UPDATE "{t}" SET {", ".join(f"{chr(34)}{c}{chr(34)} = ?" for c in agg)} WHERE uid = ?',
                            list(agg.values()) + [(m["file"] or m["ora"])["uid"]])
        # storico delle righe tenute
        if {"storico"} <= set(r[0] for r in out.execute("SELECT name FROM sqlite_master WHERE type='table'")):
            dal = out.execute("SELECT COALESCE(MAX(il), '') FROM storico").fetchone()[0]
            for m in scelte_m:
                riga = m["ora"] or m["file"]
                vecchio_id = riga.get("id")
                nuovo_id = id_f.get(m["tabella"], {}).get(riga["uid"] if m["file"] is None else m["file"]["uid"], vecchio_id)
                for s in adesso.execute("SELECT il, tabella, riga_id, azione, prima, dopo, utente FROM storico "
                                        "WHERE tabella = ? AND riga_id = ? AND il > ?", (m["tabella"], vecchio_id, dal)):
                    out.execute("INSERT INTO storico (il, tabella, riga_id, azione, prima, dopo, utente) "
                                "VALUES (?,?,?,?,?,?,?)", (s[0], s[1], nuovo_id, s[3], s[4], s[5], s[6]))
        if out.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'annullabili'").fetchone():
            out.execute("DELETE FROM annullabili")      # i passi di annulla puntano allo storico di prima
        out.commit()
        return {"tenute": len([k for k in tenute if k[0] not in TECNICHE and k[0] not in FIGLIE]),
                "aggiunte_per_dipendenza": aggiunte, "saltate": saltate}
    finally:
        out.close()
