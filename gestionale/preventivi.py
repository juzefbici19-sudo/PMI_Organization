"""Preventivi: righe di materiali, lavorazioni e posa con costo e prezzo, ricarico, sconto, IVA e margine.

Un preventivo accettato diventa (o si collega a) una commessa e ne fissa i valori previsti, cosi' la
commessa confronta preventivo e consuntivo. Revisioni: si duplica il preventivo (numero -R1, -R2...).
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from .numeri import cent
from . import commesse as cm
from . import configuratore as cf
from . import materiali as m
from . import servizi as s
from . import storico as st

STATI = [("bozza", "Bozza"), ("inviato", "Inviato"), ("accettato", "Accettato"),
         ("rifiutato", "Rifiutato"), ("scaduto", "Scaduto")]
NOMI_STATI = dict(STATI)
TIPI = [("materiale", "Materiale"), ("lavorazione", "Lavorazione / manodopera"), ("posa", "Posa in opera"),
        ("altro", "Altro (trasporto, smaltimento…)")]
NOMI_TIPI = dict(TIPI)


def aliquote(conn, alla_data: str | None = None, tutte: bool = False) -> list[sqlite3.Row]:
    """Aliquote IVA della tabella in Impostazioni; senza 'tutte' solo quelle attive e valide alla data."""
    if tutte:
        return conn.execute("SELECT * FROM aliquote_iva ORDER BY attiva DESC, ordine, pct DESC").fetchall()
    d = alla_data or date.today().isoformat()
    return conn.execute("SELECT * FROM aliquote_iva WHERE attiva = 1 AND (valida_dal IS NULL OR valida_dal <= ?) "
                        "AND (valida_al IS NULL OR valida_al >= ?) ORDER BY ordine, pct DESC", (d, d)).fetchall()


def salva_aliquota(conn, dati: dict, aid: int | None = None) -> int:
    if dati.get("pct") is None or not (dati.get("descrizione") or "").strip():
        raise ValueError("Servono la percentuale e la descrizione.")
    vals = (dati["pct"], dati["descrizione"].strip(), dati.get("condizione") or None, dati.get("valida_dal") or None,
            dati.get("valida_al") or None, int(dati.get("ordine") or 0), 1 if dati.get("attiva", True) else 0)
    if aid:
        conn.execute("UPDATE aliquote_iva SET pct = ?, descrizione = ?, condizione = ?, valida_dal = ?, "
                     "valida_al = ?, ordine = ?, attiva = ? WHERE id = ?", vals + (aid,))
    else:
        aid = conn.execute("INSERT INTO aliquote_iva (pct, descrizione, condizione, valida_dal, valida_al, ordine, "
                           "attiva) VALUES (?,?,?,?,?,?,?)", vals).lastrowid
    conn.commit()
    return aid


def imposta_aliquota(conn, pid: int, aliquota_id: int) -> None:
    """Copia la percentuale sul preventivo: se poi la tabella cambia, il preventivo resta com'era."""
    a = conn.execute("SELECT pct FROM aliquote_iva WHERE id = ?", (aliquota_id,)).fetchone()
    if a is None:
        raise ValueError("Aliquota IVA non trovata.")
    conn.execute("UPDATE preventivi SET aliquota_id = ?, iva_pct = ? WHERE id = ?", (aliquota_id, a["pct"], pid))
    conn.commit()


