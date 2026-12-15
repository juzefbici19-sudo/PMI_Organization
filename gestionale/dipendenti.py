"""Modulo dipendenti: anagrafica, buste paga mensili, TFR, ore sulle commesse.

Il cedolino lo prepara il consulente del lavoro: qui si registrano i suoi valori
(lordo, netto, contributi). Le percentuali in anagrafica servono solo a
precompilare una stima, da correggere con la busta paga vera.

Ogni busta registrata crea nel Bilancio, come "da pagare":
- lo stipendio netto (giorno di pagamento del mese successivo)
- l'F24 contributi INPS (dipendente + ditta) e l'F24 ritenute IRPEF (il 16 del mese successivo)
Il TFR e l'INAIL sono costi che maturano ogni mese ma si pagano dopo
(TFR alla fine del rapporto, INAIL con l'autoliquidazione annuale).
"""
from __future__ import annotations

import calendar
from datetime import date

from . import bilancio as b

TFR_DIVISORE = 13.5
MESI = ["", "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre"]


def _r(x: float) -> float:
    return round(x + 1e-9, 2)


def dipendenti(conn, solo_attivi: bool = False):
    sql = "SELECT * FROM dipendenti " + ("WHERE attivo = 1 " if solo_attivi else "")
    return conn.execute(sql + "ORDER BY attivo DESC, nome").fetchall()


def dipendente(conn, did: int):
    r = conn.execute("SELECT * FROM dipendenti WHERE id = ?", (did,)).fetchone()
    if r is None:
        raise KeyError(did)
    return r


CAMPI = ("nome", "mansione", "tipo_contratto", "data_assunzione", "data_cessazione",
         "ore_settimanali", "lordo_mensile", "netto_mensile", "mensilita", "inps_dip_pct",
         "inps_ditta_pct", "inail_pct", "giorno_pagamento", "attivo", "note")


def salva_dipendente(conn, dati: dict, did: int | None = None) -> int:
    valori = {k: dati.get(k) for k in CAMPI if k in dati}
    if did is None:
        cols = ", ".join(valori)
        did = conn.execute(f"INSERT INTO dipendenti ({cols}) VALUES ({', '.join('?' * len(valori))})",
                           list(valori.values())).lastrowid
    else:
        sets = ", ".join(f"{k} = ?" for k in valori)
        conn.execute(f"UPDATE dipendenti SET {sets} WHERE id = ?", [*valori.values(), did])
    conn.commit()
    return did


def mensilita_nel_mese(d, mese: int) -> int:
    """Quante mensilita' si pagano nel mese: 2 a dicembre (13a), 2 a giugno se 14 mensilita'."""
    if mese == 12 and d["mensilita"] >= 13:
        return 2
    if mese == 6 and d["mensilita"] >= 14:
        return 2
    return 1


def proposta_busta(conn, did: int, anno: int, mese: int) -> dict:
    """Valori stimati dall'anagrafica (da correggere con il cedolino)."""
    d = dipendente(conn, did)
    k = mensilita_nel_mese(d, mese)
    lordo = d["lordo_mensile"] * k
    netto = d["netto_mensile"] * k
    inps_dip = lordo * d["inps_dip_pct"] / 100
    return {
        "lordo": _r(lordo), "netto": _r(netto), "inps_dip": _r(inps_dip),
        "inps_ditta": _r(lordo * d["inps_ditta_pct"] / 100),
        "irpef": _r(max(lordo - inps_dip - netto, 0)),
        "inail": _r(d["lordo_mensile"] * d["inail_pct"] / 100),
        # il TFR matura sulla retribuzione annua (incluse 13a/14a): quota mensile = annua / 12
        "tfr": _r(d["lordo_mensile"] * d["mensilita"] / TFR_DIVISORE / 12),
        "ore_lavorate": _r(d["ore_settimanali"] * 52 / 12),
    }


def busta(conn, did: int, anno: int, mese: int):
    return conn.execute("SELECT * FROM buste_paga WHERE dipendente_id = ? AND anno = ? AND mese = ?",
                        (did, anno, mese)).fetchone()


def buste(conn, did: int | None = None, anno: int | None = None, mese: int | None = None):
    sql = ("SELECT bp.*, d.nome FROM buste_paga bp JOIN dipendenti d ON d.id = bp.dipendente_id "
           "WHERE 1=1 ")
    par: list = []
    for campo, v in (("bp.dipendente_id", did), ("bp.anno", anno), ("bp.mese", mese)):
        if v:
            sql += f"AND {campo} = ? "
            par.append(v)
    return conn.execute(sql + "ORDER BY bp.anno DESC, bp.mese DESC, d.nome", par).fetchall()


def costo_azienda(bp) -> float:
    return _r(bp["lordo"] + bp["inps_ditta"] + bp["inail"] + bp["tfr"])


def _mese_dopo(anno: int, mese: int, giorno: int) -> str:
    a, m = (anno + 1, 1) if mese == 12 else (anno, mese + 1)
    return date(a, m, min(giorno, calendar.monthrange(a, m)[1])).isoformat()


