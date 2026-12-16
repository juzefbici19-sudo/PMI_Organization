"""Cataloghi dei fornitori: articoli, serie di profili con le distinte di taglio, vetri, kit e colori.

Un fornitore ha uno o piu' cataloghi (nome, anno, versione). Un catalogo non si cancella mai: si
disattiva, e i preventivi gia' fatti restano com'erano (la posizione salva il suo calcolo).
Gli articoli del catalogo sono quelli di Articoli (stesso codice = stesso articolo, niente doppioni) e
i prezzi restano nella tabella prezzi: il catalogo aggiunge solo i dati tecnici.

Struttura di una serie (es. PE75TT HI):
- schemi: le tipologie della distinta di taglio (finestra 1 anta, 2 ante, portafinestra...);
- righe_schema: una riga per pezzo, vetro, guarnizione o accessorio, con le formule del catalogo
  (L e H sono le misure di luce; altre variabili come Ht si dichiarano nello schema);
- serie_varianti: fermavetro e guarnizione interna scelti dallo spessore del vetro.
I dati letti da un PDF possono avere righe "da verificare": l'utente le controlla e le conferma.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

from . import formule as fo
from . import servizi as s

CARTELLA_DATI = Path(__file__).with_name("cataloghi_dati")

TIPI_CATALOGO = {"sistema": "Sistema di profili", "accessori": "Accessori e ferramenta", "vetri": "Vetri",
                 "listino": "Listino articoli"}
MATERIALI = {"alluminio": "Alluminio", "pvc": "PVC", "legno": "Legno", "legno_alluminio": "Legno-alluminio",
             "acciaio": "Acciaio"}
PRODOTTI = {"finestra": "Finestra", "portafinestra": "Portafinestra", "porta": "Porta", "scorrevole": "Scorrevole",
            "persiana": "Persiana", "portone": "Portone", "altro": "Altro"}
TIPI_RIGA = {"profilo": "Profilo", "vetro": "Vetro", "guarnizione": "Guarnizione", "accessorio": "Accessorio",
             "kit": "Kit di ferramenta"}
GRUPPI_RIGA = {"telaio": "Telaio", "anta": "Anta", "riporto": "Riporto centrale", "traverso": "Traverso",
               "zoccolo": "Zoccolo", "fermavetro": "Fermavetro", "asta": "Asta", "altro": "Altro"}
VARIANTI = {"fermavetro": "Fermavetro", "guarnizione_vetro": "Guarnizione interna vetro",
            "asta": "Asta di collegamento della ferramenta (si taglia a misura)"}
# sistema di ferramenta: decide tipologia (profili d'anta diversi) e kit
FERRAMENTE = {"camera_europea": "Camera europea: cerniere e cremonese (es. Giesse)",
              "nastro": "A nastro, pista 16 mm (es. Roto)"}
APERTURE = {"anta": "Anta (battente)", "anta_ribalta": "Anta-ribalta", "ribalta": "Ribalta (vasistas)",
            "fisso": "Fisso", "scorrevole": "Scorrevole", "cieco": "Pannello cieco"}
# condizioni di una riga: si usa solo se vale
CONDIZIONI = {"": "Sempre", "angoli_stampati": "Con angoli stampati", "senza_angoli_stampati": "Senza angoli stampati"}
SOVRAPPREZZI = {"pct": "% sul costo dei profili", "euro_kg": "€/kg di profilo", "euro_m2": "€/m² di serramento"}
# variabili sempre disponibili nelle formule: misure di luce e conteggi delle ante
VARIABILI_BASE = {"L": "Larghezza di luce (mm)", "H": "Altezza di luce (mm)", "N": "Numero di ante",
                  "NA": "Ante a battente", "NAR": "Ante anta-ribalta", "NR": "Ante a ribalta"}
# in piu' nelle righe dei kit di ferramenta: le misure dell'anta (le misure di taglio dei suoi profili)
VARIABILI_KIT = {"HA": "Altezza dell'anta (mm)", "LA": "Larghezza dell'anta (mm)",
                 "Hm": "Altezza della maniglia dal basso dell'anta (mm)"}
TIPI_RIGA_KIT = {"accessorio": "Pezzo", "asta": "Asta tagliata a misura"}

PARAMETRI_SERIE = [   # colonna, etichetta, aiuto
    ("uf", "Uf telaio (W/m²K)", "Trasmittanza del telaio, dal catalogo o dai rapporti di prova."),
    ("aletta_mm", "Aletta del telaio per lato (mm)", "Punta lunga = luce + 2 × aletta."),
    ("tolleranza_anta_h", "Tolleranza ante in altezza (mm)", "Es. −1: i montanti d'anta si tagliano 1 mm più corti."),
    ("tolleranza_anta_l_mono", "Tolleranza ante in larghezza, 1 anta (mm)", "Es. −1."),
    ("tolleranza_anta_l_multi", "Tolleranza ante in larghezza, 2 o più ante (mm)", "Es. −0,5."),
    ("extra_fermavetro_45", "Fermavetri senza angoli stampati (+ mm)", "Es. 44: si aggiunge se si taglia a 45°."),
    ("sfrido_guarnizioni_pct", "Sfrido guarnizioni (%)", ""),
    ("spessore_vetro_mm", "Spessore vetro predefinito (mm)", "Sceglie il fermavetro se il vetro non ha lo spessore."),
    ("vetro_coperto_mm", "Vetro coperto dalla battuta, per lato (mm)", "Per l'Uw: il bordo del vetro che non si vede."),
    ("anta_l_min", "Anta: larghezza minima (mm)", ""), ("anta_l_max", "Anta: larghezza massima (mm)", ""),
    ("anta_h_min", "Anta: altezza minima (mm)", ""), ("anta_h_max", "Anta: altezza massima (mm)", ""),
    ("peso_anta_max", "Peso massimo dell'anta (kg)", "Portata della ferramenta."),
    ("ore_posizione", "Produzione: ore fisse per serramento", ""),
    ("ore_anta", "Produzione: ore per anta", ""),
    ("barra_m", "Lunghezza barra dei profili (m)", "Per i profili nuovi creati dal catalogo."),
]


def _colonna(conn, tabella, colonna, definizione):
    if colonna not in {r[1] for r in conn.execute(f"PRAGMA table_info({tabella})")}:
        conn.execute(f"ALTER TABLE {tabella} ADD COLUMN {colonna} {definizione}")


def migra(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS cataloghi (
        id             INTEGER PRIMARY KEY,
        nome           TEXT NOT NULL,
        marca          TEXT,             -- il produttore (PR Building System, Giesse, Roto): chi lo vende e' in cataloghi_fornitori
        anno           INTEGER,
        versione       TEXT,
        tipo           TEXT NOT NULL DEFAULT 'sistema',
        file_nome      TEXT,
        caricamento_id INTEGER REFERENCES caricamenti(id),
        note           TEXT,
        attivo         INTEGER NOT NULL DEFAULT 1,
        inserito_il    TEXT NOT NULL DEFAULT (datetime('now','localtime')));
    CREATE TABLE IF NOT EXISTS serie (
        id                      INTEGER PRIMARY KEY,
        catalogo_id             INTEGER NOT NULL REFERENCES cataloghi(id),
        nome                    TEXT NOT NULL,
        materiale               TEXT NOT NULL DEFAULT 'alluminio',
        uf                      REAL,
        aletta_mm               REAL NOT NULL DEFAULT 0,
        tolleranza_anta_h       REAL NOT NULL DEFAULT 0,
        tolleranza_anta_l_mono  REAL NOT NULL DEFAULT 0,
        tolleranza_anta_l_multi REAL NOT NULL DEFAULT 0,
        extra_fermavetro_45     REAL NOT NULL DEFAULT 0,
        angoli_stampati         INTEGER NOT NULL DEFAULT 1,
        sfrido_guarnizioni_pct  REAL NOT NULL DEFAULT 5,
        spessore_vetro_mm       REAL,
        vetro_coperto_mm        REAL NOT NULL DEFAULT 0,
        anta_l_min REAL, anta_l_max REAL, anta_h_min REAL, anta_h_max REAL,
        peso_anta_max           REAL,
        ore_posizione           REAL,
        ore_anta                REAL,
        barra_m                 REAL,
        attiva                  INTEGER NOT NULL DEFAULT 1,
        note                    TEXT,
        UNIQUE (catalogo_id, nome));
    CREATE TABLE IF NOT EXISTS schemi (
        id          INTEGER PRIMARY KEY,
        serie_id    INTEGER NOT NULL REFERENCES serie(id),
        nome        TEXT NOT NULL,
        prodotto    TEXT NOT NULL DEFAULT 'finestra',
        n_ante      INTEGER NOT NULL DEFAULT 1,
        apertura    TEXT NOT NULL DEFAULT 'interna',
        ferramenta  TEXT,              -- camera_europea / nastro (FERRAMENTE)
        variabili   TEXT,              -- JSON {"Ht": {"descrizione": "...", "predefinito": 450}} (anche formula: "H/2")
        pagina      TEXT,
        verificato  INTEGER NOT NULL DEFAULT 0,
        attivo      INTEGER NOT NULL DEFAULT 1,
        ordine      INTEGER NOT NULL DEFAULT 0,
        note        TEXT,
        UNIQUE (serie_id, nome));
    CREATE TABLE IF NOT EXISTS righe_schema (
        id            INTEGER PRIMARY KEY,
        schema_id     INTEGER NOT NULL REFERENCES schemi(id) ON DELETE CASCADE,
        ordine        INTEGER NOT NULL DEFAULT 0,
        tipo          TEXT NOT NULL DEFAULT 'profilo',
        gruppo        TEXT NOT NULL DEFAULT 'altro',
        direzione     TEXT,             -- V (montante) / O (traverso): per tolleranze e disegno
        descrizione   TEXT NOT NULL DEFAULT '',
        articolo_id   INTEGER REFERENCES articoli(id),
        variante      TEXT,             -- fermavetro / guarnizione_vetro (scelti dal vetro) / apertura del kit
        pezzi         TEXT NOT NULL DEFAULT '1',
        misura        TEXT,             -- lunghezza del pezzo, larghezza del vetro, metri della guarnizione (mm)
        misura2       TEXT,             -- altezza del vetro
        angolo        INTEGER,
        parte         TEXT,             -- sup / inf (vetri e fermavetri con traverso)
        condizione    TEXT,
        da_verificare INTEGER NOT NULL DEFAULT 0,
        nota          TEXT);
    CREATE TABLE IF NOT EXISTS serie_varianti (
        id            INTEGER PRIMARY KEY,
        serie_id      INTEGER NOT NULL REFERENCES serie(id),
        tipo          TEXT NOT NULL,
        articolo_id   INTEGER NOT NULL REFERENCES articoli(id),
        sp_min        REAL,
        sp_max        REAL,
        da_verificare INTEGER NOT NULL DEFAULT 0,
        nota          TEXT);
    CREATE TABLE IF NOT EXISTS vetri (
        id           INTEGER PRIMARY KEY,
        articolo_id  INTEGER NOT NULL UNIQUE REFERENCES articoli(id),
        catalogo_id  INTEGER REFERENCES cataloghi(id),
        composizione TEXT,
        spessore_mm  REAL,
        ug           REAL,
        rw           REAL,
        kg_m2        REAL,
        psi          REAL,             -- trasmittanza lineare del distanziatore (W/mK)
        minimo_m2    REAL NOT NULL DEFAULT 0,
        attivo       INTEGER NOT NULL DEFAULT 1,
        note         TEXT);
    CREATE TABLE IF NOT EXISTS kit (
        id          INTEGER PRIMARY KEY,
        catalogo_id INTEGER REFERENCES cataloghi(id),
        nome        TEXT NOT NULL,
        ferramenta  TEXT,              -- camera_europea / nastro: vuoto = qualsiasi
        apertura    TEXT NOT NULL,
        h_min REAL, h_max REAL, l_min REAL, l_max REAL,   -- misure dell'anta (mm)
        attivo      INTEGER NOT NULL DEFAULT 1,
        note        TEXT);
    CREATE TABLE IF NOT EXISTS righe_kit (
        id          INTEGER PRIMARY KEY,
        kit_id      INTEGER NOT NULL REFERENCES kit(id) ON DELETE CASCADE,
        articolo_id INTEGER REFERENCES articoli(id),
        descrizione TEXT,
        quantita    REAL NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS colori (
        id                INTEGER PRIMARY KEY,
        catalogo_id       INTEGER REFERENCES cataloghi(id),
        codice            TEXT NOT NULL,
        nome              TEXT NOT NULL,
        sovrapprezzo_tipo TEXT NOT NULL DEFAULT 'pct',
        valore            REAL NOT NULL DEFAULT 0,
        attivo            INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS tipologie (
        id        INTEGER PRIMARY KEY,
        nome      TEXT NOT NULL,
        schema_id INTEGER REFERENCES schemi(id),
        struttura TEXT,
        note      TEXT,
        attiva    INTEGER NOT NULL DEFAULT 1);
    CREATE INDEX IF NOT EXISTS ix_righe_schema ON righe_schema(schema_id, ordine);
    """)
    # sistema di ferramenta (es. "Giesse Futura 3D R"): si sceglie nel serramento; portata dell'anta
    _colonna(conn, "kit", "sistema", "TEXT")
    _colonna(conn, "kit", "peso_max", "REAL")
    # righe del kit: pezzo o asta da tagliare (misura = formula), valida solo per certe misure dell'anta
    _colonna(conn, "righe_kit", "tipo", "TEXT NOT NULL DEFAULT 'accessorio'")
    _colonna(conn, "righe_kit", "misura", "TEXT")
    for c in ("h_min", "h_max", "l_min", "l_max"):
        _colonna(conn, "righe_kit", c, "REAL")
    _colonna(conn, "righe_kit", "da_verificare", "INTEGER NOT NULL DEFAULT 0")
    _colonna(conn, "righe_kit", "lato", "TEXT")        # sx / dx: solo per le ante con le cerniere da quel lato
    # chi vende il catalogo: piu' fornitori per catalogo e piu' cataloghi per fornitore
    conn.execute("""CREATE TABLE IF NOT EXISTS cataloghi_fornitori (
        id           INTEGER PRIMARY KEY,
        catalogo_id  INTEGER NOT NULL REFERENCES cataloghi(id) ON DELETE CASCADE,
        fornitore_id INTEGER NOT NULL REFERENCES fornitori(id),
        note         TEXT,
        UNIQUE (catalogo_id, fornitore_id))""")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_cataloghi_fornitori_f ON cataloghi_fornitori(fornitore_id)")
    _colonna(conn, "cataloghi", "marca", "TEXT")
    conn.commit()
    _togli_fornitore_dal_catalogo(conn)
    correggi_produttore(conn)


