"""Modulo bilancio: entrate, uscite, spese fisse ricorrenti, categorie modificabili."""
from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta

# Categorie proposte all'avvio. Si possono rinominare, disattivare o aggiungere dall'app.
CATEGORIE_PROPOSTE: list[tuple[str, str, str]] = [
    # (tipo, gruppo, nome)
    ("entrata", "Ricavi", "Lavori e forniture (fatture emesse)"),
    ("entrata", "Ricavi", "Acconti da clienti"),
    ("entrata", "Ricavi", "Crediti d'imposta / cessione bonus"),
    ("entrata", "Ricavi", "Altre entrate"),
    # uscite divise come il conto economico (art. 2425 c.c.), cosi' il commercialista ritrova le stesse voci
    ("uscita", "Materiali", "Profili"),
    ("uscita", "Materiali", "Accessori e ferramenta"),
    ("uscita", "Materiali", "Vetri"),
    ("uscita", "Materiali", "Guarnizioni"),
    ("uscita", "Materiali", "Consumabili (silicone, schiume, viteria)"),
    ("uscita", "Materiali", "Attrezzatura e utensili"),
    ("uscita", "Lavorazioni esterne", "Verniciatura e lavorazioni conto terzi"),
    ("uscita", "Lavorazioni esterne", "Taglio vetri"),
    ("uscita", "Lavorazioni esterne", "Collaboratori e posatori esterni"),
    ("uscita", "Lavorazioni esterne", "Smaltimento infissi dismessi"),
    ("uscita", "Servizi", "Energia elettrica"),
    ("uscita", "Servizi", "Gas / riscaldamento"),
    ("uscita", "Servizi", "Acqua"),
    ("uscita", "Servizi", "Telefono e internet"),
    ("uscita", "Servizi", "Commercialista / consulenze"),
    ("uscita", "Servizi", "Assicurazione RC aziendale"),
    ("uscita", "Servizi", "Trasporti e spedizioni"),
    ("uscita", "Servizi", "Manutenzione macchinari"),
    ("uscita", "Servizi", "Manutenzione sede"),
    ("uscita", "Servizi", "Software e abbonamenti"),
    ("uscita", "Servizi", "Certificazioni e prove (CE, ENEA)"),
    ("uscita", "Servizi", "Pubblicita' e marketing"),
    ("uscita", "Godimento beni di terzi", "Affitto"),
    ("uscita", "Godimento beni di terzi", "Rata / leasing furgone"),
    ("uscita", "Godimento beni di terzi", "Leasing macchinari"),
    ("uscita", "Godimento beni di terzi", "Noleggi"),
    ("uscita", "Personale", "Stipendi"),
    ("uscita", "Personale", "Contributi INPS / INAIL"),
    ("uscita", "Personale", "Sicurezza (DPI, visite mediche, corsi)"),
    ("uscita", "Mezzi", "Carburante"),
    ("uscita", "Mezzi", "Assicurazione veicoli"),
    ("uscita", "Mezzi", "Bollo e revisione"),
    ("uscita", "Mezzi", "Manutenzione veicoli"),
    ("uscita", "Mezzi", "Pedaggi e parcheggi"),
    ("uscita", "Oneri finanziari", "Interessi passivi"),
    ("uscita", "Oneri finanziari", "Rate finanziamenti"),
    ("uscita", "Oneri finanziari", "Commissioni bancarie"),
    ("uscita", "Imposte e tasse", "IVA da versare"),
    ("uscita", "Imposte e tasse", "Imposte (F24)"),
    ("uscita", "Imposte e tasse", "Diritto camerale e bolli"),
    ("uscita", "Imposte e tasse", "Rifiuti (TARI)"),
    ("uscita", "Altro", "Altre uscite"),
]

# ordine delle macro-voci di spesa; le prime due sono costi diretti (del lavoro), le altre spese generali
MACRO_USCITE = ["Materiali", "Lavorazioni esterne", "Servizi", "Godimento beni di terzi", "Personale", "Mezzi",
                "Oneri finanziari", "Imposte e tasse", "Altro"]