def migra(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS preventivi (
        id              INTEGER PRIMARY KEY,
        numero          TEXT NOT NULL UNIQUE,
        data            TEXT NOT NULL,
        validita_giorni INTEGER NOT NULL DEFAULT 30,
        stato           TEXT NOT NULL DEFAULT 'bozza',
        cliente         TEXT,
        cliente_id      INTEGER REFERENCES clienti(id),
        commessa_id     INTEGER REFERENCES commesse(id),
        origine_id      INTEGER REFERENCES preventivi(id),     -- revisione di quale preventivo
        oggetto         TEXT,
        indirizzo       TEXT,
        sconto_pct      REAL NOT NULL DEFAULT 0,
        iva_pct         REAL NOT NULL DEFAULT 22,
        condizioni      TEXT,
        note            TEXT,
        inserito_il     TEXT NOT NULL DEFAULT (datetime('now','localtime')))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS righe_preventivo (
        id             INTEGER PRIMARY KEY,
        preventivo_id  INTEGER NOT NULL REFERENCES preventivi(id) ON DELETE CASCADE,
        ordine         INTEGER NOT NULL DEFAULT 0,
        tipo           TEXT NOT NULL DEFAULT 'materiale',
        articolo_id    INTEGER REFERENCES articoli(id),
        codice         TEXT,
        descrizione    TEXT NOT NULL DEFAULT '',
        quantita       REAL NOT NULL DEFAULT 1,
        um             TEXT,
        costo_unitario REAL,
        prezzo_unitario REAL)""")
    col = {r[1] for r in conn.execute("PRAGMA table_info(commesse)")}
    if "manodopera_prevista" not in col:
        conn.execute("ALTER TABLE commesse ADD COLUMN manodopera_prevista REAL")
    if "aliquota_id" not in {r[1] for r in conn.execute("PRAGMA table_info(preventivi)")}:
        conn.execute("ALTER TABLE preventivi ADD COLUMN aliquota_id INTEGER REFERENCES aliquote_iva(id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS aliquote_iva (
        id          INTEGER PRIMARY KEY,
        pct         REAL NOT NULL,
        descrizione TEXT NOT NULL,
        condizione  TEXT,                 -- quando si applica (testo libero, da verificare col commercialista)
        valida_dal  TEXT,
        valida_al   TEXT,
        ordine      INTEGER NOT NULL DEFAULT 0,
        attiva      INTEGER NOT NULL DEFAULT 1)""")
    if not conn.execute("SELECT 1 FROM aliquote_iva").fetchone():
        conn.executemany(
            "INSERT INTO aliquote_iva (pct, descrizione, condizione, valida_dal, ordine) VALUES (?,?,?,?,?)",
            [(22, "Ordinaria", "Casi senza agevolazioni (es. locali commerciali, uffici, capannoni).", "2026-01-01", 1),
             (10, "Ridotta: manutenzione e ristrutturazione di abitazioni",
              "Lavori su abitazioni private. Per i serramenti vale la regola dei beni significativi "
              "(il 10% copre solo una parte del valore). Da verificare col commercialista.", "2026-01-01", 2),
             (4, "Super ridotta: casi agevolati",
              "Solo nei casi previsti dalla legge (es. alcune spese per persone con disabilità, Legge 104). "
              "Da verificare caso per caso col commercialista e con la documentazione del cliente.", "2026-01-01", 3),
             (0, "Non imponibile, esente o inversione contabile",
              "Es. lavori tra imprese in reverse charge: in fattura va indicata la norma.", "2026-01-01", 4)])
    conn.commit()


def prossimo_numero(conn, anno: int | None = None) -> str:
    anno = anno or date.today().year
    n = 0
    for (num,) in conn.execute("SELECT numero FROM preventivi WHERE numero LIKE ?", (f"P%/{anno}%",)):
        testa = num[1:].split("/")[0]
        if testa.isdigit():
            n = max(n, int(testa))
    return f"P{n + 1}/{anno}"


def _cliente_id(conn, nome):
    if not nome:
        return None
    r = conn.execute("SELECT id FROM clienti WHERE LOWER(TRIM(nome)) = LOWER(TRIM(?))", (nome,)).fetchone()
    return r["id"] if r else None