def _togli_fornitore_dal_catalogo(conn) -> None:
    """Database di prima: il catalogo aveva un solo fornitore (cataloghi.fornitore_id). Il fornitore passa in
    cataloghi_fornitori, diventa la marca se manca, e la colonna si toglie (un solo posto per questo dato).
    SQLite non toglie una colonna con un riferimento: si ricrea la tabella con le stesse righe e gli stessi id."""
    colonne = [r[1] for r in conn.execute("PRAGMA table_info(cataloghi)")]
    if "fornitore_id" not in colonne:
        return
    conn.execute("INSERT OR IGNORE INTO cataloghi_fornitori (catalogo_id, fornitore_id) "
                 "SELECT id, fornitore_id FROM cataloghi WHERE fornitore_id IS NOT NULL")
    conn.execute("UPDATE cataloghi SET marca = (SELECT nome FROM fornitori f WHERE f.id = cataloghi.fornitore_id) "
                 "WHERE marca IS NULL AND fornitore_id IS NOT NULL")
    conn.commit()
    tenute = [c for c in colonne if c != "fornitore_id"]
    base = {"id": "INTEGER PRIMARY KEY", "nome": "TEXT NOT NULL", "marca": "TEXT", "anno": "INTEGER",
            "versione": "TEXT", "tipo": "TEXT NOT NULL DEFAULT 'sistema'", "file_nome": "TEXT",
            "caricamento_id": "INTEGER REFERENCES caricamenti(id)", "note": "TEXT",
            "attivo": "INTEGER NOT NULL DEFAULT 1",
            "inserito_il": "TEXT NOT NULL DEFAULT (datetime('now','localtime'))"}
    definizioni = ", ".join(f'"{c}" {base.get(c, "TEXT")}' for c in tenute)
    elenco_col = ", ".join(f'"{c}"' for c in tenute)
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        with conn:
            conn.execute(f"CREATE TABLE cataloghi_nuova ({definizioni})")
            conn.execute(f"INSERT INTO cataloghi_nuova ({elenco_col}) SELECT {elenco_col} FROM cataloghi")
            conn.execute("DROP TABLE cataloghi")          # con la tabella vanno via anche i suoi trigger
            conn.execute("ALTER TABLE cataloghi_nuova RENAME TO cataloghi")
            if conn.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("riferimenti rotti dopo la modifica della tabella cataloghi")
    finally:
        conn.execute("PRAGMA foreign_keys = ON")


# ------------------------------------------------------------------ lettura

def elenco(conn, *, fornitore_id: int | None = None, anche_disattivi: bool = True) -> list[dict]:
    sql = ("SELECT c.*, (SELECT COUNT(*) FROM serie s WHERE s.catalogo_id = c.id) AS n_serie, "
           "(SELECT COUNT(*) FROM schemi sc JOIN serie s ON s.id = sc.serie_id WHERE s.catalogo_id = c.id) AS n_schemi, "
           "(SELECT COUNT(*) FROM righe_schema r JOIN schemi sc ON sc.id = r.schema_id JOIN serie s ON s.id = sc.serie_id "
           " WHERE s.catalogo_id = c.id AND r.da_verificare = 1) + (SELECT COUNT(*) FROM righe_kit rk "
           " JOIN kit k ON k.id = rk.kit_id WHERE k.catalogo_id = c.id AND rk.da_verificare = 1) AS da_verificare, "
           "(SELECT COUNT(*) FROM kit k WHERE k.catalogo_id = c.id) AS n_kit, "
           "(SELECT COUNT(*) FROM documenti_catalogo d WHERE d.catalogo_id = c.id) AS n_pdf, "
           "(SELECT MAX(d.id) FROM documenti_catalogo d WHERE d.catalogo_id = c.id) AS pdf_id "
           "FROM cataloghi c WHERE 1=1 ")
    par: list = []
    if fornitore_id:
        sql += "AND EXISTS (SELECT 1 FROM cataloghi_fornitori cf WHERE cf.catalogo_id = c.id AND cf.fornitore_id = ?) "
        par.append(fornitore_id)
    if not anche_disattivi:
        sql += "AND c.attivo = 1 "
    out = [dict(r) for r in conn.execute(sql + "ORDER BY c.attivo DESC, c.nome, c.versione DESC, c.id", par)]
    per_codice = {r[0]: r[1] for r in conn.execute("SELECT codice, id FROM articoli")}
    for r in out:
        arts = articoli_del_catalogo(conn, r["id"], per_codice)
        prezzi = prezzi_dei_fornitori(conn, r["id"], arts)
        r["n_articoli"] = len(arts)
        # ogni fornitore con i suoi dati: nell'elenco va su una riga sua, sotto lo stesso catalogo
        r["fornitori"] = [dict(fo) | prezzi.get(fo["id"], {}) for fo in fornitori_di(conn, r["id"])]
    return out


def catalogo(conn, cid: int):
    return conn.execute("SELECT * FROM cataloghi WHERE id = ?", (cid,)).fetchone()


def fornitori_di(conn, catalogo_id: int) -> list[sqlite3.Row]:
    """Chi vende il catalogo."""
    return conn.execute("SELECT f.id, f.nome, f.attivo, cf.note FROM cataloghi_fornitori cf "
                        "JOIN fornitori f ON f.id = cf.fornitore_id WHERE cf.catalogo_id = ? ORDER BY cf.id",
                        (catalogo_id,)).fetchall()


def collega_fornitore(conn, catalogo_id: int, fornitore_id: int) -> None:
    if not conn.execute("SELECT 1 FROM fornitori WHERE id = ?", (fornitore_id,)).fetchone():
        raise ValueError("Fornitore non trovato.")
    with conn:
        conn.execute("INSERT OR IGNORE INTO cataloghi_fornitori (catalogo_id, fornitore_id) VALUES (?, ?)",
                     (catalogo_id, fornitore_id))


def scollega_fornitore(conn, catalogo_id: int, fornitore_id: int) -> None:
    """Il fornitore non vende piu' il catalogo: i suoi prezzi restano negli articoli (storico)."""
    with conn:
        conn.execute("DELETE FROM cataloghi_fornitori WHERE catalogo_id = ? AND fornitore_id = ?",
                     (catalogo_id, fornitore_id))