MACRO_DIRETTE = ("Materiali", "Lavorazioni esterne")
# gruppi dei database vecchi -> macro-voce (per le categorie create dall'utente)
_GRUPPI_VECCHI = {"Materiali e produzione": "Materiali", "Utenze": "Servizi", "Spese fisse sede": "Servizi",
                  "Servizi e amministrazione": "Servizi", "Veicoli": "Mezzi", "Tasse e banca": "Imposte e tasse"}

FREQUENZE = {1: "Mensile", 2: "Bimestrale", 3: "Trimestrale", 6: "Semestrale", 12: "Annuale"}


UTENZE = ("Energia elettrica", "Acqua", "Gas / riscaldamento", "Telefono e internet")


def _aggiungi_colonna(conn, tabella: str, colonna: str, definizione: str) -> None:
    if colonna not in {r[1] for r in conn.execute(f"PRAGMA table_info({tabella})")}:
        conn.execute(f"ALTER TABLE {tabella} ADD COLUMN {colonna} {definizione}")


def inizializza(conn: sqlite3.Connection) -> None:
    """Inserisce le categorie proposte la prima volta e aggiorna i database vecchi."""
    _aggiungi_colonna(conn, "voci_ricorrenti", "variabile", "INTEGER NOT NULL DEFAULT 0")
    _aggiungi_colonna(conn, "movimenti_bilancio", "da_confermare", "INTEGER NOT NULL DEFAULT 0")
    if conn.execute("SELECT COUNT(*) FROM categorie_bilancio").fetchone()[0] == 0:
        conn.executemany("INSERT INTO categorie_bilancio (tipo, gruppo, nome) VALUES (?,?,?)",
                         CATEGORIE_PROPOSTE)
    # utenze separate dalle spese fisse (solo dove il gruppo e' ancora quello proposto)
    conn.execute(f"UPDATE categorie_bilancio SET gruppo = 'Utenze' WHERE gruppo = 'Spese fisse sede' "
                 f"AND nome IN ({','.join('?' * len(UTENZE))})", UTENZE)
    conn.commit()


def riordina_2425(conn) -> None:
    """Una volta sola: porta le categorie d'uscita nelle macro-voci del conto economico.
    Le categorie proposte vanno nella loro voce, quelle create a mano seguono il loro gruppo vecchio;
    aggiunge le categorie proposte nuove. Nomi, movimenti e fatture non cambiano."""
    if conn.execute("SELECT 1 FROM impostazioni WHERE chiave = 'categorie_2425'").fetchone():
        return
    proposte = {nome: gruppo for tipo, gruppo, nome in CATEGORIE_PROPOSTE if tipo == "uscita"}
    for r in conn.execute("SELECT id, nome, gruppo FROM categorie_bilancio WHERE tipo = 'uscita'").fetchall():
        nuovo = proposte.get(r["nome"]) if r["gruppo"] in _GRUPPI_VECCHI or r["gruppo"] in proposte.values() \
            else None
        nuovo = nuovo or _GRUPPI_VECCHI.get(r["gruppo"])
        if nuovo and nuovo != r["gruppo"]:
            conn.execute("UPDATE categorie_bilancio SET gruppo = ? WHERE id = ?", (nuovo, r["id"]))
    for nome, gruppo in proposte.items():
        if not conn.execute("SELECT 1 FROM categorie_bilancio WHERE nome = ? AND tipo = 'uscita'", (nome,)).fetchone():
            conn.execute("INSERT INTO categorie_bilancio (tipo, gruppo, nome) VALUES ('uscita',?,?)", (gruppo, nome))
    # le categorie dei costi diretti (materiali, lavorazioni) sono costi diretti
    conn.execute(f"UPDATE categorie_bilancio SET natura = 'diretto' WHERE tipo = 'uscita' AND natura = 'indiretto' "
                 f"AND gruppo IN ({','.join('?' * len(MACRO_DIRETTE))}) AND nome NOT IN ('Attrezzatura e utensili')",
                 MACRO_DIRETTE)
    conn.execute("INSERT INTO impostazioni (chiave, valore) VALUES ('categorie_2425', '1')")
    conn.commit()