def crea(conn, *, numero: str | None = None, cliente: str | None = None, oggetto: str | None = None,
         commessa_id: int | None = None, iva_pct: float = 22, data: str | None = None,
         indirizzo: str | None = None, condizioni: str | None = None, aliquota_id: int | None = None) -> int:
    numero = (numero or "").strip() or prossimo_numero(conn)
    if conn.execute("SELECT 1 FROM preventivi WHERE numero = ?", (numero,)).fetchone():
        raise ValueError(f"Il preventivo {numero} esiste già.")
    if commessa_id and not cliente:
        co = conn.execute("SELECT cliente, indirizzo FROM commesse WHERE id = ?", (commessa_id,)).fetchone()
        if co:
            cliente, indirizzo = co["cliente"], indirizzo or co["indirizzo"]
    pid = conn.execute(
        "INSERT INTO preventivi (numero, data, cliente, cliente_id, oggetto, commessa_id, iva_pct, indirizzo, "
        "condizioni) VALUES (?,?,?,?,?,?,?,?,?)",
        (numero, data or date.today().isoformat(), cliente, _cliente_id(conn, cliente), oggetto, commessa_id,
         iva_pct, indirizzo, condizioni)).lastrowid
    conn.commit()
    if aliquota_id:
        imposta_aliquota(conn, pid, aliquota_id)
    return pid


def preventivo(conn, pid: int) -> sqlite3.Row | None:
    return conn.execute("SELECT p.*, c.numero AS commessa, a.descrizione AS iva_descrizione, "
                        "a.condizione AS iva_condizione FROM preventivi p "
                        "LEFT JOIN commesse c ON c.id = p.commessa_id "
                        "LEFT JOIN aliquote_iva a ON a.id = p.aliquota_id WHERE p.id = ?", (pid,)).fetchone()


def righe(conn, pid: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM righe_preventivo WHERE preventivo_id = ? ORDER BY ordine, id",
                        (pid,)).fetchall()


def aggiorna_testata(conn, pid: int, dati: dict) -> None:
    campi = ["cliente", "oggetto", "indirizzo", "data", "validita_giorni", "sconto_pct", "iva_pct",
             "condizioni", "note"] + (["zona_climatica"] if "zona_climatica" in dati else [])
    vals = [dati.get(k) for k in campi]
    conn.execute(f"UPDATE preventivi SET {', '.join(k + ' = ?' for k in campi)}, cliente_id = ? WHERE id = ?",
                 vals + [_cliente_id(conn, dati.get("cliente")), pid])
    conn.commit()


# ---------------------------------------------------------------------- righe

def costo_articolo(conn, codice: str, alla_data: str | None = None) -> dict | None:
    """Costo unitario (nell'unita' dell'articolo) e prezzo di vendita secondo il suo ricarico."""
    art = conn.execute("SELECT * FROM articoli WHERE codice = ?", (codice.strip(),)).fetchone()
    if art is None:
        return None
    _, v = s.valore(conn, art, 1000, alla_data)
    costo = round(v / 1000, 4) if v is not None else None
    prezzo = None
    if art["ricarico_tipo"] in ("pct", "euro") and costo is not None:
        prezzo = m.prezzo_vendita(art, costo)[0]
    return {"articolo_id": art["id"], "codice": art["codice"], "descrizione": art["descrizione"] or "",
            "um": art["um"], "costo": costo, "prezzo": prezzo, "attivo": bool(art["attivo"])}


def aggiungi_riga(conn, pid: int, *, tipo: str = "materiale", descrizione: str = "", quantita: float = 1,
                  um: str | None = None, costo_unitario: float | None = None,
                  prezzo_unitario: float | None = None, codice: str | None = None,
                  articolo_id: int | None = None, commit: bool = True) -> int:
    ordine = conn.execute("SELECT COALESCE(MAX(ordine), 0) + 1 FROM righe_preventivo WHERE preventivo_id = ?",
                          (pid,)).fetchone()[0]
    rid = conn.execute(
        "INSERT INTO righe_preventivo (preventivo_id, ordine, tipo, articolo_id, codice, descrizione, quantita, "
        "um, costo_unitario, prezzo_unitario) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (pid, ordine, tipo if tipo in NOMI_TIPI else "altro", articolo_id, codice, descrizione, quantita, um,
         costo_unitario, prezzo_unitario)).lastrowid
    if commit:
        conn.commit()
    return rid