def serie_di(conn, catalogo_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM serie WHERE catalogo_id = ? ORDER BY nome", (catalogo_id,)).fetchall()


def serie(conn, sid: int):
    return conn.execute("SELECT s.*, c.nome AS catalogo, c.attivo AS catalogo_attivo, c.marca "
                        "FROM serie s JOIN cataloghi c ON c.id = s.catalogo_id WHERE s.id = ?", (sid,)).fetchone()


def serie_attive(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT s.*, c.nome AS catalogo, c.marca FROM serie s "
                        "JOIN cataloghi c ON c.id = s.catalogo_id "
                        "WHERE s.attiva = 1 AND c.attivo = 1 ORDER BY s.nome").fetchall()


def schemi_di(conn, serie_id: int, solo_attivi: bool = False) -> list[sqlite3.Row]:
    return conn.execute("SELECT sc.*, (SELECT COUNT(*) FROM righe_schema r WHERE r.schema_id = sc.id "
                        "AND r.da_verificare = 1) AS da_verificare FROM schemi sc WHERE sc.serie_id = ? "
                        + ("AND sc.attivo = 1 " if solo_attivi else "") + "ORDER BY sc.ordine, sc.id",
                        (serie_id,)).fetchall()


def schema(conn, schema_id: int):
    return conn.execute("SELECT * FROM schemi WHERE id = ?", (schema_id,)).fetchone()


def variabili_schema(sc) -> dict[str, dict]:
    """Variabili in piu' dello schema (es. Ht), con descrizione e valore predefinito."""
    try:
        v = json.loads(sc["variabili"] or "{}")
    except (TypeError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def righe(conn, schema_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT r.*, a.codice, a.descrizione AS articolo_descrizione, a.um, a.peso_kg_m, "
                        "a.lunghezza_barra_m, a.attivo AS articolo_attivo FROM righe_schema r "
                        "LEFT JOIN articoli a ON a.id = r.articolo_id WHERE r.schema_id = ? ORDER BY r.ordine, r.id",
                        (schema_id,)).fetchall()


def varianti(conn, serie_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT v.*, a.codice, a.descrizione AS articolo_descrizione FROM serie_varianti v "
                        "JOIN articoli a ON a.id = v.articolo_id WHERE v.serie_id = ? ORDER BY v.tipo, v.sp_min",
                        (serie_id,)).fetchall()


def vetri_attivi(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT v.*, a.codice, a.descrizione FROM vetri v JOIN articoli a ON a.id = v.articolo_id "
                        "WHERE v.attivo = 1 AND a.attivo = 1 ORDER BY v.spessore_mm, a.codice").fetchall()


def vetro(conn, articolo_id: int | None):
    if not articolo_id:
        return None
    return conn.execute("SELECT v.*, a.codice, a.descrizione FROM vetri v JOIN articoli a ON a.id = v.articolo_id "
                        "WHERE v.articolo_id = ?", (articolo_id,)).fetchone()


def colori(conn, solo_attivi: bool = True) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM colori" + (" WHERE attivo = 1" if solo_attivi else "") + " ORDER BY nome").fetchall()


def kit_per(conn, apertura: str, h: float, l: float, ferramenta: str | None = None,
            sistema: str | None = None):
    """Il kit di ferramenta attivo per apertura, tipo di ferramenta, sistema (es. Giesse Futura 3D R) e misure
    dell'anta (il piu' specifico se ce ne sono piu'). Senza sistema: il primo in ordine di nome."""
    for k in conn.execute(
            "SELECT k.* FROM kit k LEFT JOIN cataloghi c ON c.id = k.catalogo_id WHERE k.attivo = 1 "
            "AND COALESCE(c.attivo, 1) = 1 AND k.apertura = ? AND (k.ferramenta IS NULL OR ? IS NULL "
            "OR k.ferramenta = ?) AND (? IS NULL OR k.sistema = ?) AND (k.h_min IS NULL OR k.h_min <= ?) "
            "AND (k.h_max IS NULL OR k.h_max >= ?) AND (k.l_min IS NULL OR k.l_min <= ?) "
            "AND (k.l_max IS NULL OR k.l_max >= ?) "
            "ORDER BY (k.ferramenta IS NULL), COALESCE(k.sistema, ''), "
            "(COALESCE(k.h_max, 99999) - COALESCE(k.h_min, 0)), k.id",
            (apertura, ferramenta, ferramenta, sistema or None, sistema or None, h, h, l, l)):
        return k
    return None


def sistemi_ferramenta(conn, ferramenta: str | None = None) -> list[str]:
    """I sistemi di ferramenta dei kit attivi (per la scelta nel serramento)."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT k.sistema FROM kit k LEFT JOIN cataloghi c ON c.id = k.catalogo_id WHERE k.attivo = 1 "
        "AND COALESCE(c.attivo, 1) = 1 AND k.sistema IS NOT NULL AND (? IS NULL OR k.ferramenta IS NULL "
        "OR k.ferramenta = ?) ORDER BY k.sistema", (ferramenta, ferramenta))]


def riga_kit_vale(rk, h: float | None, l: float | None) -> bool:
    """Una riga del kit vale solo per le misure d'anta nei suoi limiti (vuoti = sempre)."""
    for v, lo, hi in ((h, rk["h_min"], rk["h_max"]), (l, rk["l_min"], rk["l_max"])):
        if v is None:
            continue
        if (lo is not None and v < lo) or (hi is not None and v > hi):
            return False
    return True


def righe_kit(conn, kit_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT r.*, a.codice, a.descrizione AS articolo_descrizione FROM righe_kit r "
                        "LEFT JOIN articoli a ON a.id = r.articolo_id WHERE r.kit_id = ? ORDER BY r.id",
                        (kit_id,)).fetchall()


RIGA_KIT = ("tipo", "descrizione", "quantita", "misura", "h_min", "h_max", "l_min", "l_max", "lato", "da_verificare")
LATI = {"sx": "Cerniere a sinistra", "dx": "Cerniere a destra"}


def kit_di(conn, catalogo_id: int | None = None) -> list[sqlite3.Row]:
    if catalogo_id:
        return conn.execute("SELECT * FROM kit WHERE catalogo_id = ? ORDER BY sistema, apertura, h_min",
                            (catalogo_id,)).fetchall()
    return conn.execute("SELECT * FROM kit ORDER BY sistema, apertura, h_min").fetchall()


# ------------------------------------------------------------------ controlli

def controlla_schema(conn, schema_id: int) -> list[str]:
    """Formule che non si calcolano e righe senza articolo: da sistemare prima di usare lo schema."""
    sc = schema(conn, schema_id)
    ammesse = set(VARIABILI_BASE) | set(variabili_schema(sc))
    errori = []
    for r in righe(conn, schema_id):
        nome = r["descrizione"] or r["codice"] or f"riga {r['ordine']}"
        for campo in ("pezzi", "misura", "misura2"):
            if r[campo] in (None, ""):
                continue
            e = fo.valida(r[campo], ammesse)
            if e:
                errori.append(f"{nome}: {e}")
        if r["tipo"] == "profilo" and not r["misura"]:
            errori.append(f"{nome}: manca la misura di taglio")
        if r["tipo"] == "vetro" and not (r["misura"] and r["misura2"]):
            errori.append(f"{nome}: servono larghezza e altezza del vetro")
    return errori


# ------------------------------------------------------------------ scrittura

def salva_catalogo(conn, dati: dict, cid: int | None = None) -> int:
    if not (dati.get("nome") or "").strip():
        raise ValueError("Serve il nome del catalogo.")
    vals = ((dati.get("marca") or "").strip() or None, dati["nome"].strip(), dati.get("anno") or None,
            (dati.get("versione") or "").strip() or None, dati.get("tipo") or "sistema",
            (dati.get("note") or "").strip() or None)
    if cid:
        conn.execute("UPDATE cataloghi SET marca = ?, nome = ?, anno = ?, versione = ?, tipo = ?, note = ? "
                     "WHERE id = ?", vals + (cid,))
    else:
        cid = conn.execute("INSERT INTO cataloghi (marca, nome, anno, versione, tipo, note) "
                           "VALUES (?,?,?,?,?,?)", vals).lastrowid
    if dati.get("fornitore_id"):
        conn.execute("INSERT OR IGNORE INTO cataloghi_fornitori (catalogo_id, fornitore_id) VALUES (?, ?)",
                     (cid, dati["fornitore_id"]))
    conn.commit()
    return cid


def imposta_attivo(conn, tabella: str, rid: int, attivo: bool) -> None:
    col = {"cataloghi": "attivo", "serie": "attiva", "schemi": "attivo", "vetri": "attivo", "kit": "attivo",
           "colori": "attivo", "tipologie": "attiva"}[tabella]
    conn.execute(f"UPDATE {tabella} SET {col} = ? WHERE id = ?", (1 if attivo else 0, rid))
    conn.commit()


def salva_parametri_serie(conn, sid: int, valori: dict) -> None:
    campi = [c for c, _, _ in PARAMETRI_SERIE] + ["nome", "materiale", "angoli_stampati", "note"]
    agg = {k: v for k, v in valori.items() if k in campi}
    if not agg:
        return
    conn.execute(f"UPDATE serie SET {', '.join(k + ' = ?' for k in agg)} WHERE id = ?", list(agg.values()) + [sid])
    conn.commit()


def salva_righe_schema(conn, schema_id: int, righe_form: list[dict]) -> None:
    """Righe modificate dalla pagina del catalogo; 'elimina' toglie la riga, id None ne aggiunge una."""
    for i, r in enumerate(righe_form):
        if r.get("elimina"):
            if r.get("id"):
                conn.execute("DELETE FROM righe_schema WHERE id = ? AND schema_id = ?", (r["id"], schema_id))
            continue
        vals = (r.get("tipo") or "profilo", r.get("gruppo") or "altro", r.get("direzione") or None,
                (r.get("descrizione") or "").strip(), r.get("articolo_id") or None, r.get("variante") or None,
                (str(r.get("pezzi") or "1")).strip(), (r.get("misura") or "").strip() or None,
                (r.get("misura2") or "").strip() or None, r.get("angolo") or None, r.get("parte") or None,
                r.get("condizione") or None, 1 if r.get("da_verificare") else 0, (r.get("nota") or "").strip() or None,
                r.get("ordine", i))
        if r.get("id"):
            conn.execute("UPDATE righe_schema SET tipo = ?, gruppo = ?, direzione = ?, descrizione = ?, articolo_id = ?, "
                         "variante = ?, pezzi = ?, misura = ?, misura2 = ?, angolo = ?, parte = ?, condizione = ?, "
                         "da_verificare = ?, nota = ?, ordine = ? WHERE id = ? AND schema_id = ?",
                         vals + (r["id"], schema_id))
        else:
            conn.execute("INSERT INTO righe_schema (tipo, gruppo, direzione, descrizione, articolo_id, variante, pezzi, "
                         "misura, misura2, angolo, parte, condizione, da_verificare, nota, ordine, schema_id) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vals + (schema_id,))
    conn.commit()


def conferma_schema(conn, schema_id: int) -> None:
    """L'utente ha controllato lo schema con il catalogo: tolgo i 'da verificare'."""
    conn.execute("UPDATE righe_schema SET da_verificare = 0 WHERE schema_id = ?", (schema_id,))
    conn.execute("UPDATE schemi SET verificato = 1 WHERE id = ?", (schema_id,))
    conn.commit()


def _id_articolo(conn, codice: str | None, obbligatorio: bool = True) -> int | None:
    codice = (codice or "").strip()
    if not codice:
        if obbligatorio:
            raise ValueError("Manca il codice dell'articolo.")
        return None
    r = conn.execute("SELECT id FROM articoli WHERE codice = ?", (codice,)).fetchone()
    if r is None:
        raise ValueError(f"L'articolo {codice} non esiste: crealo in Articoli o caricalo con il catalogo.")
    return r["id"]


def salva_varianti(conn, serie_id: int, righe_form: list[dict]) -> None:
    """Fermavetri e guarnizioni del vetro della serie, con gli spessori del vetro (vuoti = solo scelta a mano)."""
    with conn:
        for r in righe_form:
            if r.get("elimina") and r.get("id"):
                conn.execute("DELETE FROM serie_varianti WHERE id = ? AND serie_id = ?", (r["id"], serie_id))
                continue
            if r.get("elimina") or not (r.get("codice") or "").strip():
                continue
            if r.get("tipo") not in VARIANTI:
                raise ValueError("Tipo di variante non valido.")
            sp_min, sp_max = fo.numero(r.get("sp_min")), fo.numero(r.get("sp_max"))
            if (sp_min is None) != (sp_max is None) or (sp_min is not None and sp_min > sp_max):
                raise ValueError(f"{r['codice']}: indica lo spessore minimo e massimo del vetro (o nessuno dei due).")
            vals = (r["tipo"], _id_articolo(conn, r["codice"]), sp_min, sp_max, 1 if r.get("da_verificare") else 0,
                    (r.get("nota") or "").strip() or None)
            if r.get("id"):
                conn.execute("UPDATE serie_varianti SET tipo = ?, articolo_id = ?, sp_min = ?, sp_max = ?, "
                             "da_verificare = ?, nota = ? WHERE id = ? AND serie_id = ?", vals + (r["id"], serie_id))
            else:
                conn.execute("INSERT INTO serie_varianti (tipo, articolo_id, sp_min, sp_max, da_verificare, nota, "
                             "serie_id) VALUES (?,?,?,?,?,?,?)", vals + (serie_id,))


def salva_vetro(conn, dati: dict, catalogo_id: int | None = None) -> int:
    """Scheda tecnica di un vetro (l'articolo esiste gia' o si crea, in m2)."""
    codice = (dati.get("codice") or "").strip()
    if not codice:
        raise ValueError("Serve il codice del vetro.")
    art = conn.execute("SELECT id FROM articoli WHERE codice = ?", (codice,)).fetchone()
    with conn:
        if art is None:
            aid = conn.execute("INSERT INTO articoli (codice, descrizione, famiglia, um, fornitore_id) VALUES "
                               "(?,?,?,?,?)", (codice, dati.get("composizione") or "", "riempimento", "m2",
                                               dati.get("fornitore_id"))).lastrowid
        else:
            aid = art["id"]
        vals = [dati.get("composizione") or None] + [fo.numero(dati.get(k)) for k in
                                                     ("spessore_mm", "ug", "rw", "kg_m2", "psi")]
        vals.append(fo.numero(dati.get("minimo_m2")) or 0)
        conn.execute("INSERT INTO vetri (articolo_id, catalogo_id, composizione, spessore_mm, ug, rw, kg_m2, psi, "
                     "minimo_m2) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(articolo_id) DO UPDATE SET "
                     "catalogo_id = COALESCE(excluded.catalogo_id, catalogo_id), composizione = excluded.composizione, "
                     "spessore_mm = excluded.spessore_mm, ug = excluded.ug, rw = excluded.rw, kg_m2 = excluded.kg_m2, "
                     "psi = excluded.psi, minimo_m2 = excluded.minimo_m2", [aid, catalogo_id] + vals)
    return aid


def vetri_di(conn, catalogo_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT v.*, a.codice, a.descrizione FROM vetri v JOIN articoli a ON a.id = v.articolo_id "
                        "WHERE v.catalogo_id = ? ORDER BY v.spessore_mm, a.codice", (catalogo_id,)).fetchall()


def colori_di(conn, catalogo_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM colori WHERE catalogo_id = ? ORDER BY nome", (catalogo_id,)).fetchall()


def salva_colore(conn, dati: dict, catalogo_id: int | None, colore_id: int | None = None) -> int:
    if not (dati.get("codice") or "").strip() or not (dati.get("nome") or "").strip():
        raise ValueError("Servono codice e nome del colore.")
    if (dati.get("sovrapprezzo_tipo") or "pct") not in SOVRAPPREZZI:
        raise ValueError("Tipo di sovrapprezzo non valido.")
    vals = (dati["codice"].strip(), dati["nome"].strip(), dati.get("sovrapprezzo_tipo") or "pct",
            fo.numero(dati.get("valore")) or 0)
    with conn:
        if colore_id:
            conn.execute("UPDATE colori SET codice = ?, nome = ?, sovrapprezzo_tipo = ?, valore = ? WHERE id = ?",
                         vals + (colore_id,))
        else:
            colore_id = conn.execute("INSERT INTO colori (codice, nome, sovrapprezzo_tipo, valore, catalogo_id) "
                                     "VALUES (?,?,?,?,?)", vals + (catalogo_id,)).lastrowid
    return colore_id


def articolo_per_codice(conn, codice: str | None):
    if not codice:
        return None
    return conn.execute("SELECT * FROM articoli WHERE codice = ?", (codice.strip(),)).fetchone()


def imposta_prezzo_serie(conn, sid: int, prezzo_kg: float, valido_dal: str | None = None,
                         fornitore_id: int | None = None) -> int:
    """Prezzo dell'alluminio a kg per tutti i profili della serie, del fornitore indicato
    (se manca: il primo che vende il catalogo)."""
    se = serie(conn, sid)
    if fornitore_id is None:
        primo = fornitori_di(conn, se["catalogo_id"])
        fornitore_id = primo[0]["id"] if primo else None
    ids = [r[0] for r in conn.execute(
        "SELECT DISTINCT a.id FROM articoli a WHERE a.famiglia = 'profilo' AND a.id IN ("
        "SELECT r.articolo_id FROM righe_schema r JOIN schemi sc ON sc.id = r.schema_id WHERE sc.serie_id = ? "
        "UNION SELECT v.articolo_id FROM serie_varianti v WHERE v.serie_id = ?)", (sid, sid))]
    if not ids:
        return 0
    dal = valido_dal or date.today().isoformat()
    car = s.registra_caricamento(conn, "listino", dal, note=f"€/kg serie {se['nome']}")
    for aid in ids:
        conn.execute("INSERT INTO prezzi (articolo_id, fornitore_id, prezzo, um_prezzo, valido_dal, caricamento_id) "
                     "VALUES (?,?,?,?,?,?)", (aid, fornitore_id, prezzo_kg, "kg", dal, car))
    conn.commit()
    return len(ids)


# ------------------------------------------------------- import di un catalogo (dati strutturati)

def _assicura_articolo(conn, a: dict, fornitore_id: int | None, barra_m: float | None, esito: dict) -> int:
    codice = str(a["codice"]).strip()
    esistente = conn.execute("SELECT * FROM articoli WHERE codice = ?", (codice,)).fetchone()
    famiglia = a.get("famiglia") or "altro"
    um = a.get("um") or ("barre" if famiglia == "profilo" else "m" if famiglia == "guarnizione" else
                         "m2" if famiglia == "riempimento" else "pz")
    if esistente is None:
        aid = conn.execute(
            "INSERT INTO articoli (codice, descrizione, famiglia, um, peso_kg_m, lunghezza_barra_m, fornitore_id, "
            "sistema, serie) VALUES (?,?,?,?,?,?,?,?,?)",
            (codice, a.get("descrizione") or "", famiglia, um, a.get("kg_m"),
             a.get("barra_m") or (barra_m if famiglia == "profilo" else None), fornitore_id,
             a.get("sistema"), a.get("serie"))).lastrowid
        esito["articoli_nuovi"] += 1
    else:
        aid = esistente["id"]
        # completo solo i campi vuoti: quello che c'e' gia' in Articoli vince
        conn.execute("UPDATE articoli SET descrizione = COALESCE(NULLIF(descrizione, ''), ?), "
                     "peso_kg_m = COALESCE(peso_kg_m, ?), lunghezza_barra_m = COALESCE(lunghezza_barra_m, ?), "
                     "fornitore_id = COALESCE(fornitore_id, ?), sistema = COALESCE(sistema, ?), "
                     "serie = COALESCE(serie, ?) WHERE id = ?",
                     (a.get("descrizione") or "", a.get("kg_m"),
                      a.get("barra_m") or (barra_m if famiglia == "profilo" else None),
                      fornitore_id, a.get("sistema"), a.get("serie"), aid))
        esito["articoli_collegati"] += 1
    if a.get("prezzo") not in (None, ""):
        p = fo.numero(a["prezzo"])
        gia = conn.execute("SELECT 1 FROM prezzi WHERE articolo_id = ? AND caricamento_id = ?",
                           (aid, esito["caricamento_id"])).fetchone()
        if p is not None and not gia:
            conn.execute("INSERT INTO prezzi (articolo_id, fornitore_id, prezzo, um_prezzo, valido_dal, caricamento_id) "
                         "VALUES (?,?,?,?,?,?)", (aid, fornitore_id, p, a.get("um_prezzo") or um,
                                                  esito["valido_dal"], esito["caricamento_id"]))
            esito["prezzi"] += 1
    return aid


def anteprima_dati(conn, dati: dict) -> dict:
    """Cosa succede caricando il catalogo, senza salvare: articoli nuovi/esistenti ed errori nelle formule."""
    codici = {str(a["codice"]).strip() for a in dati.get("articoli", []) if a.get("codice")}
    esistenti = {r[0] for r in conn.execute(
        f"SELECT codice FROM articoli WHERE codice IN ({','.join('?' * len(codici))})", list(codici))} if codici else set()
    errori, da_verificare = [], 0
    usati = set()
    for se in dati.get("serie", []):
        for sc in se.get("schemi", []):
            ammesse = set(VARIABILI_BASE) | set((sc.get("variabili") or {}).keys())
            for r in sc.get("righe", []):
                da_verificare += 1 if r.get("da_verificare") else 0
                if r.get("codice"):
                    usati.add(str(r["codice"]).strip())
                for campo in ("pezzi", "misura", "misura2"):
                    if r.get(campo) not in (None, ""):
                        e = fo.valida(str(r[campo]), ammesse)
                        if e:
                            errori.append(f"{se['nome']} · {sc['nome']} · {r.get('descrizione') or r.get('codice')}: {e}")
        for v in se.get("varianti", []):
            usati.add(str(v["codice"]).strip())
    for v in dati.get("vetri", []):
        usati.add(str(v["codice"]).strip())
    for k in dati.get("kit", []):
        if k.get("apertura") not in APERTURE:
            errori.append(f"Kit {k.get('nome')}: apertura «{k.get('apertura')}» non valida")
        if k.get("ferramenta") and k["ferramenta"] not in FERRAMENTE:
            errori.append(f"Kit {k.get('nome')}: ferramenta «{k['ferramenta']}» non valida (camera_europea o nastro)")
        usati.update(str(r["codice"]).strip() for r in k.get("righe", []) if r.get("codice"))
        ammesse_kit = set(VARIABILI_BASE) | set(VARIABILI_KIT) | {"Ht"}
        for r in k.get("righe", []):
            da_verificare += 1 if r.get("da_verificare") else 0
            if r.get("lato") and r["lato"] not in LATI:
                errori.append(f"Kit {k.get('nome')}: lato «{r['lato']}» non valido (sx o dx)")
            if (r.get("tipo") or "accessorio") not in TIPI_RIGA_KIT:
                errori.append(f"Kit {k.get('nome')}: tipo di riga «{r.get('tipo')}» non valido (accessorio o asta)")
            if r.get("misura") not in (None, ""):
                e = fo.valida(str(r["misura"]), ammesse_kit)
                if e:
                    errori.append(f"Kit {k.get('nome')} · {r.get('descrizione') or r.get('codice')}: {e}")
            elif r.get("tipo") == "asta":
                errori.append(f"Kit {k.get('nome')} · {r.get('descrizione')}: l'asta non ha la misura di taglio")
    for se in dati.get("serie", []):
        for sc in se.get("schemi", []):
            if sc.get("ferramenta") and sc["ferramenta"] not in FERRAMENTE:
                errori.append(f"{sc['nome']}: ferramenta «{sc['ferramenta']}» non valida (camera_europea o nastro)")
            for nome, d in (sc.get("variabili") or {}).items():
                pred = d.get("predefinito") if isinstance(d, dict) else None
                if isinstance(pred, str) and fo.valida(pred, set(VARIABILI_BASE)):
                    errori.append(f"{sc['nome']}: valore predefinito di {nome} non valido")
    mancanti = sorted(c for c in usati if c not in codici and c not in esistenti)
    # lo stesso catalogo (nome e versione) caricato da un altro fornitore si aggiorna e si collega anche a lui
    stesso = conn.execute("SELECT id FROM cataloghi WHERE nome = ? AND COALESCE(versione, '') = ?",
                          (dati.get("nome"), dati.get("versione") or "")).fetchone()
    return {"articoli": len(codici), "articoli_esistenti": len(codici & esistenti),
            "articoli_nuovi": len(codici - esistenti), "codici_mancanti": mancanti,
            "serie": [{"nome": se["nome"], "schemi": len(se.get("schemi", [])),
                       "righe": sum(len(sc.get("righe", [])) for sc in se.get("schemi", []))}
                      for se in dati.get("serie", [])],
            "vetri": len(dati.get("vetri", [])), "kit": len(dati.get("kit", [])), "colori": len(dati.get("colori", [])),
            "errori": errori, "da_verificare": da_verificare, "aggiorna_id": stesso["id"] if stesso else None}


def importa_dati(conn, dati: dict, *, fornitore_id: int | None = None, file_nome: str | None = None,
                 valido_dal: str | None = None, marca: str | None = None) -> dict:
    """Crea (o aggiorna, se c'e' gia' lo stesso nome e versione) il catalogo e lo collega al fornitore da cui
    arriva. Tutto in una transazione: se qualcosa non va, non cambia niente. 'marca' e' il produttore corretto
    a mano nell'anteprima: vince su quello dei dati."""
    fornitore_id = fornitore_id or dati.get("fornitore_id")
    dati = {**dati, "fornitore_id": fornitore_id}
    if (marca or "").strip():
        dati["marca"] = marca.strip()
    prova = anteprima_dati(conn, dati)
    if prova["errori"]:
        raise ValueError("Formule da correggere: " + "; ".join(prova["errori"][:5]))
    if prova["codici_mancanti"]:
        raise ValueError("Codici usati nelle distinte ma non presenti tra gli articoli: "
                         + ", ".join(prova["codici_mancanti"][:10]))
    oggi = valido_dal or date.today().isoformat()
    esito = {"articoli_nuovi": 0, "articoli_collegati": 0, "prezzi": 0, "schemi": 0, "righe": 0, "vetri": 0,
             "kit": 0, "colori": 0, "valido_dal": oggi, "aggiornato": bool(prova["aggiorna_id"])}
    with conn:
        car = s.registra_caricamento(conn, "catalogo", oggi, note=f"Catalogo {dati['nome']}")
        conn.execute("UPDATE caricamenti SET file_nome = ? WHERE id = ?", (file_nome, car))
        esito["caricamento_id"] = car
        cid = prova["aggiorna_id"]
        if cid:
            conn.execute("UPDATE cataloghi SET anno = ?, tipo = ?, note = COALESCE(?, note), file_nome = ?, "
                         f"caricamento_id = ?, marca = {'?' if (marca or '').strip() else 'COALESCE(marca, ?)'} "
                         "WHERE id = ?",
                         (dati.get("anno"), dati.get("tipo") or "sistema", dati.get("note"), file_nome, car,
                          dati.get("marca"), cid))
        else:
            cid = conn.execute("INSERT INTO cataloghi (marca, nome, anno, versione, tipo, file_nome, "
                               "caricamento_id, note) VALUES (?,?,?,?,?,?,?,?)",
                               (dati.get("marca"), dati["nome"], dati.get("anno"), dati.get("versione"),
                                dati.get("tipo") or "sistema", file_nome, car, dati.get("note"))).lastrowid
        if fornitore_id:
            conn.execute("INSERT OR IGNORE INTO cataloghi_fornitori (catalogo_id, fornitore_id) VALUES (?, ?)",
                         (cid, fornitore_id))
        esito["catalogo_id"] = cid
        barra = next((se.get("barra_m") for se in dati.get("serie", []) if se.get("barra_m")), None)
        ids = {}
        for a in dati.get("articoli", []):
            ids[str(a["codice"]).strip()] = _assicura_articolo(conn, a, fornitore_id, barra, esito)

        def art(codice):
            if not codice:
                return None
            codice = str(codice).strip()
            if codice not in ids:
                r = conn.execute("SELECT id FROM articoli WHERE codice = ?", (codice,)).fetchone()
                ids[codice] = r["id"]
            return ids[codice]

        for se in dati.get("serie", []):
            campi = {c: se.get(c) for c, _, _ in PARAMETRI_SERIE if se.get(c) is not None}
            campi.update({k: se[k] for k in ("materiale", "angoli_stampati", "note") if se.get(k) is not None})
            r = conn.execute("SELECT id FROM serie WHERE catalogo_id = ? AND nome = ?", (cid, se["nome"])).fetchone()
            if r:
                sid = r["id"]
                if campi:
                    conn.execute(f"UPDATE serie SET {', '.join(k + ' = ?' for k in campi)} WHERE id = ?",
                                 list(campi.values()) + [sid])
            else:
                cols = ["catalogo_id", "nome"] + list(campi)
                sid = conn.execute(f"INSERT INTO serie ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                   [cid, se["nome"]] + list(campi.values())).lastrowid
            if "varianti" in se:
                conn.execute("DELETE FROM serie_varianti WHERE serie_id = ?", (sid,))
                for v in se["varianti"]:
                    conn.execute("INSERT INTO serie_varianti (serie_id, tipo, articolo_id, sp_min, sp_max, "
                                 "da_verificare, nota) VALUES (?,?,?,?,?,?,?)",
                                 (sid, v["tipo"], art(v["codice"]), v.get("sp_min"), v.get("sp_max"),
                                  1 if v.get("da_verificare") else 0, v.get("nota")))
            for i, sc in enumerate(se.get("schemi", [])):
                var = json.dumps(sc.get("variabili") or {}, ensure_ascii=False)
                r = conn.execute("SELECT id FROM schemi WHERE serie_id = ? AND nome = ?", (sid, sc["nome"])).fetchone()
                vals = (sc.get("prodotto") or "finestra", int(sc.get("n_ante") or 1), sc.get("apertura") or "interna",
                        sc.get("ferramenta") or None, var, sc.get("pagina"), sc.get("note"), sc.get("ordine", i))
                if r:
                    scid = r["id"]
                    conn.execute("UPDATE schemi SET prodotto = ?, n_ante = ?, apertura = ?, ferramenta = ?, variabili = ?, "
                                 "pagina = ?, note = ?, ordine = ?, verificato = 0 WHERE id = ?", vals + (scid,))
                    conn.execute("DELETE FROM righe_schema WHERE schema_id = ?", (scid,))
                else:
                    scid = conn.execute("INSERT INTO schemi (prodotto, n_ante, apertura, ferramenta, variabili, pagina, "
                                        "note, ordine, serie_id, nome) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                        vals + (sid, sc["nome"])).lastrowid
                esito["schemi"] += 1
                for j, rr in enumerate(sc.get("righe", [])):
                    conn.execute(
                        "INSERT INTO righe_schema (schema_id, ordine, tipo, gruppo, direzione, descrizione, articolo_id, "
                        "variante, pezzi, misura, misura2, angolo, parte, condizione, da_verificare, nota) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (scid, j, rr.get("tipo") or "profilo", rr.get("gruppo") or "altro", rr.get("direzione"),
                         rr.get("descrizione") or "", art(rr.get("codice")), rr.get("variante"),
                         str(rr.get("pezzi") if rr.get("pezzi") not in (None, "") else 1), rr.get("misura"),
                         rr.get("misura2"), rr.get("angolo"), rr.get("parte"), rr.get("condizione"),
                         1 if rr.get("da_verificare") else 0, rr.get("nota")))
                    esito["righe"] += 1
        for v in dati.get("vetri", []):
            aid = art(v["codice"])
            conn.execute("INSERT INTO vetri (articolo_id, catalogo_id, composizione, spessore_mm, ug, rw, kg_m2, psi, "
                         "minimo_m2, note) VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT(articolo_id) DO UPDATE SET "
                         "catalogo_id = excluded.catalogo_id, composizione = excluded.composizione, "
                         "spessore_mm = excluded.spessore_mm, ug = excluded.ug, rw = excluded.rw, kg_m2 = excluded.kg_m2, "
                         "psi = excluded.psi, minimo_m2 = excluded.minimo_m2, note = excluded.note",
                         (aid, cid, v.get("composizione"), v.get("spessore_mm"), v.get("ug"), v.get("rw"),
                          v.get("kg_m2"), v.get("psi"), v.get("minimo_m2") or 0, v.get("note")))
            esito["vetri"] += 1
        for k in dati.get("kit", []):
            r = conn.execute("SELECT id FROM kit WHERE catalogo_id = ? AND nome = ?", (cid, k["nome"])).fetchone()
            vals = (k["apertura"], k.get("ferramenta") or None, k.get("sistema") or None, k.get("h_min"),
                    k.get("h_max"), k.get("l_min"), k.get("l_max"), k.get("peso_max"), k.get("note"))
            if r:
                kid = r["id"]
                conn.execute("UPDATE kit SET apertura = ?, ferramenta = ?, sistema = ?, h_min = ?, h_max = ?, "
                             "l_min = ?, l_max = ?, peso_max = ?, note = ? WHERE id = ?", vals + (kid,))
                conn.execute("DELETE FROM righe_kit WHERE kit_id = ?", (kid,))
            else:
                kid = conn.execute("INSERT INTO kit (apertura, ferramenta, sistema, h_min, h_max, l_min, l_max, "
                                   "peso_max, note, catalogo_id, nome) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                                   vals + (cid, k["nome"])).lastrowid
            for rk in k.get("righe", []):
                conn.execute("INSERT INTO righe_kit (kit_id, articolo_id, tipo, descrizione, quantita, misura, h_min, "
                             "h_max, l_min, l_max, lato, da_verificare) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                             (kid, art(rk.get("codice")), rk.get("tipo") or "accessorio", rk.get("descrizione"),
                              rk.get("quantita") or 1, rk.get("misura") or None, rk.get("h_min"), rk.get("h_max"),
                              rk.get("l_min"), rk.get("l_max"), rk.get("lato") or None,
                              1 if rk.get("da_verificare") else 0))
            esito["kit"] += 1
        for co in dati.get("colori", []):
            r = conn.execute("SELECT id FROM colori WHERE COALESCE(catalogo_id, 0) = ? AND codice = ?",
                             (cid, co["codice"])).fetchone()
            vals = (co["nome"], co.get("sovrapprezzo_tipo") or "pct", co.get("valore") or 0)
            if r:
                conn.execute("UPDATE colori SET nome = ?, sovrapprezzo_tipo = ?, valore = ? WHERE id = ?", vals + (r["id"],))
            else:
                conn.execute("INSERT INTO colori (nome, sovrapprezzo_tipo, valore, catalogo_id, codice) VALUES (?,?,?,?,?)",
                             vals + (cid, co["codice"]))
            esito["colori"] += 1
    return esito


# articoli che la struttura del catalogo :c usa (distinte, fermavetri e guarnizioni, kit, vetri)
_USATI = """
    SELECT r.articolo_id FROM righe_schema r JOIN schemi sc ON sc.id = r.schema_id
      JOIN serie s ON s.id = sc.serie_id WHERE s.catalogo_id = :c
    UNION SELECT v.articolo_id FROM serie_varianti v JOIN serie s ON s.id = v.serie_id WHERE s.catalogo_id = :c
    UNION SELECT rk.articolo_id FROM righe_kit rk JOIN kit k ON k.id = rk.kit_id WHERE k.catalogo_id = :c
    UNION SELECT articolo_id FROM vetri WHERE catalogo_id = :c"""


def articoli_usati(conn, catalogo_id: int) -> list[sqlite3.Row]:
    """Articoli che il catalogo usa (distinte, fermavetri, kit, vetri), con l'ultimo prezzo registrato."""
    return conn.execute(f"""
        WITH usati(id) AS ({_USATI})
        SELECT a.id, a.codice, a.descrizione, a.famiglia, a.um,
               (SELECT p.prezzo FROM prezzi p WHERE p.articolo_id = a.id ORDER BY p.valido_dal DESC, p.id DESC LIMIT 1) AS prezzo,
               (SELECT p.um_prezzo FROM prezzi p WHERE p.articolo_id = a.id ORDER BY p.valido_dal DESC, p.id DESC LIMIT 1) AS um_prezzo,
               (SELECT p.valido_dal FROM prezzi p WHERE p.articolo_id = a.id ORDER BY p.valido_dal DESC, p.id DESC LIMIT 1) AS prezzo_dal
        FROM articoli a JOIN usati u ON u.id = a.id ORDER BY a.famiglia, a.codice""", {"c": catalogo_id}).fetchall()


def importa_codici(conn, catalogo_id: int, righe: list[dict]) -> dict:
    """Aggiunge ad Articoli i codici scelti tra quelli trovati nel PDF del catalogo. I codici che ci sono
    gia' restano come sono (si completano solo i campi vuoti), come per l'import del catalogo."""
    cat = catalogo(conn, catalogo_id)
    if cat is None:
        raise ValueError("Catalogo non trovato.")
    forn = fornitori_di(conn, catalogo_id)
    esito = {"articoli_nuovi": 0, "articoli_collegati": 0, "prezzi": 0, "caricamento_id": None, "valido_dal": None}
    with conn:
        for r in righe:
            codice = (r.get("codice") or "").strip()
            if not codice:
                continue
            famiglia = r.get("famiglia") if r.get("famiglia") in FAMIGLIE_CODICI else "accessorio"
            _assicura_articolo(conn, {"codice": codice, "descrizione": (r.get("descrizione") or "").strip(),
                                      "famiglia": famiglia, "sistema": cat["nome"]},
                               forn[0]["id"] if forn else None, None, esito)
    return {"nuovi": esito["articoli_nuovi"], "gia_presenti": esito["articoli_collegati"]}


FAMIGLIE_CODICI = {"accessorio": "Accessorio / ferramenta", "profilo": "Profilo", "guarnizione": "Guarnizione",
                   "riempimento": "Vetro / pannello", "altro": "Altro"}


def asta_serie(conn, serie_id: int):
    """L'asta di collegamento della ferramenta della serie (si taglia a misura nei kit)."""
    return conn.execute("SELECT v.*, a.codice, a.descrizione FROM serie_varianti v JOIN articoli a ON a.id = v.articolo_id "
                        "WHERE v.serie_id = ? AND v.tipo = 'asta' ORDER BY v.id LIMIT 1", (serie_id,)).fetchone()


def imposta_asta(conn, serie_id: int, codice: str | None) -> None:
    """Una sola asta per serie: il codice vuoto la toglie."""
    codice = (codice or "").strip()
    aid = _id_articolo(conn, codice) if codice else None
    with conn:
        attuale = asta_serie(conn, serie_id)
        if aid is None:
            conn.execute("DELETE FROM serie_varianti WHERE serie_id = ? AND tipo = 'asta'", (serie_id,))
        elif attuale is None:
            conn.execute("INSERT INTO serie_varianti (serie_id, tipo, articolo_id) VALUES (?, 'asta', ?)", (serie_id, aid))
        elif attuale["articolo_id"] != aid:
            conn.execute("UPDATE serie_varianti SET articolo_id = ? WHERE id = ?", (aid, attuale["id"]))


def dati_inclusi() -> list[dict]:
    """Cataloghi letti dai PDF e preparati con il programma (da verificare prima dell'uso)."""
    out = []
    for f in sorted(CARTELLA_DATI.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        out.append({"file": f.name, "nome": d["nome"], "versione": d.get("versione"), "anno": d.get("anno"),
                    "note": d.get("note")})
    return out


def dati_incluso(nome_file: str) -> dict:
    """I dati di un catalogo gia' convertito (solo dalla cartella dei dati inclusi)."""
    f = CARTELLA_DATI / Path(nome_file).name
    if not f.exists() or f.suffix != ".json":
        raise ValueError("Catalogo non trovato.")
    return json.loads(f.read_text(encoding="utf-8"))


def carica_incluso(conn, nome_file: str, fornitore_id: int | None, marca: str | None = None) -> dict:
    return importa_dati(conn, dati_incluso(nome_file), fornitore_id=fornitore_id,
                        file_nome=Path(nome_file).name, marca=marca)


# ---------------------------------------------- articoli e prezzi dei fornitori, copie doppie, eliminazione

_SCHEMI = "SELECT sc.id FROM schemi sc JOIN serie s ON s.id = sc.serie_id WHERE s.catalogo_id = :c"
_COLORI = "SELECT id FROM colori WHERE catalogo_id = :c"


def _codici_nei_pdf(conn, catalogo_id: int) -> set[str]:
    out: set[str] = set()
    for (js,) in conn.execute("SELECT p.codici FROM pagine_catalogo p JOIN documenti_catalogo d "
                              "ON d.id = p.documento_id WHERE d.catalogo_id = ?", (catalogo_id,)):
        out.update(json.loads(js or "[]"))
    return out


def articoli_del_catalogo(conn, catalogo_id: int, per_codice: dict[str, int] | None = None) -> set[int]:
    """Gli articoli del catalogo: quelli della sua struttura, quelli collegati ai ritagli del PDF e quelli
    con il codice scritto nel PDF (e gia' in Articoli)."""
    ids = {r[0] for r in conn.execute(_USATI, {"c": catalogo_id}) if r[0] is not None}
    ids |= {r[0] for r in conn.execute(
        "SELECT i.articolo_id FROM immagini_catalogo i JOIN documenti_catalogo d ON d.id = i.documento_id "
        "WHERE d.catalogo_id = ? AND i.articolo_id IS NOT NULL", (catalogo_id,))}
    codici = _codici_nei_pdf(conn, catalogo_id)
    if codici:
        if per_codice is None:
            per_codice = {r[0]: r[1] for r in conn.execute("SELECT codice, id FROM articoli")}
        ids |= {per_codice[c] for c in codici if c in per_codice}
    return ids


def prezzi_dei_fornitori(conn, catalogo_id: int, articoli: set[int] | None = None) -> dict[int, dict]:
    """Per ogni fornitore del catalogo: quanti articoli del catalogo hanno un suo prezzo, la data del suo prezzo
    piu' recente e l'ultimo prezzo al kg dei profili (il listino dell'alluminio)."""
    forn = [r["id"] for r in fornitori_di(conn, catalogo_id)]
    if not forn:
        return {}
    if articoli is None:
        articoli = articoli_del_catalogo(conn, catalogo_id)
    out = {f: {"n_prezzi": 0, "ultimo": None, "kg": None} for f in forn}
    q = ",".join("?" * len(forn))
    for r in conn.execute(f"SELECT fornitore_id, articolo_id, MAX(valido_dal) FROM prezzi WHERE fornitore_id IN ({q}) "
                          "GROUP BY fornitore_id, articolo_id", forn):
        if r[1] in articoli:
            x = out[r[0]]
            x["n_prezzi"] += 1
            x["ultimo"] = max(x["ultimo"] or "", r[2] or "") or None
    for r in conn.execute(f"SELECT fornitore_id, articolo_id, prezzo FROM prezzi WHERE fornitore_id IN ({q}) "
                          "AND um_prezzo = 'kg' ORDER BY valido_dal DESC, id DESC", forn):
        if r[1] in articoli and out[r[0]]["kg"] is None:
            out[r[0]]["kg"] = r[2]
    return out


def uso_nei_preventivi(conn, catalogo_id: int) -> dict:
    """Serramenti dei preventivi che usano il catalogo: una sua tipologia, un suo colore o vetro, o un sistema
    di ferramenta che c'e' solo nei suoi kit. E le tipologie salvate fatte con le sue."""
    c = {"c": catalogo_id}
    r = conn.execute(f"""SELECT COUNT(*), COUNT(DISTINCT preventivo_id) FROM posizioni p WHERE
        p.schema_id IN ({_SCHEMI}) OR p.colore_int_id IN ({_COLORI}) OR p.colore_est_id IN ({_COLORI})
        OR p.vetro_id IN (SELECT articolo_id FROM vetri WHERE catalogo_id = :c)
        OR (p.sistema_ferramenta IN (SELECT sistema FROM kit WHERE catalogo_id = :c)
            AND p.sistema_ferramenta NOT IN (SELECT sistema FROM kit WHERE catalogo_id != :c AND sistema IS NOT NULL))""",
                     c).fetchone()
    tip = conn.execute(f"SELECT COUNT(*) FROM tipologie WHERE schema_id IN ({_SCHEMI})", c).fetchone()[0]
    return {"serramenti": r[0], "preventivi": r[1], "tipologie": tip}


def dipendenze_catalogo(conn, catalogo_id: int) -> list[dict]:
    """Dove e' usato il catalogo: se e' usato non si elimina, resta disattivato (come i fornitori con fatture),
    altrimenti i preventivi gia' fatti perderebbero tipologie, colori e vetri."""
    u = uso_nei_preventivi(conn, catalogo_id)
    out = []
    if u["serramenti"]:
        out.append({"n": u["serramenti"], "cosa": ("serramento" if u["serramenti"] == 1 else "serramenti")
                    + f" in {u['preventivi']} " + ("preventivo" if u["preventivi"] == 1 else "preventivi")})
    if u["tipologie"]:
        out.append({"n": u["tipologie"], "cosa": "tipologia salvata" if u["tipologie"] == 1 else "tipologie salvate"})
    return out


def _usi_fuori_dai_cataloghi(conn) -> dict[int, dict[tuple[str, str], int]]:
    """Articolo -> dove e' usato fuori dai cataloghi (magazzino, fatture, commesse, preventivi...)."""
    from .db import riferimenti_a
    from .materiali import TABELLE_CATALOGO, USI_ARTICOLO
    out: dict[int, dict[tuple[str, str], int]] = {}
    for t, col in riferimenti_a(conn, "articoli"):
        if t in TABELLE_CATALOGO or t in ("prezzi", "articoli"):
            continue
        for aid, n in conn.execute(f'SELECT "{col}", COUNT(*) FROM "{t}" WHERE "{col}" IS NOT NULL GROUP BY "{col}"'):
            nomi = USI_ARTICOLO.get(t, (f"riga di {t}", f"righe di {t}"))
            d = out.setdefault(aid, {})
            d[nomi] = d.get(nomi, 0) + n
    return out


def anteprima_elimina_catalogo(conn, catalogo_id: int) -> dict:
    """Cosa succede eliminando il catalogo. Il contenuto (serie, tipologie, kit, vetri, colori, PDF) va via con
    lui, i fornitori restano (perdono solo il collegamento). Gli articoli, se scegli di eliminarli anche loro:
    - usati anche da altri cataloghi: restano attivi per quelli, senza riferimenti a questo;
    - usati in magazzino, fatture, commesse o preventivi: si disattivano (restano nello storico);
    - gli altri: si eliminano con i loro prezzi."""
    cat = catalogo(conn, catalogo_id)
    if cat is None:
        raise ValueError("Catalogo non trovato.")
    c = {"c": catalogo_id}
    conta = lambda sql: conn.execute(sql, c).fetchone()[0]  # noqa: E731
    contenuto = {"serie": conta("SELECT COUNT(*) FROM serie WHERE catalogo_id = :c"),
                 "tipologie": conta(f"SELECT COUNT(*) FROM ({_SCHEMI})"),
                 "kit": conta("SELECT COUNT(*) FROM kit WHERE catalogo_id = :c"),
                 "vetri": conta("SELECT COUNT(*) FROM vetri WHERE catalogo_id = :c"),
                 "colori": conta("SELECT COUNT(*) FROM colori WHERE catalogo_id = :c"),
                 "pdf": conta("SELECT COUNT(*) FROM documenti_catalogo WHERE catalogo_id = :c"),
                 "ritagli": conta("SELECT COUNT(*) FROM immagini_catalogo i JOIN documenti_catalogo d "
                                  "ON d.id = i.documento_id WHERE d.catalogo_id = :c")}
    per_codice = {r[0]: r[1] for r in conn.execute("SELECT codice, id FROM articoli")}
    miei = articoli_del_catalogo(conn, catalogo_id, per_codice)
    altri: dict[int, set[str]] = {}
    for o in conn.execute("SELECT id, nome FROM cataloghi WHERE id != ?", (catalogo_id,)).fetchall():
        for aid in articoli_del_catalogo(conn, o["id"], per_codice) & miei:
            altri.setdefault(aid, set()).add(o["nome"])
    usi = _usi_fuori_dai_cataloghi(conn)
    eliminati, disattivati, restano = [], [], []
    for a in conn.execute("SELECT id, codice, descrizione, attivo FROM articoli ORDER BY codice"):
        if a["id"] not in miei:
            continue
        if a["id"] in altri:
            restano.append({"a": a, "altri": sorted(altri[a["id"]])})
        elif a["id"] in usi:
            disattivati.append({"a": a, "dove": ", ".join(f"{n} {uno if n == 1 else tanti}"
                                                          for (uno, tanti), n in usi[a["id"]].items())})
        else:
            eliminati.append({"a": a})
    return {"blocchi": dipendenze_catalogo(conn, catalogo_id), "contenuto": contenuto,
            "fornitori": fornitori_di(conn, catalogo_id),
            "eliminati": eliminati, "disattivati": disattivati, "restano": restano}


def _dentro(archivio: Path, relativo: str | None) -> Path | None:
    """Il file dell'archivio, solo se e' davvero dentro l'archivio."""
    if not relativo:
        return None
    p = (archivio / relativo).resolve()
    return p if archivio.resolve() in p.parents else None


def elimina_catalogo(conn, archivio: Path | None, catalogo_id: int, *, anche_articoli: bool = False) -> dict:
    """Elimina il catalogo disattivato con il suo contenuto e i file (vedi anteprima_elimina_catalogo).
    Se e' usato nei preventivi no: resta disattivato."""
    cat = catalogo(conn, catalogo_id)
    if cat is None:
        raise ValueError("Catalogo non trovato.")
    if cat["attivo"]:
        raise ValueError("Prima disattiva il catalogo, poi lo puoi eliminare.")
    an = anteprima_elimina_catalogo(conn, catalogo_id)
    if an["blocchi"]:
        raise ValueError("Il catalogo è usato in " + ", ".join(f"{d['n']} {d['cosa']}" for d in an["blocchi"])
                         + ": resta disattivato, così i preventivi fatti restano com'erano.")
    c = {"c": catalogo_id}
    serie_ids = "SELECT id FROM serie WHERE catalogo_id = :c"
    kit_ids = "SELECT id FROM kit WHERE catalogo_id = :c"
    file = [r[0] for r in conn.execute("SELECT file FROM documenti_catalogo WHERE catalogo_id = :c", c)]
    file += [r[0] for r in conn.execute(
        "SELECT i.file FROM immagini_catalogo i JOIN documenti_catalogo d ON d.id = i.documento_id "
        f"WHERE d.catalogo_id = :c OR (i.articolo_id IS NULL AND i.documento_id NOT IN "
        f"(SELECT id FROM documenti_catalogo WHERE catalogo_id = :c) AND (i.serie_id IN ({serie_ids}) "
        f"OR i.schema_id IN ({_SCHEMI}) OR i.kit_id IN ({kit_ids})))", c)]
    rimasti = [r["a"]["id"] for r in an["restano"] + an["disattivati"]] if anche_articoli else \
        sorted(articoli_del_catalogo(conn, catalogo_id))
    omonimi = conn.execute("SELECT COUNT(*) FROM cataloghi WHERE nome = ? AND id != ?",
                           (cat["nome"], catalogo_id)).fetchone()[0]
    with conn:
        # ritagli di altri PDF collegati a questo catalogo: via il collegamento (e il ritaglio, se era l'unico)
        conn.execute(f"DELETE FROM immagini_catalogo WHERE articolo_id IS NULL "
                     f"AND (serie_id IS NULL OR serie_id IN ({serie_ids})) AND (schema_id IS NULL OR schema_id IN ({_SCHEMI})) "
                     f"AND (kit_id IS NULL OR kit_id IN ({kit_ids}))", c)
        conn.execute(f"UPDATE immagini_catalogo SET serie_id = NULL WHERE serie_id IN ({serie_ids})", c)
        conn.execute(f"UPDATE immagini_catalogo SET schema_id = NULL WHERE schema_id IN ({_SCHEMI})", c)
        conn.execute(f"UPDATE immagini_catalogo SET kit_id = NULL WHERE kit_id IN ({kit_ids})", c)
        conn.execute("DELETE FROM documenti_catalogo WHERE catalogo_id = :c", c)      # pagine e ritagli con lui
        # valori predefiniti dei serramenti che puntano qui: tornano vuoti
        for chiave, sql in (("pred_schema_id", _SCHEMI), ("pred_colore_int_id", _COLORI),
                            ("pred_colore_est_id", _COLORI),
                            ("pred_vetro_id", "SELECT articolo_id FROM vetri WHERE catalogo_id = :c")):
            conn.execute(f"UPDATE impostazioni SET valore = '' WHERE chiave = :k AND valore != '' "
                         f"AND CAST(valore AS INTEGER) IN ({sql})", {**c, "k": chiave})
        conn.execute(f"DELETE FROM righe_schema WHERE schema_id IN ({_SCHEMI})", c)
        conn.execute(f"DELETE FROM schemi WHERE serie_id IN ({serie_ids})", c)
        conn.execute(f"DELETE FROM serie_varianti WHERE serie_id IN ({serie_ids})", c)
        conn.execute("DELETE FROM serie WHERE catalogo_id = :c", c)
        conn.execute(f"DELETE FROM righe_kit WHERE kit_id IN ({kit_ids})", c)
        conn.execute("DELETE FROM kit WHERE catalogo_id = :c", c)
        conn.execute("DELETE FROM vetri WHERE catalogo_id = :c", c)
        conn.execute("DELETE FROM colori WHERE catalogo_id = :c", c)
        conn.execute("DELETE FROM cataloghi_fornitori WHERE catalogo_id = :c", c)
        conn.execute("DELETE FROM cataloghi WHERE id = :c", c)
        if anche_articoli:
            for r in an["eliminati"]:
                conn.execute("DELETE FROM prezzi WHERE articolo_id = ?", (r["a"]["id"],))
                conn.execute("DELETE FROM articoli WHERE id = ?", (r["a"]["id"],))
            for r in an["disattivati"]:
                conn.execute("UPDATE articoli SET attivo = 0 WHERE id = ?", (r["a"]["id"],))
        if not omonimi:      # gli articoli che restano non nominano piu' il catalogo eliminato
            for aid in rimasti:
                conn.execute("UPDATE articoli SET sistema = NULL WHERE id = ? AND sistema = ?", (aid, cat["nome"]))
    if archivio is not None:
        import shutil
        for rel in file:
            p = _dentro(archivio, rel)
            if p is not None:
                p.unlink(missing_ok=True)
        from .catalogo_pdf import CARTELLA
        shutil.rmtree(archivio / CARTELLA / str(catalogo_id), ignore_errors=True)
    an["nome"] = cat["nome"]
    return an


# ------------------------------------------- stesso catalogo caricato piu' volte: si uniscono le copie

def _chiave(nome, versione) -> tuple[str, str]:
    return ((nome or "").strip().lower(), (versione or "").strip().lower())


_ESCLUSE = {"id", "uid", "modificato_il", "catalogo_id", "serie_id", "schema_id", "kit_id"}


def _valori(r) -> tuple:
    return tuple(r[k] for k in r.keys() if k not in _ESCLUSE)


def _firma(conn, sql: str, rid: int) -> list[tuple]:
    return [_valori(r) for r in conn.execute(sql, (rid,))]


def _abbina(conn, tieni: int, togli: int) -> dict:
    """Confronta due copie dello stesso catalogo: cosa della copia da togliere c'e' gia' in quella che resta
    (stesso nome o codice: si tiene una volta sola) e cosa c'e' solo li' (si sposta). 'diversi' sono le cose
    doppie con dati diversi: resta la versione della copia tenuta."""
    m = {"serie": {}, "schemi": {}, "kit": {}, "colori": {}, "documenti": {}, "varianti_doppie": [],
         "serie_nuove": [], "schemi_nuovi": [], "varianti_nuove": [], "kit_nuovi": [], "colori_nuovi": [],
         "documenti_nuovi": [], "diversi": []}
    serie_t = {r["nome"].strip().lower(): r for r in conn.execute("SELECT * FROM serie WHERE catalogo_id = ?", (tieni,))}
    for s in conn.execute("SELECT * FROM serie WHERE catalogo_id = ?", (togli,)).fetchall():
        t = serie_t.get(s["nome"].strip().lower())
        if t is None:
            m["serie_nuove"].append(s["id"])
            continue
        m["serie"][s["id"]] = t["id"]
        if _valori(s) != _valori(t):
            m["diversi"].append(f"parametri della serie {s['nome']}")
        sc_t = {r["nome"].strip().lower(): r for r in conn.execute("SELECT * FROM schemi WHERE serie_id = ?", (t["id"],))}
        for sc in conn.execute("SELECT * FROM schemi WHERE serie_id = ?", (s["id"],)).fetchall():
            x = sc_t.get(sc["nome"].strip().lower())
            if x is None:
                m["schemi_nuovi"].append((sc["id"], t["id"]))
                continue
            m["schemi"][sc["id"]] = x["id"]
            sql = "SELECT * FROM righe_schema WHERE schema_id = ? ORDER BY ordine, id"
            if _valori(sc) != _valori(x) or _firma(conn, sql, sc["id"]) != _firma(conn, sql, x["id"]):
                m["diversi"].append(f"distinta {s['nome']} {sc['nome']}")
        var_t = set(_firma(conn, "SELECT * FROM serie_varianti WHERE serie_id = ?", t["id"]))
        for v in conn.execute("SELECT * FROM serie_varianti WHERE serie_id = ?", (s["id"],)).fetchall():
            if _valori(v) in var_t:
                m["varianti_doppie"].append(v["id"])
            else:
                m["varianti_nuove"].append((v["id"], t["id"]))
    chiave_kit = lambda k: (k["nome"].strip().lower(), k["sistema"] or "", k["apertura"], k["ferramenta"] or "")  # noqa: E731
    kit_t = {chiave_kit(k): k for k in conn.execute("SELECT * FROM kit WHERE catalogo_id = ?", (tieni,))}
    for k in conn.execute("SELECT * FROM kit WHERE catalogo_id = ?", (togli,)).fetchall():
        x = kit_t.get(chiave_kit(k))
        if x is None:
            m["kit_nuovi"].append(k["id"])
            continue
        m["kit"][k["id"]] = x["id"]
        sql = "SELECT * FROM righe_kit WHERE kit_id = ? ORDER BY id"
        if _valori(k) != _valori(x) or _firma(conn, sql, k["id"]) != _firma(conn, sql, x["id"]):
            m["diversi"].append(f"kit {k['nome']}")
    col_t = {r["codice"].strip().lower(): r for r in conn.execute("SELECT * FROM colori WHERE catalogo_id = ?", (tieni,))}
    for co in conn.execute("SELECT * FROM colori WHERE catalogo_id = ?", (togli,)).fetchall():
        x = col_t.get(co["codice"].strip().lower())
        if x is None:
            m["colori_nuovi"].append(co["id"])
            continue
        m["colori"][co["id"]] = x["id"]
        if _valori(co) != _valori(x):
            m["diversi"].append(f"colore {co['codice']}")
    doc_t = {r["sha256"]: r["id"] for r in conn.execute("SELECT id, sha256 FROM documenti_catalogo WHERE catalogo_id = ?",
                                                         (tieni,))}
    for d in conn.execute("SELECT id, sha256 FROM documenti_catalogo WHERE catalogo_id = ?", (togli,)).fetchall():
        if d["sha256"] in doc_t:
            m["documenti"][d["id"]] = doc_t[d["sha256"]]
        else:
            m["documenti_nuovi"].append(d["id"])
    return m


def doppioni(conn) -> list[dict]:
    """Cataloghi caricati piu' volte (stesso nome ed edizione): prima dei fornitori multipli succedeva con una
    copia per fornitore. Per ogni gruppo: le copie, quella consigliata da tenere (la piu' usata nei preventivi,
    a parita' la prima caricata) e le differenze tra le copie."""
    gruppi: dict[tuple, list] = {}
    for r in conn.execute("SELECT * FROM cataloghi ORDER BY id"):
        gruppi.setdefault(_chiave(r["nome"], r["versione"]), []).append(r)
    out = []
    for copie in gruppi.values():
        if len(copie) < 2:
            continue
        info = []
        for r in copie:
            u = uso_nei_preventivi(conn, r["id"])
            info.append({"cat": r, "fornitori": fornitori_di(conn, r["id"]), "serramenti": u["serramenti"],
                         "tipologie": conn.execute(f"SELECT COUNT(*) FROM ({_SCHEMI})", {"c": r["id"]}).fetchone()[0],
                         "kit": conn.execute("SELECT COUNT(*) FROM kit WHERE catalogo_id = ?", (r["id"],)).fetchone()[0]})
        tieni = max(info, key=lambda x: (x["serramenti"], -x["cat"]["id"]))["cat"]["id"]
        diversi = []
        for r in copie:
            if r["id"] != tieni:
                diversi += _abbina(conn, tieni, r["id"])["diversi"]
        out.append({"nome": copie[0]["nome"], "versione": copie[0]["versione"], "copie": info, "tieni": tieni,
                    "diversi": sorted(set(diversi))})
    return out


def unisci_cataloghi(conn, archivio: Path | None, tieni: int, togli: int) -> dict:
    """Unisce due copie dello stesso catalogo: resta 'tieni' con i fornitori di tutte e due. Le cose doppie
    restano una volta sola (quelle di 'tieni'), quelle che ha solo 'togli' passano a 'tieni'; i serramenti
    dei preventivi, i ritagli del PDF e i valori predefiniti passano alle cose della copia che resta."""
    a, b = catalogo(conn, tieni), catalogo(conn, togli)
    if a is None or b is None or tieni == togli:
        raise ValueError("Cataloghi da unire non trovati.")
    if _chiave(a["nome"], a["versione"]) != _chiave(b["nome"], b["versione"]):
        raise ValueError("Si uniscono solo le copie dello stesso catalogo (stesso nome ed edizione).")
    m = _abbina(conn, tieni, togli)
    with conn:
        # 1) quello che c'e' solo nella copia da togliere passa alla copia che resta
        for sid in m["serie_nuove"]:
            conn.execute("UPDATE serie SET catalogo_id = ? WHERE id = ?", (tieni, sid))
        for scid, sid in m["schemi_nuovi"]:
            conn.execute("UPDATE schemi SET serie_id = ? WHERE id = ?", (sid, scid))
        for vid, sid in m["varianti_nuove"]:
            conn.execute("UPDATE serie_varianti SET serie_id = ? WHERE id = ?", (sid, vid))
        for tab, chiave in (("kit", "kit_nuovi"), ("colori", "colori_nuovi"), ("documenti_catalogo", "documenti_nuovi")):
            for rid in m[chiave]:
                conn.execute(f"UPDATE {tab} SET catalogo_id = ? WHERE id = ?", (tieni, rid))
        conn.execute("UPDATE vetri SET catalogo_id = ? WHERE catalogo_id = ?", (tieni, togli))
        # 2) chi usava le cose doppie passa a quelle della copia che resta
        for vecchio, nuovo in m["schemi"].items():
            for sql in ("UPDATE posizioni SET schema_id = :n WHERE schema_id = :v",
                        "UPDATE tipologie SET schema_id = :n WHERE schema_id = :v",
                        "UPDATE immagini_catalogo SET schema_id = :n WHERE schema_id = :v",
                        "UPDATE impostazioni SET valore = CAST(:n AS TEXT) WHERE chiave = 'pred_schema_id' "
                        "AND valore = CAST(:v AS TEXT)"):
                conn.execute(sql, {"n": nuovo, "v": vecchio})
        for vecchio, nuovo in m["serie"].items():
            conn.execute("UPDATE immagini_catalogo SET serie_id = ? WHERE serie_id = ?", (nuovo, vecchio))
        for vecchio, nuovo in m["kit"].items():
            conn.execute("UPDATE immagini_catalogo SET kit_id = ? WHERE kit_id = ?", (nuovo, vecchio))
        for vecchio, nuovo in m["colori"].items():
            for sql in ("UPDATE posizioni SET colore_int_id = :n WHERE colore_int_id = :v",
                        "UPDATE posizioni SET colore_est_id = :n WHERE colore_est_id = :v",
                        "UPDATE impostazioni SET valore = CAST(:n AS TEXT) WHERE chiave IN "
                        "('pred_colore_int_id', 'pred_colore_est_id') AND valore = CAST(:v AS TEXT)"):
                conn.execute(sql, {"n": nuovo, "v": vecchio})
        for vecchio, nuovo in m["documenti"].items():
            conn.execute("UPDATE immagini_catalogo SET documento_id = ? WHERE documento_id = ?", (nuovo, vecchio))
        # 3) via le cose doppie della copia da togliere
        for scid in m["schemi"]:
            conn.execute("DELETE FROM righe_schema WHERE schema_id = ?", (scid,))
            conn.execute("DELETE FROM schemi WHERE id = ?", (scid,))
        for vid in m["varianti_doppie"]:
            conn.execute("DELETE FROM serie_varianti WHERE id = ?", (vid,))
        for sid in m["serie"]:
            conn.execute("DELETE FROM serie WHERE id = ?", (sid,))
        for kid in m["kit"]:
            conn.execute("DELETE FROM righe_kit WHERE kit_id = ?", (kid,))
            conn.execute("DELETE FROM kit WHERE id = ?", (kid,))
        for cid in m["colori"]:
            conn.execute("DELETE FROM colori WHERE id = ?", (cid,))
        for did in m["documenti"]:
            conn.execute("DELETE FROM documenti_catalogo WHERE id = ?", (did,))
        # 4) fornitori e dati del catalogo
        conn.execute("INSERT OR IGNORE INTO cataloghi_fornitori (catalogo_id, fornitore_id, note) "
                     "SELECT ?, fornitore_id, note FROM cataloghi_fornitori WHERE catalogo_id = ?", (tieni, togli))
        conn.execute("DELETE FROM cataloghi_fornitori WHERE catalogo_id = ?", (togli,))
        conn.execute("UPDATE cataloghi SET marca = COALESCE(marca, ?), anno = COALESCE(anno, ?), "
                     "file_nome = COALESCE(file_nome, ?), note = COALESCE(note, ?), attivo = MAX(attivo, ?) WHERE id = ?",
                     (b["marca"], b["anno"], b["file_nome"], b["note"], b["attivo"], tieni))
        conn.execute("DELETE FROM cataloghi WHERE id = ?", (togli,))
        _produttore_dai_dati(conn, tieni)
    if archivio is not None:
        _sposta_file(conn, archivio, togli, tieni)
    return m


def _sposta_file(conn, archivio: Path, da: int, a: int) -> None:
    """Dopo l'unione: i PDF e i ritagli passati al catalogo 'a' vanno nella sua cartella. Se un file non si
    sposta resta dov'e' (il database punta sempre al file giusto) e la cartella vecchia non si cancella."""
    import shutil
    from .catalogo_pdf import CARTELLA
    vecchia, nuova = archivio / CARTELLA / str(da), archivio / CARTELLA / str(a)
    tutto_ok = True
    righe = [("documenti_catalogo", r["id"], r["file"]) for r in
             conn.execute("SELECT id, file FROM documenti_catalogo WHERE catalogo_id = ?", (a,))]
    righe += [("immagini_catalogo", r["id"], r["file"]) for r in conn.execute(
        "SELECT i.id, i.file FROM immagini_catalogo i JOIN documenti_catalogo d ON d.id = i.documento_id "
        "WHERE d.catalogo_id = ? AND i.file IS NOT NULL", (a,))]
    for tab, rid, rel in righe:
        p = _dentro(archivio, rel)
        if p is None or vecchia.resolve() not in p.parents:
            continue
        dest = nuova / p.relative_to(vecchia.resolve())
        n = 1
        while dest.exists():
            n += 1
            dest = dest.with_name(f"{dest.stem}_{n}{dest.suffix}")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), dest)
            with conn:
                conn.execute(f"UPDATE {tab} SET file = ? WHERE id = ?", (dest.relative_to(archivio).as_posix(), rid))
        except OSError:
            tutto_ok = False
    if tutto_ok:
        shutil.rmtree(vecchia, ignore_errors=True)


def correggi_produttore(conn) -> None:
    """Database di prima: con il passaggio ai fornitori multipli il nome del fornitore e' diventato il
    produttore. Per i cataloghi preparati con il programma il produttore giusto e' nel file dei dati.
    Si fa una volta sola: dopo, il produttore lo decidi tu nei dati del catalogo."""
    if conn.execute("SELECT 1 FROM impostazioni WHERE chiave = 'cataloghi_produttore_corretto'").fetchone():
        return
    _produttore_dai_dati(conn)
    conn.execute("INSERT OR IGNORE INTO impostazioni (chiave, valore) VALUES ('cataloghi_produttore_corretto', '1')")
    conn.commit()


def _produttore_dai_dati(conn, catalogo_id: int | None = None) -> None:
    """Il produttore che e' il nome di un fornitore torna quello scritto nei dati convertiti del catalogo."""
    sql = ("SELECT id, file_nome FROM cataloghi WHERE file_nome IS NOT NULL "
           "AND marca IN (SELECT nome FROM fornitori)")
    for cid, file_nome in conn.execute(sql + (" AND id = ?" if catalogo_id else ""),
                                       (catalogo_id,) if catalogo_id else ()).fetchall():
        f = CARTELLA_DATI / Path(file_nome).name
        if f.suffix != ".json" or not f.exists():
            continue
        try:
            marca = json.loads(f.read_text(encoding="utf-8")).get("marca")
        except (OSError, ValueError):
            continue
        if marca:
            conn.execute("UPDATE cataloghi SET marca = ? WHERE id = ?", (marca, cid))


# ------------------------------------------------------------ modello Excel (andata e ritorno)

FOGLI = {
    "Catalogo": ["campo", "valore"],
    "Serie": ["serie", "materiale"] + [c for c, _, _ in PARAMETRI_SERIE] + ["angoli_stampati", "note"],
    "Articoli": ["codice", "descrizione", "famiglia", "um", "kg_m", "barra_m", "prezzo", "um_prezzo"],
    "Tipologie": ["serie", "tipologia", "prodotto", "n_ante", "apertura", "ferramenta", "variabili", "pagina", "note"],
    "Distinte": ["serie", "tipologia", "tipo", "gruppo", "direzione", "descrizione", "codice", "variante", "pezzi",
                 "misura", "misura2", "angolo", "parte", "condizione", "da_verificare", "nota"],
    "Varianti": ["serie", "tipo", "codice", "sp_min", "sp_max", "da_verificare", "nota"],
    "Vetri": ["codice", "composizione", "spessore_mm", "ug", "rw", "kg_m2", "psi", "minimo_m2", "note"],
    "Kit": ["kit", "sistema", "ferramenta", "apertura", "h_min", "h_max", "l_min", "l_max", "peso_max", "tipo",
            "codice", "descrizione", "quantita", "misura", "riga_h_min", "riga_h_max", "riga_l_min", "riga_l_max",
            "riga_lato", "da_verificare"],
    "Colori": ["codice", "nome", "sovrapprezzo_tipo", "valore"],
}
SPIEGAZIONI = [
    "Modello per caricare un catalogo. Un foglio per tipo di dato; le intestazioni non vanno cambiate.",
    "Le misure L e H sono di LUCE. Le formule si scrivono come nel catalogo: H+44, L/2-24,5, (L-44)/2, 2L+3H.",
    "Variabili sempre disponibili: L, H, N (ante), NA (ante a battente), NAR (anta-ribalta), NR (ribalta).",
    "Tipologie e kit, colonna ferramenta: camera_europea (cerniere e cremonese, es. Giesse) o nastro (pista 16, es. Roto).",
    "Altre variabili (es. Ht = altezza del traverso) si dichiarano nella colonna 'variabili' della tipologia: "
    "Ht=450 Altezza traverso.",
    "Distinte, colonna tipo: profilo, vetro (misura = larghezza, misura2 = altezza), guarnizione (misura = mm totali), "
    "accessorio, kit (variante = apertura: anta_ribalta, anta, ribalta).",
    "Colonna gruppo: telaio, anta, riporto, traverso, zoccolo, fermavetro, asta, altro. "
    "direzione: V (montanti) o O (traversi), serve per le tolleranze delle ante.",
    "Fermavetri e guarnizione interna: lasciare vuoto il codice e scrivere variante = fermavetro o guarnizione_vetro; "
    "il codice si sceglie dallo spessore del vetro (foglio Varianti).",
    "Una riga con da_verificare = 1 resta segnata con ⚠ finché non la confermi nel gestionale.",
    "Kit: una riga per pezzo. sistema = nome del sistema di ferramenta (es. Giesse Futura 3D R), si sceglie nel "
    "serramento. h_min…l_max = misure dell'anta per cui vale il kit, peso_max = portata in kg. tipo = accessorio "
    "(un pezzo) o asta (si taglia dalla barra dell'asta della serie: misura = formula con HA, LA = altezza e "
    "larghezza dell'anta, Hm = altezza maniglia). riga_h_min…riga_l_max = misure dell'anta per cui vale la riga; "
    "riga_lato = sx o dx se il pezzo è diverso per le ante con le cerniere a sinistra o a destra.",
]


def _testo_variabili(var: dict) -> str:
    return "; ".join(f"{k}={v.get('predefinito', '')} {v.get('descrizione', '')}".strip() for k, v in var.items())


def _leggi_variabili(testo) -> dict:
    out = {}
    for parte in str(testo or "").split(";"):
        parte = parte.strip()
        if not parte:
            continue
        nome, _, resto = parte.partition("=")
        valore, _, descr = resto.strip().partition(" ")
        n = fo.numero(valore)        # un numero (450) o una formula (H/2)
        out[nome.strip()] = {"descrizione": descr.strip() or nome.strip(),
                             "predefinito": n if n is not None else (valore or None)}
    return out


def esporta_dati(conn, cid: int) -> dict:
    """Il catalogo nella stessa forma usata da importa_dati (per l'Excel e per i test)."""
    c = catalogo(conn, cid)
    out = {"nome": c["nome"], "marca": c["marca"], "anno": c["anno"], "versione": c["versione"], "tipo": c["tipo"],
           "note": c["note"],
           "articoli": [], "serie": [], "vetri": [], "kit": [], "colori": []}
    usati: dict[int, None] = {}
    for se in serie_di(conn, cid):
        d = {"nome": se["nome"], "materiale": se["materiale"], "angoli_stampati": se["angoli_stampati"],
             "note": se["note"], "schemi": [], "varianti": []}
        d.update({k: se[k] for k, _, _ in PARAMETRI_SERIE})
        for v in varianti(conn, se["id"]):
            usati[v["articolo_id"]] = None
            d["varianti"].append({"tipo": v["tipo"], "codice": v["codice"], "sp_min": v["sp_min"],
                                  "sp_max": v["sp_max"], "da_verificare": v["da_verificare"], "nota": v["nota"]})
        for sc in schemi_di(conn, se["id"]):
            ds = {"nome": sc["nome"], "prodotto": sc["prodotto"], "n_ante": sc["n_ante"], "apertura": sc["apertura"],
                  "ferramenta": sc["ferramenta"], "variabili": variabili_schema(sc), "pagina": sc["pagina"], "note": sc["note"], "righe": []}
            for r in righe(conn, sc["id"]):
                if r["articolo_id"]:
                    usati[r["articolo_id"]] = None
                ds["righe"].append({k: r[k] for k in ("tipo", "gruppo", "direzione", "descrizione", "codice", "variante",
                                                     "pezzi", "misura", "misura2", "angolo", "parte", "condizione",
                                                     "da_verificare", "nota")})
            d["schemi"].append(ds)
        out["serie"].append(d)
    for v in conn.execute("SELECT v.*, a.codice FROM vetri v JOIN articoli a ON a.id = v.articolo_id "
                          "WHERE v.catalogo_id = ?", (cid,)):
        usati[v["articolo_id"]] = None
        out["vetri"].append({k: v[k] for k in ("codice", "composizione", "spessore_mm", "ug", "rw", "kg_m2", "psi",
                                               "minimo_m2", "note")})
    for k in kit_di(conn, cid):
        dk = {k2: k[k2] for k2 in ("nome", "apertura", "ferramenta", "sistema", "h_min", "h_max", "l_min", "l_max",
                                   "peso_max", "note")}
        dk["righe"] = []
        for r in righe_kit(conn, k["id"]):
            if r["articolo_id"]:
                usati[r["articolo_id"]] = None
            dk["righe"].append({"codice": r["codice"]} | {c: r[c] for c in RIGA_KIT})
        out["kit"].append(dk)
    for co in conn.execute("SELECT * FROM colori WHERE catalogo_id = ?", (cid,)):
        out["colori"].append({k: co[k] for k in ("codice", "nome", "sovrapprezzo_tipo", "valore")})
    for aid in usati:
        a = conn.execute("SELECT * FROM articoli WHERE id = ?", (aid,)).fetchone()
        out["articoli"].append({"codice": a["codice"], "descrizione": a["descrizione"], "famiglia": a["famiglia"],
                                "um": a["um"], "kg_m": a["peso_kg_m"], "barra_m": a["lunghezza_barra_m"]})
    return out


def scrivi_excel(dati: dict | None, percorso) -> Path:
    """Modello Excel: vuoto (dati None) o con un catalogo esistente."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Leggimi"
    for riga in SPIEGAZIONI:
        ws.append([riga])
    ws.column_dimensions["A"].width = 120
    d = dati or {}
    fogli: dict[str, list[list]] = {nome: [] for nome in FOGLI}
    fogli["Catalogo"] = [[k, d.get(k)] for k in ("nome", "marca", "anno", "versione", "tipo", "note")]
    for a in d.get("articoli", []):
        fogli["Articoli"].append([a.get(k) for k in FOGLI["Articoli"]])
    for se in d.get("serie", []):
        fogli["Serie"].append([se["nome"]] + [se.get(k) for k in FOGLI["Serie"][1:]])
        for v in se.get("varianti", []):
            fogli["Varianti"].append([se["nome"]] + [v.get(k) for k in FOGLI["Varianti"][1:]])
        for sc in se.get("schemi", []):
            fogli["Tipologie"].append([se["nome"], sc["nome"], sc.get("prodotto"), sc.get("n_ante"), sc.get("apertura"),
                                       sc.get("ferramenta"), _testo_variabili(sc.get("variabili") or {}), sc.get("pagina"), sc.get("note")])
            for r in sc.get("righe", []):
                fogli["Distinte"].append([se["nome"], sc["nome"]] + [r.get(k) for k in FOGLI["Distinte"][2:]])
    for v in d.get("vetri", []):
        fogli["Vetri"].append([v.get(k) for k in FOGLI["Vetri"]])
    for k in d.get("kit", []):
        for r in k.get("righe", []) or [{}]:
            fogli["Kit"].append([k["nome"], k.get("sistema"), k.get("ferramenta"), k.get("apertura"), k.get("h_min"),
                                 k.get("h_max"), k.get("l_min"), k.get("l_max"), k.get("peso_max"), r.get("tipo"),
                                 r.get("codice"), r.get("descrizione"), r.get("quantita"), r.get("misura"),
                                 r.get("h_min"), r.get("h_max"), r.get("l_min"), r.get("l_max"), r.get("lato"),
                                 r.get("da_verificare")])
    for co in d.get("colori", []):
        fogli["Colori"].append([co.get(k) for k in FOGLI["Colori"]])
    giallo = PatternFill("solid", fgColor="FFF4CC")
    for nome, intest in FOGLI.items():
        w = wb.create_sheet(nome)
        w.append(intest)
        for cell in w[1]:
            cell.font = Font(bold=True)
        for riga in fogli[nome]:
            w.append(riga)
            if nome == "Distinte" and riga[intest.index("da_verificare")]:
                for cell in w[w.max_row]:
                    cell.fill = giallo
        for i, col in enumerate(intest):
            w.column_dimensions[chr(ord("A") + i) if i < 26 else "Z"].width = max(10, min(40, len(col) + 6))
    percorso = Path(percorso)
    percorso.parent.mkdir(parents=True, exist_ok=True)
    wb.save(percorso)
    return percorso


def leggi_excel(sorgente) -> dict:
    """Dal modello Excel compilato alla forma di importa_dati. Errore chiaro se manca un foglio."""
    from openpyxl import load_workbook

    wb = load_workbook(sorgente, read_only=True, data_only=True)

    def tabella(nome):
        if nome not in wb.sheetnames:
            raise ValueError(f"Nel file manca il foglio «{nome}»: usa il modello scaricato dal gestionale.")
        it = wb[nome].iter_rows(values_only=True)
        intest = [str(c or "").strip().lower() for c in next(it, [])]
        for valori in it:
            if valori and any(v not in (None, "") for v in valori):
                yield {k: (v.strip() if isinstance(v, str) else v) for k, v in zip(intest, valori) if k}

    cat = {str(r.get("campo") or "").strip().lower(): r.get("valore") for r in tabella("Catalogo")}
    if not cat.get("nome"):
        raise ValueError("Nel foglio Catalogo manca il nome.")
    dati = {"nome": str(cat["nome"]).strip(), "marca": str(cat["marca"]).strip() if cat.get("marca") else None,
            "anno": int(cat["anno"]) if cat.get("anno") else None,
            "versione": str(cat["versione"]).strip() if cat.get("versione") else None,
            "tipo": cat.get("tipo") or "sistema", "note": cat.get("note"),
            "articoli": [], "serie": [], "vetri": [], "kit": [], "colori": []}
    for a in tabella("Articoli"):
        if a.get("codice"):
            dati["articoli"].append({**a, "codice": str(a["codice"]).strip(),
                                     "kg_m": fo.numero(a.get("kg_m")), "barra_m": fo.numero(a.get("barra_m"))})
    per_serie: dict[str, dict] = {}
    for se in tabella("Serie"):
        if not se.get("serie"):
            continue
        d = {"nome": str(se["serie"]).strip(), "materiale": se.get("materiale") or "alluminio", "schemi": [],
             "varianti": [], "note": se.get("note")}
        for c, _, _ in PARAMETRI_SERIE:
            if se.get(c) not in (None, ""):
                d[c] = fo.numero(se[c])
        if se.get("angoli_stampati") not in (None, ""):
            d["angoli_stampati"] = 1 if str(se["angoli_stampati"]).strip().lower() in ("1", "si", "sì", "true", "x") else 0
        per_serie[d["nome"]] = d
        dati["serie"].append(d)

    def la_serie(nome):
        nome = str(nome or "").strip()
        if nome not in per_serie:
            raise ValueError(f"La serie «{nome}» non è nel foglio Serie.")
        return per_serie[nome]

    per_schema: dict[tuple, dict] = {}
    for t in tabella("Tipologie"):
        if not t.get("tipologia"):
            continue
        se = la_serie(t.get("serie"))
        sc = {"nome": str(t["tipologia"]).strip(), "prodotto": t.get("prodotto") or "finestra",
              "n_ante": int(fo.numero(t.get("n_ante")) or 1), "apertura": t.get("apertura") or "interna",
              "ferramenta": t.get("ferramenta") or None,
              "variabili": _leggi_variabili(t.get("variabili")), "pagina": t.get("pagina"), "note": t.get("note"),
              "righe": []}
        se["schemi"].append(sc)
        per_schema[(se["nome"], sc["nome"])] = sc
    for r in tabella("Distinte"):
        se = la_serie(r.get("serie"))
        sc = per_schema.get((se["nome"], str(r.get("tipologia") or "").strip()))
        if sc is None:
            raise ValueError(f"La tipologia «{r.get('tipologia')}» della serie {se['nome']} non è nel foglio Tipologie.")
        riga = {k: r.get(k) for k in FOGLI["Distinte"][2:]}
        for k in ("pezzi", "misura", "misura2"):
            if isinstance(riga.get(k), float) and riga[k].is_integer():
                riga[k] = str(int(riga[k]))
            elif riga.get(k) is not None:
                riga[k] = str(riga[k])
        riga["codice"] = str(riga["codice"]).strip() if riga.get("codice") else None
        riga["angolo"] = int(fo.numero(riga.get("angolo"))) if riga.get("angolo") not in (None, "") else None
        riga["da_verificare"] = 1 if str(riga.get("da_verificare") or "").strip() in ("1", "1.0", "x", "si", "sì") else 0
        sc["righe"].append(riga)
    for v in tabella("Varianti"):
        if v.get("codice"):
            la_serie(v.get("serie"))["varianti"].append({
                "tipo": v.get("tipo") or "fermavetro", "codice": str(v["codice"]).strip(),
                "sp_min": fo.numero(v.get("sp_min")), "sp_max": fo.numero(v.get("sp_max")),
                "da_verificare": 1 if v.get("da_verificare") else 0, "nota": v.get("nota")})
    for v in tabella("Vetri"):
        if v.get("codice"):
            dati["vetri"].append({k: (fo.numero(v.get(k)) if k not in ("codice", "composizione", "note") else v.get(k))
                                  for k in FOGLI["Vetri"]} | {"codice": str(v["codice"]).strip()})
    per_kit: dict[str, dict] = {}
    for k in tabella("Kit"):
        if not k.get("kit"):
            continue
        dk = per_kit.get(k["kit"])
        if dk is None:
            dk = per_kit[k["kit"]] = {"nome": str(k["kit"]).strip(), "apertura": k.get("apertura") or "anta_ribalta",
                                      "ferramenta": k.get("ferramenta") or None, "sistema": k.get("sistema") or None,
                                      "h_min": fo.numero(k.get("h_min")), "h_max": fo.numero(k.get("h_max")),
                                      "l_min": fo.numero(k.get("l_min")), "l_max": fo.numero(k.get("l_max")),
                                      "peso_max": fo.numero(k.get("peso_max")), "righe": []}
            dati["kit"].append(dk)
        if k.get("codice") or k.get("descrizione"):
            misura = k.get("misura")
            dk["righe"].append({"codice": str(k["codice"]).strip() if k.get("codice") else None,
                                "tipo": k.get("tipo") or "accessorio", "descrizione": k.get("descrizione"),
                                "quantita": fo.numero(k.get("quantita")) or 1,
                                "misura": str(misura).strip() if misura not in (None, "") else None,
                                "h_min": fo.numero(k.get("riga_h_min")), "h_max": fo.numero(k.get("riga_h_max")),
                                "l_min": fo.numero(k.get("riga_l_min")), "l_max": fo.numero(k.get("riga_l_max")),
                                "lato": (str(k.get("riga_lato")).strip().lower() or None) if k.get("riga_lato") else None,
                                "da_verificare": 1 if k.get("da_verificare") else 0})
    for co in tabella("Colori"):
        if co.get("codice") and co.get("nome"):
            dati["colori"].append({"codice": str(co["codice"]).strip(), "nome": co["nome"],
                                   "sovrapprezzo_tipo": co.get("sovrapprezzo_tipo") or "pct",
                                   "valore": fo.numero(co.get("valore")) or 0})
    return dati