def ordina_categorie(righe) -> list:
    """Uscite nell'ordine del conto economico, poi le entrate."""
    def chiave(c):
        g = c["gruppo"]
        pos = MACRO_USCITE.index(g) if g in MACRO_USCITE else len(MACRO_USCITE) - 1
        return (0 if c["tipo"] == "uscita" else 1, pos, g, c["nome"])
    return sorted(righe, key=chiave)


def categorie(conn, tipo: str | None = None, solo_attive: bool = True) -> list[sqlite3.Row]:
    sql = "SELECT * FROM categorie_bilancio WHERE 1=1 "
    par: list = []
    if tipo:
        sql += "AND tipo = ? "
        par.append(tipo)
    if solo_attive:
        sql += "AND attiva = 1 "
    return ordina_categorie(conn.execute(sql + "ORDER BY tipo, gruppo, nome", par).fetchall())


def aggiungi_categoria(conn, nome: str, tipo: str, gruppo: str = "Altro") -> int:
    nome = nome.strip()
    r = conn.execute("SELECT id FROM categorie_bilancio WHERE nome = ? AND tipo = ?",
                     (nome, tipo)).fetchone()
    if r:
        conn.execute("UPDATE categorie_bilancio SET attiva = 1, gruppo = ? WHERE id = ?",
                     (gruppo.strip() or "Altro", r["id"]))
        conn.commit()
        return r["id"]
    cid = conn.execute("INSERT INTO categorie_bilancio (nome, tipo, gruppo) VALUES (?,?,?)",
                       (nome, tipo, gruppo.strip() or "Altro")).lastrowid
    if tipo == "uscita" and gruppo.strip() in MACRO_DIRETTE and \
            "natura" in {r[1] for r in conn.execute("PRAGMA table_info(categorie_bilancio)")}:
        conn.execute("UPDATE categorie_bilancio SET natura = 'diretto' WHERE id = ?", (cid,))
    conn.commit()
    return cid


def modifica_categoria(conn, cid: int, nome: str, gruppo: str, attiva: bool) -> None:
    conn.execute("UPDATE categorie_bilancio SET nome = ?, gruppo = ?, attiva = ? WHERE id = ?",
                 (nome.strip(), gruppo.strip() or "Altro", 1 if attiva else 0, cid))
    conn.commit()


def registra(conn, *, data: str, categoria_id: int, importo: float, descrizione: str = "",
             controparte: str | None = None, pagato: bool = False, data_pagamento: str | None = None,
             iva_pct: float | None = None, metodo: str | None = None, commessa_id: int | None = None,
             note: str | None = None, ricorrente_id: int | None = None,
             gruppo_lavoro_id: int | None = None) -> int:
    cat = conn.execute("SELECT tipo FROM categorie_bilancio WHERE id = ?", (categoria_id,)).fetchone()
    if cat is None:
        raise ValueError("Categoria non valida")
    if importo < 0:
        raise ValueError("L'importo deve essere positivo: entrata o uscita lo decide la categoria.")
    mid = conn.execute(
        "INSERT INTO movimenti_bilancio (data, tipo, categoria_id, descrizione, importo, iva_pct, "
        "controparte, commessa_id, metodo, pagato, data_pagamento, ricorrente_id, note, gruppo_lavoro_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (data, cat["tipo"], categoria_id, descrizione, importo, iva_pct, controparte, commessa_id,
         metodo, 1 if pagato else 0, (data_pagamento or data) if pagato else None,
         ricorrente_id, note, gruppo_lavoro_id),
    ).lastrowid
    conn.commit()
    return mid


def segna_pagato(conn, mid: int, pagato: bool = True, data_pagamento: str | None = None) -> None:
    conn.execute("UPDATE movimenti_bilancio SET pagato = ?, data_pagamento = ? WHERE id = ?",
                 (1 if pagato else 0, (data_pagamento or date.today().isoformat()) if pagato else None,
                  mid))
    conn.commit()


def elimina(conn, mid: int) -> None:
    conn.execute("DELETE FROM movimenti_bilancio WHERE id = ?", (mid,))
    conn.commit()


# ------------------------------------------------------------------ ricorrenti