def salva_righe(conn, pid: int, righe_form: list[dict]) -> None:
    """Righe modificate dalla pagina: {'id', 'tipo', 'descrizione', 'quantita', 'um', 'costo', 'prezzo', 'elimina'}."""
    for r in righe_form:
        if r.get("elimina"):
            conn.execute("DELETE FROM righe_preventivo WHERE id = ? AND preventivo_id = ?", (r["id"], pid))
            continue
        conn.execute(
            "UPDATE righe_preventivo SET tipo = ?, descrizione = ?, quantita = ?, um = ?, costo_unitario = ?, "
            "prezzo_unitario = ?, ordine = ? WHERE id = ? AND preventivo_id = ?",
            (r["tipo"], r["descrizione"], r["quantita"], r["um"], r["costo"], r["prezzo"], r["ordine"], r["id"], pid))
    conn.commit()


def da_distinta(conn, pid: int, commessa_id: int, ricarico_pct: float = 30, alla_data: str | None = None) -> int:
    """Aggiunge i materiali della distinta della commessa: costo dai prezzi d'acquisto, prezzo con il
    ricarico dell'articolo (se in % o €) o con quello indicato."""
    co = conn.execute("SELECT numero FROM commesse WHERE id = ?", (commessa_id,)).fetchone()
    n = 0
    for r in s.distinta_valorizzata(conn, co["numero"], alla_data):
        art = conn.execute("SELECT * FROM articoli WHERE codice = ?", (r["codice"],)).fetchone()
        costo = round(r["valore"] / r["quantita"], 4) if r["valore"] is not None and r["quantita"] else None
        prezzo = None
        if costo is not None:
            if art is not None and art["ricarico_tipo"] in ("pct", "euro"):
                prezzo = m.prezzo_vendita(art, costo)[0]
            else:
                prezzo = round(costo * (1 + ricarico_pct / 100), 4)
        aggiungi_riga(conn, pid, tipo="materiale", codice=r["codice"], articolo_id=art["id"] if art else None,
                      descrizione=r["descrizione"] or r["codice"], quantita=r["quantita"], um=r["um"],
                      costo_unitario=costo, prezzo_unitario=prezzo, commit=False)
        n += 1
    conn.commit()
    return n


def applica_ricarico(conn, pid: int, pct: float, tipo: str | None = None) -> int:
    sql = "UPDATE righe_preventivo SET prezzo_unitario = ROUND(costo_unitario * ?, 4) " \
          "WHERE preventivo_id = ? AND costo_unitario IS NOT NULL"
    par: list = [1 + pct / 100, pid]
    if tipo:
        sql += " AND tipo = ?"
        par.append(tipo)
    n = conn.execute(sql, par).rowcount
    conn.commit()
    return n


# --------------------------------------------------------------------- totali