def registra_busta(conn, did: int, anno: int, mese: int, valori: dict | None = None) -> int:
    """Salva (o aggiorna) la busta del mese e le uscite collegate nel Bilancio."""
    d = dipendente(conn, did)
    v = {**proposta_busta(conn, did, anno, mese), **(valori or {})}
    v = {k: float(x) for k, x in v.items() if x is not None and x != ""}
    pref = b.ESEMPIO + " " if d["nome"].startswith(b.ESEMPIO) else ""
    nome = d["nome"].removeprefix(b.ESEMPIO).strip()
    periodo = f"{mese:02d}/{anno}"
    uscite = {
        "mov_netto_id": (b._cat_id(conn, "Stipendi", "uscita", "Personale"),
                         f"{pref}Stipendio netto {periodo} {nome}", v["netto"],
                         _mese_dopo(anno, mese, d["giorno_pagamento"])),
        "mov_inps_id": (b._cat_id(conn, "Contributi INPS / INAIL", "uscita", "Personale"),
                        f"{pref}F24 contributi INPS {periodo} {nome}", v["inps_dip"] + v["inps_ditta"],
                        _mese_dopo(anno, mese, 16)),
        "mov_irpef_id": (b._cat_id(conn, "Imposte (F24)", "uscita", "Imposte e tasse"),
                         f"{pref}F24 ritenute IRPEF {periodo} {nome}", v["irpef"],
                         _mese_dopo(anno, mese, 16)),
    }
    esistente = busta(conn, did, anno, mese)
    campi = ("lordo", "netto", "inps_dip", "inps_ditta", "irpef", "inail", "tfr", "ore_lavorate")
    if esistente is None:
        bid = conn.execute(
            f"INSERT INTO buste_paga (dipendente_id, anno, mese, {', '.join(campi)}) "
            f"VALUES (?,?,?,{', '.join('?' * len(campi))})",
            (did, anno, mese, *[v.get(c) for c in campi])).lastrowid
        esistente = conn.execute("SELECT * FROM buste_paga WHERE id = ?", (bid,)).fetchone()
    else:
        conn.execute(f"UPDATE buste_paga SET {', '.join(c + ' = ?' for c in campi)} WHERE id = ?",
                     (*[v.get(c) for c in campi], esistente["id"]))
    for col, (cat_id, descr, importo, scad) in uscite.items():
        mid = esistente[col]
        mov = conn.execute("SELECT * FROM movimenti_bilancio WHERE id = ?", (mid,)).fetchone() \
            if mid else None
        if mov is None:
            if importo <= 0:
                continue
            mid = conn.execute(
                "INSERT INTO movimenti_bilancio (data, tipo, categoria_id, descrizione, importo, "
                "controparte) VALUES (?,?,?,?,?,?)",
                (scad, "uscita", cat_id, descr, _r(importo),
                 nome if col == "mov_netto_id" else "Erario / INPS")).lastrowid
            conn.execute(f"UPDATE buste_paga SET {col} = ? WHERE id = ?", (mid, esistente["id"]))
        else:
            conn.execute("UPDATE movimenti_bilancio SET importo = ?, descrizione = ? WHERE id = ?",
                         (_r(importo), descr, mid))
    conn.commit()
    return esistente["id"]


def prepara_mese(conn, anno: int, mese: int) -> int:
    """Crea la busta stimata per ogni dipendente attivo che non ce l'ha ancora."""
    n = 0
    primo = date(anno, mese, 1).isoformat()
    for d in dipendenti(conn, solo_attivi=True):
        if d["data_assunzione"] and d["data_assunzione"][:7] > primo[:7]:
            continue
        if d["data_cessazione"] and d["data_cessazione"][:7] < primo[:7]:
            continue
        if busta(conn, d["id"], anno, mese) is None:
            registra_busta(conn, d["id"], anno, mese)
            n += 1
    return n


def elimina_busta(conn, bid: int) -> None:
    bp = conn.execute("SELECT * FROM buste_paga WHERE id = ?", (bid,)).fetchone()
    if bp:
        for col in ("mov_netto_id", "mov_inps_id", "mov_irpef_id"):
            if bp[col]:
                conn.execute("DELETE FROM movimenti_bilancio WHERE id = ? AND pagato = 0", (bp[col],))
        conn.execute("DELETE FROM buste_paga WHERE id = ?", (bid,))
        conn.commit()


def tfr_maturato(conn, did: int) -> float:
    return conn.execute("SELECT COALESCE(SUM(tfr), 0) FROM buste_paga WHERE dipendente_id = ?",
                        (did,)).fetchone()[0]


def costo_orario(conn, did: int) -> float:
    """Costo azienda medio per ora, dalle ultime 12 buste (o dall'anagrafica)."""
    righe = conn.execute(
        "SELECT * FROM buste_paga WHERE dipendente_id = ? ORDER BY anno DESC, mese DESC LIMIT 12",
        (did,)).fetchall()
    if righe:
        ore = sum(r["ore_lavorate"] or 0 for r in righe)
        if ore:
            return _r(sum(costo_azienda(r) for r in righe) / ore)
    d = dipendente(conn, did)
    p = proposta_busta(conn, did, date.today().year, 1)
    annuo = d["lordo_mensile"] * d["mensilita"] * (1 + d["inps_ditta_pct"] / 100) \
        + p["inail"] * 12 + p["tfr"] * 12
    ore = d["ore_settimanali"] * 52
    return _r(annuo / ore) if ore else 0.0