def aggiungi_ricorrente(conn, *, descrizione: str, categoria_id: int, importo: float,
                        frequenza: int = 1, giorno: int = 1, dal: str, al: str | None = None,
                        controparte: str | None = None, variabile: bool = False,
                        gruppo_lavoro_id: int | None = None) -> int:
    rid = conn.execute(
        "INSERT INTO voci_ricorrenti (descrizione, categoria_id, importo, frequenza, giorno, dal, al, "
        "controparte, variabile, gruppo_lavoro_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (descrizione, categoria_id, importo, frequenza, giorno, dal, al or None, controparte,
         1 if variabile else 0, gruppo_lavoro_id),
    ).lastrowid
    conn.commit()
    return rid


def ricorrenti(conn) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT v.*, c.nome AS categoria, c.tipo FROM voci_ricorrenti v "
        "JOIN categorie_bilancio c ON c.id = v.categoria_id ORDER BY v.attiva DESC, c.tipo, v.descrizione"
    ).fetchall()


def imposta_ricorrente_attiva(conn, rid: int, attiva: bool) -> None:
    conn.execute("UPDATE voci_ricorrenti SET attiva = ? WHERE id = ?", (1 if attiva else 0, rid))
    conn.commit()


def stima_variabile(conn, v) -> float:
    """Per le utenze: media delle ultime 3 bollette confermate, altrimenti l'importo indicato."""
    ultimi = [r[0] for r in conn.execute(
        "SELECT importo FROM movimenti_bilancio WHERE ricorrente_id = ? AND da_confermare = 0 "
        "ORDER BY data DESC LIMIT 3", (v["id"],))]
    return round(sum(ultimi) / len(ultimi), 2) if ultimi else v["importo"]


def conferma_importo(conn, mid: int, importo: float) -> None:
    """Bolletta arrivata: sostituisce la stima con l'importo vero."""
    if importo < 0:
        raise ValueError("L'importo deve essere positivo.")
    conn.execute("UPDATE movimenti_bilancio SET importo = ?, da_confermare = 0 WHERE id = ?",
                 (importo, mid))
    conn.commit()


def _scadenza(anno: int, mese: int, giorno: int) -> str:
    return date(anno, mese, min(giorno, calendar.monthrange(anno, mese)[1])).isoformat()


def genera_ricorrenti(conn, anno: int, mese: int) -> int:
    """Crea le voci fisse dovute nel mese (da pagare). Non crea doppioni.
    Ritorna quante voci ha creato."""
    n = 0
    primo = date(anno, mese, 1)
    for v in conn.execute("SELECT * FROM voci_ricorrenti WHERE attiva = 1").fetchall():
        inizio = date.fromisoformat(v["dal"]).replace(day=1)
        if primo < inizio:
            continue
        if v["al"] and primo > date.fromisoformat(v["al"]).replace(day=1):
            continue
        mesi = (anno - inizio.year) * 12 + (mese - inizio.month)
        if mesi % v["frequenza"]:
            continue
        dovuta = date.fromisoformat(_scadenza(anno, mese, v["giorno"]))
        margine = timedelta(days=min(45, v["frequenza"] * 15))
        if conn.execute("SELECT 1 FROM movimenti_bilancio WHERE ricorrente_id = ? AND fattura_id IS NOT NULL "
                        "AND data BETWEEN ? AND ?", (v["id"], (dovuta - margine).isoformat(),
                                                    (dovuta + margine).isoformat())).fetchone():
            continue        # la bolletta vera di questo periodo e' gia' arrivata
        cat = conn.execute("SELECT tipo FROM categorie_bilancio WHERE id = ?",
                           (v["categoria_id"],)).fetchone()
        importo = stima_variabile(conn, v) if v["variabile"] else v["importo"]
        cur = conn.execute(
            "INSERT OR IGNORE INTO movimenti_bilancio (data, tipo, categoria_id, descrizione, importo, "
            "controparte, ricorrente_id, da_confermare) VALUES (?,?,?,?,?,?,?,?)",
            (_scadenza(anno, mese, v["giorno"]), cat["tipo"], v["categoria_id"], v["descrizione"],
             importo, v["controparte"], v["id"], 1 if v["variabile"] else 0),
        )
        n += cur.rowcount
    conn.commit()
    return n