def totali(conn, pid: int) -> dict:
    p = preventivo(conn, pid)
    rr = righe(conn, pid)
    per_tipo = {k: {"costo": 0.0, "prezzo": 0.0} for k in NOMI_TIPI}
    senza_costo = senza_prezzo = 0
    for r in rr:
        q = r["quantita"] or 0
        if r["costo_unitario"] is None:
            senza_costo += 1
        if not r["prezzo_unitario"]:          # vuoto o 0 €: quasi sempre un prezzo dimenticato
            senza_prezzo += 1
        # ogni riga si arrotonda al centesimo, come in fattura
        per_tipo[r["tipo"]]["costo"] += cent(q * (r["costo_unitario"] or 0))
        per_tipo[r["tipo"]]["prezzo"] += cent(q * (r["prezzo_unitario"] or 0))
    # serramenti del configuratore: costi diretti e prezzi per tipo (le spese generali solo nel prezzo)
    pos = cf.totali_posizioni(conn, pid)
    for k in ("materiale", "lavorazione", "posa"):
        per_tipo[k]["costo"] += pos[k]["costo"]
        per_tipo[k]["prezzo"] += pos[k]["prezzo"]
    for v in per_tipo.values():
        v["costo"], v["prezzo"] = cent(v["costo"]), cent(v["prezzo"])
    costo = cent(sum(v["costo"] for v in per_tipo.values()))
    subtotale = cent(sum(v["prezzo"] for v in per_tipo.values()))
    sconto = cent(subtotale * (p["sconto_pct"] or 0) / 100)
    imponibile = cent(subtotale - sconto)
    iva = cent(imponibile * (p["iva_pct"] or 0) / 100)
    margine = cent(imponibile - costo)
    return {"per_tipo": per_tipo, "costo": costo, "subtotale": subtotale, "sconto": sconto,
            "imponibile": imponibile, "iva": iva, "totale": cent(imponibile + iva),
            # senza nessun costo il margine sarebbe il 100%: non e' un dato, e' un costo mancante
            "margine": margine if costo else None,
            "margine_pct": (margine / imponibile * 100) if imponibile and costo else None,
            "ricarico_medio": ((subtotale / costo - 1) * 100) if costo else None,
            "senza_costo": senza_costo, "senza_prezzo": senza_prezzo, "n": len(rr) + pos["n"],
            "posizioni": pos["n"], "posizioni_avvisi": pos["con_avvisi"], "posizioni_da_calcolare": pos["da_calcolare"],
            "spese_generali": cent(pos["spese_generali"]),
            "utile": cent(margine - pos["spese_generali"]) if costo else None,
            "scade_il": (date.fromisoformat(p["data"]) + timedelta(days=p["validita_giorni"] or 0)).isoformat()}


def elenco(conn, stato: str | None = None, q: str | None = None) -> list[dict]:
    sql = "SELECT p.*, c.numero AS commessa FROM preventivi p LEFT JOIN commesse c ON c.id = p.commessa_id WHERE 1=1 "
    par: list = []
    if stato:
        sql += "AND p.stato = ? "
        par.append(stato)
    if q:
        sql += "AND (p.numero LIKE ? OR p.cliente LIKE ? OR p.oggetto LIKE ?) "
        par += [f"%{q}%"] * 3
    out = []
    for r in conn.execute(sql + "ORDER BY p.data DESC, p.id DESC", par).fetchall():
        d = dict(r)
        d.update(totali(conn, r["id"]))
        out.append(d)
    return out


# ---------------------------------------------------------------- stato e commessa

def cambia_stato(conn, pid: int, stato: str) -> None:
    if stato not in NOMI_STATI:
        raise ValueError("Stato sconosciuto.")
    conn.execute("UPDATE preventivi SET stato = ? WHERE id = ?", (stato, pid))
    conn.commit()


def anteprima_accettazione(conn, pid: int) -> dict:
    """Cosa cambia sulla commessa se il preventivo viene accettato (per il popup di conferma)."""
    p, t = preventivo(conn, pid), totali(conn, pid)
    mano = t["per_tipo"]["lavorazione"]["costo"] + t["per_tipo"]["posa"]["costo"]
    materiali = t["per_tipo"]["materiale"]["costo"] + t["per_tipo"]["altro"]["costo"]
    co = conn.execute("SELECT * FROM commesse WHERE id = ?", (p["commessa_id"],)).fetchone() \
        if p["commessa_id"] else None
    nuova = {"valore_previsto": t["imponibile"], "costo_previsto": round(materiali, 2),
             "manodopera_prevista": round(mano, 2), "stato": "accettata"}
    prima = {k: (co[k] if co else None) for k in nuova}
    return {"commessa": co, "numero_nuova": None if co else cm.prossimo_numero(conn), "prima": prima,
            "dopo": nuova, "cliente": p["cliente"]}