# ----------------------------------------------------------------- ore commesse

def registra_ore(conn, did: int, commessa_id: int, data: str, ore: float, descrizione: str = "") -> int:
    oid = conn.execute(
        "INSERT INTO ore_commesse (dipendente_id, commessa_id, data, ore, descrizione) VALUES (?,?,?,?,?)",
        (did, commessa_id, data, ore, descrizione)).lastrowid
    conn.commit()
    return oid


def elimina_ore(conn, oid: int) -> None:
    conn.execute("DELETE FROM ore_commesse WHERE id = ?", (oid,))
    conn.commit()


def ore(conn, did: int | None = None, commessa_id: int | None = None):
    sql = ("SELECT o.*, d.nome, c.numero AS commessa FROM ore_commesse o "
           "JOIN dipendenti d ON d.id = o.dipendente_id JOIN commesse c ON c.id = o.commessa_id WHERE 1=1 ")
    par: list = []
    if did:
        sql += "AND o.dipendente_id = ? "
        par.append(did)
    if commessa_id:
        sql += "AND o.commessa_id = ? "
        par.append(commessa_id)
    return conn.execute(sql + "ORDER BY o.data DESC, o.id DESC", par).fetchall()


def manodopera_commessa(conn, commessa_id: int) -> list[dict]:
    out = []
    for r in conn.execute(
            "SELECT dipendente_id, d.nome, SUM(ore) AS ore FROM ore_commesse o "
            "JOIN dipendenti d ON d.id = o.dipendente_id WHERE commessa_id = ? GROUP BY dipendente_id",
            (commessa_id,)).fetchall():
        co = costo_orario(conn, r["dipendente_id"])
        out.append({"nome": r["nome"], "ore": r["ore"], "costo_orario": co, "costo": _r(r["ore"] * co)})
    return out


# ------------------------------------------------------------------- esempi

def carica_esempi(conn) -> int:
    elimina_esempi(conn)
    oggi = date.today()
    anno = oggi.year
    e1 = salva_dipendente(conn, {
        "nome": f"{b.ESEMPIO} Mario Rossi", "mansione": "Operaio posatore",
        "tipo_contratto": "Tempo indeterminato", "data_assunzione": f"{anno - 3}-03-01",
        "lordo_mensile": 2100, "netto_mensile": 1580, "mensilita": 13})
    e2 = salva_dipendente(conn, {
        "nome": f"{b.ESEMPIO} Luca Bianchi", "mansione": "Apprendista serramentista",
        "tipo_contratto": "Apprendistato", "data_assunzione": f"{anno}-02-01",
        "lordo_mensile": 1500, "netto_mensile": 1250, "mensilita": 13, "inps_ditta_pct": 11.61})
    n = 0
    for m in range(1, oggi.month):     # mesi chiusi: buste registrate e pagate (solo esempi)
        for did in (e1, e2):
            assunto = dipendente(conn, did)["data_assunzione"]
            if assunto[:7] <= f"{anno}-{m:02d}":
                registra_busta(conn, did, anno, m)
                n += 1
    conn.execute(
        "UPDATE movimenti_bilancio SET pagato = 1, data_pagamento = data "
        "WHERE descrizione LIKE ? AND data < ?", (b.ESEMPIO + "%", oggi.isoformat()))
    conn.commit()
    commessa = conn.execute("SELECT id FROM commesse ORDER BY id LIMIT 1").fetchone()
    if commessa:
        for g, (did, h, t) in enumerate([(e1, 8, "Taglio e assemblaggio"), (e2, 8, "Assemblaggio"),
                                         (e1, 6, "Posa in opera"), (e2, 6, "Posa in opera")]):
            registra_ore(conn, did, commessa["id"], date(anno, max(oggi.month - 1, 1), 10 + g).isoformat(),
                         h, f"{b.ESEMPIO} {t}")
    return n


def elimina_esempi(conn) -> None:
    ids = [r["id"] for r in conn.execute("SELECT id FROM dipendenti WHERE nome LIKE ?",
                                         (b.ESEMPIO + "%",)).fetchall()]
    for did in ids:
        for bp in conn.execute("SELECT * FROM buste_paga WHERE dipendente_id = ?", (did,)).fetchall():
            for col in ("mov_netto_id", "mov_inps_id", "mov_irpef_id"):
                if bp[col]:
                    conn.execute("DELETE FROM movimenti_bilancio WHERE id = ?", (bp[col],))
        conn.execute("DELETE FROM buste_paga WHERE dipendente_id = ?", (did,))
        conn.execute("DELETE FROM ore_commesse WHERE dipendente_id = ?", (did,))
        conn.execute("DELETE FROM dipendenti WHERE id = ?", (did,))
    conn.commit()