# -------------------------------------------------------------------- report

def movimenti(conn, dal: str, al: str, **filtri) -> list[sqlite3.Row]:
    """Movimenti del periodo con gruppo di lavoro, origine, imponibile e IVA (vedi gestione.py)."""
    from .gestione import movimenti as _movimenti
    return _movimenti(conn, dal, al, **filtri)


def _movimenti_vecchio(conn, dal: str, al: str, *, tipo: str | None = None,
                       categoria_id: int | None = None, solo_da_pagare: bool = False) -> list[sqlite3.Row]:
    sql = ("SELECT m.*, c.nome AS categoria, c.gruppo, co.numero AS commessa FROM movimenti_bilancio m "
           "JOIN categorie_bilancio c ON c.id = m.categoria_id "
           "LEFT JOIN commesse co ON co.id = m.commessa_id WHERE m.data BETWEEN ? AND ? ")
    par: list = [dal, al]
    if tipo:
        sql += "AND m.tipo = ? "
        par.append(tipo)
    if categoria_id:
        sql += "AND m.categoria_id = ? "
        par.append(categoria_id)
    if solo_da_pagare:
        sql += "AND m.pagato = 0 "
    return conn.execute(sql + "ORDER BY m.data, m.id", par).fetchall()


def totali(righe) -> dict:
    e = sum(r["importo"] for r in righe if r["tipo"] == "entrata")
    u = sum(r["importo"] for r in righe if r["tipo"] == "uscita")
    da_inc = sum(r["importo"] for r in righe if r["tipo"] == "entrata" and not r["pagato"])
    da_pag = sum(r["importo"] for r in righe if r["tipo"] == "uscita" and not r["pagato"])
    return {"entrate": e, "uscite": u, "saldo": e - u, "da_incassare": da_inc, "da_pagare": da_pag}


def per_gruppo(righe) -> list[dict]:
    """Totali per tipo > gruppo > categoria, ordinati per importo."""
    gruppi: dict[tuple, dict] = {}
    for r in righe:
        g = gruppi.setdefault((r["tipo"], r["gruppo"]), {"tipo": r["tipo"], "gruppo": r["gruppo"],
                                                         "totale": 0.0, "categorie": {}})
        g["totale"] += r["importo"]
        g["categorie"][r["categoria"]] = g["categorie"].get(r["categoria"], 0) + r["importo"]
        chi = (r["controparte"] or "").strip() or "Senza fornitore / cliente"
        g.setdefault("controparti", {})
        g["controparti"][chi] = g["controparti"].get(chi, 0) + r["importo"]
    out = sorted(gruppi.values(), key=lambda g: (g["tipo"] != "entrata", -g["totale"]))
    for g in out:
        g["categorie"] = sorted(g["categorie"].items(), key=lambda kv: -kv[1])
        g["fette_chi"] = fette(g.pop("controparti", {}).items())
        g["fette_cat"] = fette(g["categorie"])
    return out


# colori delle fette in ordine fisso (palette controllata per daltonismo), "Altro" sempre grigio
COLORI_FETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
GRIGIO_ALTRO = "#9aa4ae"


def fette(voci, massimo: int = 5) -> list[dict]:
    """Per il grafico ad anello: le voci piu' grandi (al massimo 5) piu' 'Altro', con percentuale
    e posizione sull'anello (in centesimi della circonferenza)."""
    voci = sorted(((n, v) for n, v in voci if v > 0), key=lambda kv: -kv[1])
    tot = sum(v for _, v in voci)
    if not tot:
        return []
    if len(voci) > massimo + 1:
        resto = voci[massimo:]
        voci = voci[:massimo] + [(f"Altro ({len(resto)})", sum(v for _, v in resto))]
    out, inizio = [], 0.0
    for i, (nome, v) in enumerate(voci):
        pct = v / tot * 100
        altro = nome.startswith("Altro (")
        out.append({"nome": nome, "valore": v, "pct": pct, "inizio": inizio,
                    "colore": GRIGIO_ALTRO if altro else COLORI_FETTE[i % len(COLORI_FETTE)]})
        inizio += pct
    return out