def accetta(conn, pid: int) -> int:
    """Segna accettato e porta i valori sulla commessa (creandola se manca). Restituisce l'id commessa."""
    p = preventivo(conn, pid)
    a = anteprima_accettazione(conn, pid)
    cid = p["commessa_id"]
    if not cid:
        cid = cm.crea(conn, a["numero_nuova"], cliente=p["cliente"], descrizione=p["oggetto"],
                      stato="accettata", indirizzo=p["indirizzo"])
        conn.execute("UPDATE preventivi SET commessa_id = ? WHERE id = ?", (cid, pid))
    elif conn.execute("SELECT stato FROM commesse WHERE id = ?", (cid,)).fetchone()[0] != "accettata":
        cm.cambia_stato(conn, cid, "accettata", nota=f"Preventivo {p['numero']} accettato")
    d = a["dopo"]
    conn.execute("UPDATE commesse SET valore_previsto = ?, costo_previsto = ?, manodopera_prevista = ? WHERE id = ?",
                 (d["valore_previsto"], d["costo_previsto"], d["manodopera_prevista"], cid))
    conn.execute("UPDATE preventivi SET stato = 'accettato' WHERE id = ?", (pid,))
    conn.commit()
    return cid


def duplica(conn, pid: int, *, nuovo: bool = False, prezzi_oggi: bool = True,
            errori: list | None = None) -> int:
    """Copia del preventivo, in bozza e con la data di oggi.
    nuovo=False: nuova revisione (stesso numero con -R1, -R2..., resta legata alla commessa);
    nuovo=True: un preventivo nuovo con il prossimo numero, senza commessa (es. lavoro simile per un altro cliente).
    prezzi_oggi: i serramenti si ricalcolano con il catalogo e i prezzi d'acquisto di oggi e le righe con un
    articolo prendono il costo di oggi, tenendo lo stesso ricarico. I serramenti che non si ricalcolano
    (es. tipologia tolta dal catalogo) tengono il calcolo di prima e finiscono in `errori`."""
    p = preventivo(conn, pid)
    if p is None:
        raise ValueError("Preventivo non trovato.")
    if nuovo:
        numero, origine, commessa = prossimo_numero(conn), None, None
    else:
        base = p["numero"].split("-R")[0]
        n = 1
        while conn.execute("SELECT 1 FROM preventivi WHERE numero = ?", (f"{base}-R{n}",)).fetchone():
            n += 1
        numero, origine, commessa = f"{base}-R{n}", pid, p["commessa_id"]
    with conn:
        nid = conn.execute(
            "INSERT INTO preventivi (numero, data, validita_giorni, cliente, cliente_id, commessa_id, origine_id, "
            "oggetto, indirizzo, sconto_pct, iva_pct, aliquota_id, condizioni, note, impegna_magazzino, "
            "zona_climatica) SELECT ?, ?, validita_giorni, cliente, cliente_id, ?, ?, oggetto, indirizzo, "
            "sconto_pct, iva_pct, aliquota_id, condizioni, note, impegna_magazzino, zona_climatica "
            "FROM preventivi WHERE id = ?",
            (numero, date.today().isoformat(), commessa, origine, pid)).lastrowid
        conn.execute("INSERT INTO righe_preventivo (preventivo_id, ordine, tipo, articolo_id, codice, descrizione, "
                     "quantita, um, costo_unitario, prezzo_unitario) SELECT ?, ordine, tipo, articolo_id, codice, "
                     "descrizione, quantita, um, costo_unitario, prezzo_unitario FROM righe_preventivo "
                     "WHERE preventivo_id = ? ORDER BY ordine, id", (nid, pid))
        cf.copia_posizioni(conn, pid, nid)
        if prezzi_oggi:
            _righe_a_prezzi_di_oggi(conn, nid)
    if prezzi_oggi:
        problemi = cf.ricalcola_preventivo(conn, nid)
        if errori is not None:
            errori.extend(problemi)
    return nid