def andamento_annuale(conn, anno: int) -> list[dict]:
    righe = conn.execute(
        "SELECT CAST(substr(data, 6, 2) AS INTEGER) AS mese, tipo, SUM(importo) AS tot "
        "FROM movimenti_bilancio WHERE substr(data, 1, 4) = ? GROUP BY mese, tipo",
        (str(anno),)).fetchall()
    mesi = {m: {"mese": m, "entrate": 0.0, "uscite": 0.0} for m in range(1, 13)}
    for r in righe:
        mesi[r["mese"]]["entrate" if r["tipo"] == "entrata" else "uscite"] = r["tot"]
    for m in mesi.values():
        m["saldo"] = m["entrate"] - m["uscite"]
    return list(mesi.values())


def righe_excel(righe) -> list[dict]:
    s = lambda r, v: (v or 0) if r["tipo"] == "entrata" else -(v or 0)
    return [{"data": r["data"], "tipo": r["tipo"],
             "gruppo_lavoro": (f"{r['gruppo_padre_nome']} › {r['gruppo_lavoro_nome']}" if r["gruppo_padre_nome"]
                               else r["gruppo_lavoro_nome"]) or "",
             "natura": r["natura"], "gruppo": r["gruppo"], "categoria": r["categoria"],
             "descrizione": r["descrizione"], "controparte": r["controparte"],
             "commessa": r["commessa"], "origine": r["origine"] + (f" {r['fattura_numero']}" if r["fattura_numero"] else ""),
             "imponibile": s(r, r["imponibile"]), "iva": s(r, r["iva"]),
             "importo": r["importo"] if r["tipo"] == "entrata" else -r["importo"],
             "pagato": "si" if r["pagato"] else "no", "data_pagamento": r["data_pagamento"]}
            for r in righe]


# ------------------------------------------------------------ dati di esempio
ESEMPIO = "[ESEMPIO]"


def _cat_id(conn, nome: str, tipo: str, gruppo: str) -> int:
    r = conn.execute("SELECT id FROM categorie_bilancio WHERE nome = ? AND tipo = ?",
                     (nome, tipo)).fetchone()
    return r["id"] if r else aggiungi_categoria(conn, nome, tipo, gruppo)


def carica_esempi(conn, anno: int | None = None) -> int:
    """Dati di prova riconoscibili (descrizione che inizia con [ESEMPIO]),
    da gennaio al mese corrente. Si tolgono con elimina_esempi()."""
    import random

    oggi = date.today()
    anno = anno or oggi.year
    ultimo_mese = oggi.month if anno == oggi.year else 12
    # toglie i vecchi esempi del bilancio, lasciando quelli legati alle buste paga
    conn.execute("DELETE FROM movimenti_bilancio WHERE descrizione LIKE ? AND id NOT IN "
                 "(SELECT mov_netto_id FROM buste_paga WHERE mov_netto_id IS NOT NULL UNION "
                 "SELECT mov_inps_id FROM buste_paga WHERE mov_inps_id IS NOT NULL UNION "
                 "SELECT mov_irpef_id FROM buste_paga WHERE mov_irpef_id IS NOT NULL)", (ESEMPIO + "%",))
    conn.execute("DELETE FROM voci_ricorrenti WHERE descrizione LIKE ?", (ESEMPIO + "%",))
    rnd = random.Random(anno)
    fisse = [
        ("Affitto capannone", "Affitto", "Godimento beni di terzi", 900, 1, 5),
        ("Bolletta luce", "Energia elettrica", "Servizi", 380, 2, 20),
        ("Bolletta acqua", "Acqua", "Servizi", 90, 3, 25),
        ("Rata furgone", "Rata / leasing furgone", "Godimento beni di terzi", 450, 1, 15),
    ]
    for descr, cat, gruppo, imp, freq, giorno in fisse:
        aggiungi_ricorrente(conn, descrizione=f"{ESEMPIO} {descr}",
                            categoria_id=_cat_id(conn, cat, "uscita", gruppo), importo=imp,
                            frequenza=freq, giorno=giorno, dal=f"{anno}-01-01",
                            controparte="Fornitore di esempio", variabile=cat in UTENZE)
    carb = _cat_id(conn, "Carburante", "uscita", "Mezzi")
    prof = _cat_id(conn, "Profili", "uscita", "Materiali")
    lavori = _cat_id(conn, "Lavori e forniture (fatture emesse)", "entrata", "Ricavi")
    for m in range(1, ultimo_mese + 1):
        genera_ricorrenti(conn, anno, m)
        for g in (6, 18):
            registra(conn, data=f"{anno}-{m:02d}-{g:02d}", categoria_id=carb,
                     importo=rnd.randint(9, 16) * 10, descrizione=f"{ESEMPIO} Gasolio furgone",
                     controparte="Distributore", pagato=True, metodo="Carta")
        registra(conn, data=f"{anno}-{m:02d}-10", categoria_id=prof,
                 importo=rnd.randint(15, 40) * 100, descrizione=f"{ESEMPIO} Acquisto profili",
                 controparte="Fornitore profili", pagato=True, metodo="Bonifico")
        registra(conn, data=f"{anno}-{m:02d}-27", categoria_id=lavori,
                 importo=rnd.randint(6, 14) * 1000, descrizione=f"{ESEMPIO} Fornitura e posa infissi",
                 controparte="Cliente di esempio", pagato=m < ultimo_mese, metodo="Bonifico")
    # bollette passate: importo "vero" un po' diverso dalla stima, gia' confermato e pagato
    for r in conn.execute("SELECT id, importo FROM movimenti_bilancio WHERE descrizione LIKE ? "
                          "AND da_confermare = 1 AND data < ?",
                          (ESEMPIO + "%", f"{anno}-{ultimo_mese:02d}-01")).fetchall():
        conn.execute("UPDATE movimenti_bilancio SET importo = ?, da_confermare = 0 WHERE id = ?",
                     (round(r["importo"] * rnd.uniform(0.8, 1.25), 2), r["id"]))
    # le spese dei mesi passati risultano pagate, quelle del mese corrente da pagare
    conn.execute(
        "UPDATE movimenti_bilancio SET pagato = 1, data_pagamento = data "
        "WHERE descrizione LIKE ? AND ricorrente_id IS NOT NULL AND data < ?",
        (ESEMPIO + "%", f"{anno}-{ultimo_mese:02d}-01"))
    conn.commit()
    return conn.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE descrizione LIKE ?",
                        (ESEMPIO + "%",)).fetchone()[0]


def elimina_esempi(conn) -> int:
    from .dipendenti import elimina_esempi as elimina_esempi_dipendenti

    elimina_esempi_dipendenti(conn)
    n = conn.execute("DELETE FROM movimenti_bilancio WHERE descrizione LIKE ?",
                     (ESEMPIO + "%",)).rowcount
    conn.execute("DELETE FROM voci_ricorrenti WHERE descrizione LIKE ?", (ESEMPIO + "%",))
    conn.commit()
    return n


# ------------------------------------------------------------------ scadenze

def genera_prossimi_mesi(conn, mesi: int = 12, da: date | None = None) -> int:
    """Crea le spese fisse dal mese corrente per i prossimi `mesi` mesi."""
    da = da or date.today()
    n = 0
    a, m = da.year, da.month
    for _ in range(mesi):
        n += genera_ricorrenti(conn, a, m)
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    return n


def scadenze(conn, fino_al: str, dal: str | None = None) -> list[sqlite3.Row]:
    """Voci non ancora pagate/incassate fino a una data (comprese quelle scadute)."""
    sql = ("SELECT m.*, c.nome AS categoria, c.gruppo, co.numero AS commessa FROM movimenti_bilancio m "
           "JOIN categorie_bilancio c ON c.id = m.categoria_id "
           "LEFT JOIN commesse co ON co.id = m.commessa_id WHERE m.pagato = 0 AND m.data <= ? ")
    par: list = [fino_al]
    if dal:
        sql += "AND m.data >= ? "
        par.append(dal)
    return conn.execute(sql + "ORDER BY m.data, m.id", par).fetchall()