def _righe_a_prezzi_di_oggi(conn, pid: int) -> int:
    """Le righe con un articolo prendono il costo di oggi; il prezzo cambia in proporzione (stesso ricarico).
    Un prezzo scritto senza costo resta com'e'."""
    n = 0
    for r in conn.execute("SELECT r.*, a.codice AS cod_articolo FROM righe_preventivo r "
                          "JOIN articoli a ON a.id = r.articolo_id WHERE r.preventivo_id = ?", (pid,)).fetchall():
        info = costo_articolo(conn, r["cod_articolo"])
        if not info or info["costo"] is None or info["costo"] == r["costo_unitario"]:
            continue
        prezzo = r["prezzo_unitario"]
        if r["costo_unitario"] and prezzo is not None:
            prezzo = round(prezzo * info["costo"] / r["costo_unitario"], 4)
        elif prezzo is None:
            prezzo = info["prezzo"]
        conn.execute("UPDATE righe_preventivo SET costo_unitario = ?, prezzo_unitario = ? WHERE id = ?",
                     (info["costo"], prezzo, r["id"]))
        n += 1
    return n


def telefono_whatsapp(numero: str | None) -> str | None:
    """Il numero nel formato di WhatsApp: solo cifre con il prefisso internazionale (39 se manca).
    None se non sembra un numero di telefono."""
    t = "".join(ch for ch in (numero or "") if ch.isdigit() or ch == "+").lstrip()
    if t.startswith("+"):
        t = t[1:]
    elif t.startswith("00"):
        t = t[2:]
    elif t and t[0] in "03" and 9 <= len(t) <= 11:      # numero italiano scritto senza prefisso
        t = "39" + t
    t = t.replace("+", "")
    return t if 8 <= len(t) <= 15 else None


def segna_inviato_whatsapp(conn, pid: int, telefono: str | None = None, salva_nel_cliente: bool = False) -> dict:
    """Il preventivo e' stato mandato al cliente: da bozza passa a "inviato". Se richiesto, il numero
    si salva nella scheda del cliente collegato (se non ne ha gia' uno uguale)."""
    p = preventivo(conn, pid)
    if p is None:
        raise ValueError("Preventivo non trovato.")
    numero = telefono_whatsapp(telefono) if telefono else None
    if telefono and numero is None:
        raise ValueError("Numero di telefono non valido.")
    with conn:
        if p["stato"] == "bozza":
            conn.execute("UPDATE preventivi SET stato = 'inviato' WHERE id = ?", (pid,))
        if salva_nel_cliente and telefono and p["cliente_id"]:
            attuale = conn.execute("SELECT telefono FROM clienti WHERE id = ?", (p["cliente_id"],)).fetchone()
            if attuale is not None and telefono_whatsapp(attuale["telefono"]) != numero:
                conn.execute("UPDATE clienti SET telefono = ? WHERE id = ?", (telefono.strip(), p["cliente_id"]))
    return {"stato": preventivo(conn, pid)["stato"], "numero": numero}


def annulla(conn, pid: int) -> str:
    """Annulla l'ultima operazione del preventivo e ricalcola i serramenti rimessi com'erano."""
    esito = st.annulla(conn, pid)
    for pos_id in esito["posizioni"]:
        try:
            cf.ricalcola(conn, pos_id)
        except ValueError:
            pass                    # i dati sono tornati com'erano: il calcolo si rifara' aprendolo
    return esito["descrizione"]


def elimina(conn, pid: int) -> None:
    conn.execute("DELETE FROM righe_preventivo WHERE preventivo_id = ?", (pid,))
    conn.execute("DELETE FROM posizioni WHERE preventivo_id = ?", (pid,))
    conn.execute("UPDATE spezzoni SET preventivo_id = NULL WHERE preventivo_id = ?", (pid,))
    conn.execute("DELETE FROM preventivi WHERE id = ?", (pid,))
    conn.commit()
