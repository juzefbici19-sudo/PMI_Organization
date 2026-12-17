"""Configuratore dei serramenti: le posizioni di un preventivo calcolate dalla distinta della serie.

Una posizione e' un serramento (o piu' pezzi uguali) del preventivo:
- in produzione: serie e tipologia del catalogo, misure L x H (di luce o punta lunga), ante con la loro
  apertura, vetro, colori e posa. Il calcolo da' la distinta (profili tagliati, vetri, guarnizioni,
  accessori e kit), le barre con l'ottimizzazione, pesi, Uw, costi e prezzo;
- in rivendita: serramento comprato finito da un fornitore (codice, prezzo d'acquisto, dati tecnici).
Ogni calcolo si salva nella posizione: se il catalogo o i prezzi cambiano, il preventivo resta com'era
finche' non lo si ricalcola. Le correzioni a mano di una riga restano e si vedono come "modificata a mano".

Prezzi degli articoli: vince il prezzo scritto a mano sulla posizione; poi l'ultimo prezzo reale
(da fattura o inserito a mano nell'articolo; oppure la media degli ultimi 12 mesi se si sceglie "medio");
poi il listino o il catalogo del fornitore. Ogni prezzo mostra la fonte e un avviso se manca o e' vecchio.
Le spese generali non entrano nei costi della commessa (che confronta solo i costi diretti), ma nel prezzo.
"""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, datetime, timedelta

from . import cataloghi as ct
from . import formule as fo
from . import ottimizza as ot
from . import servizi as s
from .numeri import cent

MODALITA = {"produzione": "Produzione", "rivendita": "Rivendita"}
MISURE = {"luce": "Luce", "punta_lunga": "Punta lunga (con l'aletta del telaio)"}
APERTURE_ANTA = {"anta": "Anta (battente)", "anta_ribalta": "Anta-ribalta", "ribalta": "Ribalta (vasistas)"}
CERNIERE = {"sx": "Cerniere a sinistra", "dx": "Cerniere a destra"}
# Limiti di trasmittanza per le detrazioni (DM 6/8/2020, allegato E), W/m²K
ZONE_UW = {"A": 2.60, "B": 2.60, "C": 1.75, "D": 1.67, "E": 1.30, "F": 1.00}

IMPOSTAZIONI = [   # chiave, etichetta, predefinito, aiuto
    ("conf_lama_mm", "Spessore della lama (mm)", "5", ""),
    ("conf_intestatura_mm", "Intestatura della barra (mm)", "50", "Si toglie prima del primo taglio."),
    ("conf_intestatura_lati", "Intestatura su quanti lati", "1", "1 = solo all'inizio, 2 = inizio e fine."),
    ("conf_sfrido_min_mm", "Spezzone minimo riutilizzabile (mm)", "800",
     "Gli avanzi da questa lunghezza in su tornano in magazzino e non si fanno pagare al cliente."),
    ("conf_costo_orario_produzione", "Costo orario di produzione (€/h)", "30", "Costo pieno, titolare compreso."),
    ("conf_ore_posizione", "Produzione: ore fisse per serramento", "1", "Se la serie non le indica."),
    ("conf_ore_anta", "Produzione: ore per anta", "1,5", "Se la serie non le indica."),
    ("conf_costo_orario_posa", "Costo orario di posa (€/h)", "30", ""),
    ("conf_ore_posa", "Posa: ore per serramento", "1,5", ""),
    ("conf_materiali_posa", "Posa: materiali per serramento (€)", "15", "Schiuma, silicone, viti."),
    ("conf_spese_generali_pct", "Spese generali (% sui costi diretti)", "10", ""),
    ("conf_ricarico_pct", "Ricarico predefinito (%)", "30", "Sul costo con le spese generali."),
    ("conf_extra_bicolore_pct", "Bicolore: extra sul sovrapprezzo medio (%)", "0", ""),
    ("conf_mesi_prezzo_vecchio", "Avviso prezzo vecchio dopo (mesi)", "6", ""),
    ("conf_base_prezzo", "Prezzo d'acquisto da usare", "ultimo", "ultimo = l'ultimo pagato; medio = media 12 mesi."),
    ("conf_psi_vetro", "Ψ del distanziatore se il vetro non lo indica (W/mK)", "0,08", "Per il calcolo dell'Uw."),
    ("conf_barra_m", "Lunghezza barra se il profilo non la indica (m)", "6,5", ""),
]
_PREDEFINITI = {k: d for k, _, d, _ in IMPOSTAZIONI}
_TESTO = {"conf_base_prezzo"}

FONTI = {"posizione": "scritto a mano nella posizione", "fattura": "fattura", "manuale": "inserito a mano",
         "medio": "media ultimi 12 mesi", "listino": "listino", "catalogo": "catalogo"}


def migra(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS posizioni (
        id                INTEGER PRIMARY KEY,
        preventivo_id     INTEGER NOT NULL REFERENCES preventivi(id) ON DELETE CASCADE,
        ordine            INTEGER NOT NULL DEFAULT 0,
        nome              TEXT,
        quantita          INTEGER NOT NULL DEFAULT 1,
        modalita          TEXT NOT NULL DEFAULT 'produzione',
        schema_id         INTEGER REFERENCES schemi(id),
        larghezza_mm      REAL,
        altezza_mm        REAL,
        tipo_misura       TEXT NOT NULL DEFAULT 'luce',
        variabili         TEXT,             -- JSON {"Ht": 450}
        ante              TEXT,             -- JSON [{"apertura": "anta_ribalta", "cerniere": "dx"}]
        vetro_id          INTEGER REFERENCES articoli(id),
        fermavetro_id     INTEGER REFERENCES articoli(id),   -- vuoto = dallo spessore del vetro
        colore_int_id     INTEGER REFERENCES colori(id),
        colore_est_id     INTEGER REFERENCES colori(id),
        posa              INTEGER NOT NULL DEFAULT 0,
        ricarico_pct      REAL,
        prezzo_manuale    REAL,             -- prezzo unitario deciso a mano: vince sul calcolo
        ore_produzione    REAL,
        ore_posa          REAL,
        fornitore_id      INTEGER REFERENCES fornitori(id),  -- rivendita
        codice_fornitore  TEXT,
        descrizione       TEXT,
        prezzo_acquisto   REAL,
        scheda            TEXT,             -- JSON dati tecnici della rivendita
        accessori         TEXT,             -- JSON voci in piu': [{"descrizione", "quantita", "costo"}]
        modifiche         TEXT,             -- JSON correzioni a mano per riga della distinta
        calcolo           TEXT,             -- JSON: fotografia dell'ultimo calcolo
        calcolato_il      TEXT,
        costo_materiali   REAL,             -- valori per un pezzo, dall'ultimo calcolo
        costo_lavorazione REAL,
        costo_posa        REAL,
        spese_generali    REAL,
        prezzo_unitario   REAL,
        prezzo_posa       REAL,
        avvisi            INTEGER NOT NULL DEFAULT 0,
        note              TEXT);
    CREATE INDEX IF NOT EXISTS ix_posizioni_preventivo ON posizioni(preventivo_id, ordine);
    CREATE TABLE IF NOT EXISTS spezzoni (
        id            INTEGER PRIMARY KEY,
        articolo_id   INTEGER NOT NULL REFERENCES articoli(id),
        colore        TEXT,
        lunghezza_mm  REAL NOT NULL,
        magazzino_id  INTEGER REFERENCES magazzini(id),
        stato         TEXT NOT NULL DEFAULT 'disponibile',   -- disponibile / usato / scartato
        origine       TEXT,
        commessa_id   INTEGER REFERENCES commesse(id),
        preventivo_id INTEGER REFERENCES preventivi(id),
        creato_il     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
        usato_il      TEXT,
        note          TEXT);
    CREATE INDEX IF NOT EXISTS ix_spezzoni ON spezzoni(articolo_id, stato);
    """)
    if "zona_climatica" not in {r[1] for r in conn.execute("PRAGMA table_info(preventivi)")}:
        conn.execute("ALTER TABLE preventivi ADD COLUMN zona_climatica TEXT")
    if "sistema_ferramenta" not in {r[1] for r in conn.execute("PRAGMA table_info(posizioni)")}:
        conn.execute("ALTER TABLE posizioni ADD COLUMN sistema_ferramenta TEXT")   # es. Giesse Futura 3D R
    conn.commit()


# ------------------------------------------------------------------ impostazioni

def impostazione(conn, chiave: str):
    from .fatture import impostazione as leggi
    v = leggi(conn, chiave, _PREDEFINITI[chiave])
    if chiave in _TESTO:
        return v
    n = fo.numero(v)
    return n if n is not None else fo.numero(_PREDEFINITI[chiave])


def impostazioni(conn) -> dict:
    return {k: impostazione(conn, k) for k in _PREDEFINITI}


def salva_impostazioni(conn, valori: dict) -> None:
    from .fatture import imposta
    for k, v in valori.items():
        if k not in _PREDEFINITI:
            continue
        v = (str(v) if v is not None else "").strip()
        if k == "conf_base_prezzo":
            if v not in ("ultimo", "medio"):
                raise ValueError("Prezzo d'acquisto: scegli 'ultimo' o 'medio'.")
        elif v and fo.numero(v) is None:
            raise ValueError(f"«{v}» non è un numero valido.")
        imposta(conn, k, v or _PREDEFINITI[k])


# ------------------------------------------------------------------ valori predefiniti dei serramenti
# Un'unica impostazione: ogni serramento nuovo parte da qui, poi si cambia nel serramento (o in piu' serramenti
# insieme dal preventivo).
PREDEFINITI = [   # chiave, etichetta, predefinito
    ("schema_id", "Serie e tipologia", ""),
    ("sistema_camera_europea", "Ferramenta a camera europea", "Giesse Futura 3D R"),
    ("sistema_nastro", "Ferramenta a nastro (pista 16)", "Roto NX"),
    ("vetro_id", "Vetro", ""),
    ("colore_int_id", "Colore interno", ""),
    ("colore_est_id", "Colore esterno", ""),
    ("posa", "Posa in opera", "1"),
    ("tipo_misura", "Misure", "luce"),
]
_ID = {"schema_id", "vetro_id", "colore_int_id", "colore_est_id"}


def predefiniti(conn) -> dict:
    from .fatture import impostazione as leggi
    out = {}
    for k, _, d in PREDEFINITI:
        v = leggi(conn, "pred_" + k, d)
        v = (str(v) if v is not None else "").strip()
        if k in _ID:
            out[k] = int(v) if v.isdigit() else None
        elif k == "posa":
            out[k] = 1 if v in ("1", "si", "sì", "true", "on") else 0
        else:
            out[k] = v or None
    if out["tipo_misura"] not in MISURE:
        out["tipo_misura"] = "luce"
    return out


def salva_predefiniti(conn, dati: dict) -> None:
    from .fatture import imposta
    controlli = {"schema_id": ("schemi", "Tipologia"), "vetro_id": ("vetri", "Vetro"),
                 "colore_int_id": ("colori", "Colore interno"), "colore_est_id": ("colori", "Colore esterno")}
    for k, _, _ in PREDEFINITI:
        if k not in dati:
            continue
        v = (str(dati[k]) if dati[k] is not None else "").strip()
        if k in _ID and v:
            if not v.isdigit():
                raise ValueError(f"{controlli[k][1]}: valore non valido.")
            col = "articolo_id" if k == "vetro_id" else "id"
            if not conn.execute(f"SELECT 1 FROM {controlli[k][0]} WHERE {col} = ?", (int(v),)).fetchone():
                raise ValueError(f"{controlli[k][1]}: non trovato.")
        elif k == "tipo_misura" and v not in MISURE:
            raise ValueError("Misure: scegli luce o punta lunga.")
        elif k == "posa":
            v = "1" if v in ("1", "on", "si", "sì", "true") else "0"
        imposta(conn, "pred_" + k, v)


def sistema_predefinito(conn, ferramenta: str | None) -> str | None:
    """Il sistema di ferramenta da usare se il serramento non lo indica: quello delle impostazioni,
    se c'e' tra i kit caricati, altrimenti il primo disponibile."""
    if not ferramenta:
        return None
    disponibili = ct.sistemi_ferramenta(conn, ferramenta)
    scelto = predefiniti(conn).get(f"sistema_{ferramenta}")
    if scelto in disponibili:
        return scelto
    return disponibili[0] if disponibili else None


def posizione_nuova(conn) -> dict:
    """I dati di partenza di un serramento nuovo: i valori predefiniti."""
    p = predefiniti(conn)
    out = {k: None for k in CAMPI}          # tutti i campi, anche quelli vuoti, per il form
    out.update({"quantita": 1, "modalita": "produzione", "tipo_misura": p["tipo_misura"], "posa": p["posa"],
                "vetro_id": p["vetro_id"], "colore_int_id": p["colore_int_id"], "colore_est_id": p["colore_est_id"],
                "variabili": {}, "ante": [], "scheda": {}, "accessori": [], "modifiche": {}})
    if p["schema_id"] and conn.execute("SELECT 1 FROM schemi WHERE id = ? AND attivo = 1",
                                       (p["schema_id"],)).fetchone():
        out["schema_id"] = p["schema_id"]
    return out


# ------------------------------------------------------------------ prezzi

def _mesi_fa(d: str, mesi: float) -> bool:
    try:
        return date.fromisoformat(str(d)[:10]) < date.today() - timedelta(days=int(mesi * 30.44))
    except ValueError:
        return False


def prezzo_articolo(conn, articolo_id: int, *, base: str = "ultimo", mesi_vecchio: float = 6,
                    alla_data: str | None = None) -> dict | None:
    """Il prezzo d'acquisto da usare, con la fonte: fattura o manuale (l'ultimo o la media 12 mesi),
    altrimenti listino o catalogo. None se l'articolo non ha prezzi."""
    d = alla_data or date.today().isoformat()
    righe = conn.execute(
        "SELECT p.*, c.tipo AS car_tipo, fa.id AS fattura_id, fa.numero AS fattura, fo.nome AS fornitore "
        "FROM prezzi p LEFT JOIN caricamenti c ON c.id = p.caricamento_id "
        "LEFT JOIN fatture fa ON fa.caricamento_id = p.caricamento_id AND p.caricamento_id IS NOT NULL "
        "LEFT JOIN fornitori fo ON fo.id = p.fornitore_id "
        "WHERE p.articolo_id = ? AND p.valido_dal <= ? ORDER BY p.valido_dal DESC, p.id DESC",
        (articolo_id, d)).fetchall()

    def fonte(r):
        if r["fattura_id"]:
            return "fattura"
        if r["caricamento_id"] is None:
            return "manuale"
        return "catalogo" if r["car_tipo"] == "catalogo" else "listino"

    reali = [r for r in righe if fonte(r) in ("fattura", "manuale")]
    scelta = None
    if reali and base == "medio":
        anno = (date.fromisoformat(d) - timedelta(days=365)).isoformat()
        recenti = [r for r in reali if r["valido_dal"] >= anno and r["um_prezzo"] == reali[0]["um_prezzo"]]
        if len(recenti) > 1:
            media = sum(r["prezzo"] for r in recenti) / len(recenti)
            scelta = {"prezzo": media, "um": recenti[0]["um_prezzo"], "fonte": "medio", "data": recenti[0]["valido_dal"],
                      "fornitore": recenti[0]["fornitore"], "dettaglio": f"{len(recenti)} prezzi"}
    if scelta is None and (reali or righe):
        r = reali[0] if reali else righe[0]
        scelta = {"prezzo": r["prezzo"], "um": r["um_prezzo"], "fonte": fonte(r), "data": r["valido_dal"],
                  "fornitore": r["fornitore"],
                  "dettaglio": f"n. {r['fattura']}" if r["fattura_id"] and r["fattura"] else None}
    if scelta is None:
        return None
    scelta["vecchio"] = _mesi_fa(scelta["data"], mesi_vecchio)
    return scelta


def costo_unitario(art, prezzo: dict | None, um: str) -> float | None:
    """Prezzo convertito nell'unita' richiesta (m per profili e guarnizioni, m2 per i vetri, pz)."""
    if prezzo is None:
        return None
    try:
        return s.converti(1.0, um, prezzo["um"], art) * prezzo["prezzo"]
    except (ValueError, TypeError):
        return None


# ------------------------------------------------------------------ calcolo

def _json(v, vuoto):
    if v in (None, ""):
        return vuoto
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return vuoto


def ante_predefinite(n: int) -> list[dict]:
    """1 anta: anta-ribalta con cerniere a sinistra; piu' ante: l'ultima (la principale) anta-ribalta."""
    if n <= 1:
        return [{"apertura": "anta_ribalta", "cerniere": "sx"}]
    out = []
    for i in range(n):
        out.append({"apertura": "anta_ribalta" if i == n - 1 else "anta",
                    "cerniere": "dx" if i == n - 1 else "sx"})
    return out


def misure_luce(larghezza, altezza, tipo_misura: str, aletta: float) -> tuple[float, float]:
    """Le formule del catalogo usano la luce: con la punta lunga tolgo l'aletta del telaio sui due lati."""
    L, H = float(larghezza), float(altezza)
    if tipo_misura == "punta_lunga":
        L, H = L - 2 * (aletta or 0), H - 2 * (aletta or 0)
    return L, H


def _variante(conn, serie_id: int, tipo: str, spessore: float | None):
    """Fermavetro o guarnizione del vetro per lo spessore: la prima variante con l'intervallo giusto."""
    if spessore is None:
        return None
    return conn.execute(
        "SELECT v.*, a.codice FROM serie_varianti v JOIN articoli a ON a.id = v.articolo_id WHERE v.serie_id = ? "
        "AND v.tipo = ? AND v.sp_min IS NOT NULL AND v.sp_max IS NOT NULL AND ? BETWEEN v.sp_min AND v.sp_max "
        "ORDER BY (v.sp_max - v.sp_min), v.id LIMIT 1", (serie_id, tipo, spessore)).fetchone()


def _sovrapprezzo(colore) -> tuple[str | None, float]:
    if colore is None:
        return None, 0.0
    return colore["sovrapprezzo_tipo"], float(colore["valore"] or 0)


class _Prezzi:
    """Cache dei prezzi per un calcolo (lo stesso articolo compare in piu' righe)."""

    def __init__(self, conn, imp, override: dict):
        self.conn, self.imp, self.override, self.cache = conn, imp, override, {}

    def __call__(self, art):
        aid = art["id"]
        if str(aid) in self.override:
            p = fo.numero(self.override[str(aid)])
            return {"prezzo": p, "um": art["um"], "fonte": "posizione", "data": date.today().isoformat(),
                    "vecchio": False, "fornitore": None}
        if aid not in self.cache:
            self.cache[aid] = prezzo_articolo(self.conn, aid, base=self.imp["conf_base_prezzo"],
                                              mesi_vecchio=self.imp["conf_mesi_prezzo_vecchio"])
        return self.cache[aid]


def calcola(conn, pos: dict, *, zona: str | None = None, spezzoni: bool = False) -> dict:
    """Calcolo completo di una posizione (dict con i campi della tabella posizioni). Non salva niente."""
    imp = impostazioni(conn)
    q = max(1, int(pos.get("quantita") or 1))
    avvisi: list[str] = []
    controlli: list[str] = []
    if (pos.get("modalita") or "produzione") == "rivendita":
        return _calcola_rivendita(conn, pos, imp, q, zona)

    sc = ct.schema(conn, pos.get("schema_id")) if pos.get("schema_id") else None
    if sc is None:
        raise ValueError("Scegli serie e tipologia.")
    se = ct.serie(conn, sc["serie_id"])
    if not pos.get("larghezza_mm") or not pos.get("altezza_mm"):
        raise ValueError("Servono larghezza e altezza.")
    L, H = misure_luce(pos["larghezza_mm"], pos["altezza_mm"], pos.get("tipo_misura") or "luce", se["aletta_mm"])
    if L <= 0 or H <= 0:
        raise ValueError("Misure non valide (con la punta lunga devono superare l'aletta del telaio).")
    ante = _json(pos.get("ante"), []) or ante_predefinite(sc["n_ante"])
    if len(ante) != sc["n_ante"]:
        ante = (ante + ante_predefinite(sc["n_ante"]))[:sc["n_ante"]]
    for a in ante:
        if a.get("apertura") not in APERTURE_ANTA:
            a["apertura"] = "anta"
    var = {"L": L, "H": H, "N": len(ante), "NA": sum(a["apertura"] == "anta" for a in ante),
           "NAR": sum(a["apertura"] == "anta_ribalta" for a in ante),
           "NR": sum(a["apertura"] == "ribalta" for a in ante)}
    scelte = _json(pos.get("variabili"), {})
    righe_schema = ct.righe(conn, sc["id"])
    usate = {v.lower() for r in righe_schema for f in (r["pezzi"], r["misura"], r["misura2"])
             for v in fo.variabili_usate(f)}
    for nome, d in ct.variabili_schema(sc).items():
        v = fo.numero(scelte.get(nome)) if scelte.get(nome) not in (None, "") else None
        if v is None:
            try:
                v = fo.calcola(d.get("predefinito"), var) if d.get("predefinito") not in (None, "") else None
            except fo.ErroreFormula:
                v = None
            if v is None:
                raise ValueError(f"Manca {nome} ({d.get('descrizione') or nome}).")
            if nome.lower() in usate:
                avvisi.append(f"{nome} non indicato: uso {v:g} mm ({d.get('descrizione') or nome}).")
        var[nome] = v
    modifiche = {str(k): v for k, v in _json(pos.get("modifiche"), {}).items()}
    prezzi_mano = modifiche.pop("prezzi", {}) if isinstance(modifiche.get("prezzi"), dict) else {}
    prezzo = _Prezzi(conn, imp, {str(k): v for k, v in prezzi_mano.items()})

    vetro = ct.vetro(conn, pos.get("vetro_id"))
    if pos.get("vetro_id") and vetro is None:
        avvisi.append("Il vetro scelto non ha la scheda tecnica (spessore, Ug, peso): completala in Cataloghi.")
    spessore = (vetro["spessore_mm"] if vetro and vetro["spessore_mm"] else None) or se["spessore_vetro_mm"]
    fv = None
    if pos.get("fermavetro_id"):
        fv = conn.execute("SELECT id AS articolo_id, codice FROM articoli WHERE id = ?",
                          (pos["fermavetro_id"],)).fetchone()
    fv = fv or _variante(conn, se["id"], "fermavetro", spessore)
    gv = _variante(conn, se["id"], "guarnizione_vetro", spessore)
    asta = conn.execute("SELECT v.articolo_id, a.codice FROM serie_varianti v JOIN articoli a ON a.id = v.articolo_id "
                        "WHERE v.serie_id = ? AND v.tipo = 'asta' ORDER BY v.id LIMIT 1", (se["id"],)).fetchone()
    sistema = (pos.get("sistema_ferramenta") or "").strip() or sistema_predefinito(conn, sc["ferramenta"])

    col_int = conn.execute("SELECT * FROM colori WHERE id = ?", (pos.get("colore_int_id"),)).fetchone() \
        if pos.get("colore_int_id") else None
    col_est = conn.execute("SELECT * FROM colori WHERE id = ?", (pos.get("colore_est_id"),)).fetchone() \
        if pos.get("colore_est_id") else None
    chiave_colore = "/".join(c["codice"] for c in (col_int, col_est) if c) or None

    righe_out: list[dict] = []
    pezzi_barre: dict[int, list[ot.Pezzo]] = {}
    articoli: dict[int, sqlite3.Row] = {}
    da_verificare = 0

    def art(aid):
        if aid and aid not in articoli:
            articoli[aid] = conn.execute("SELECT * FROM articoli WHERE id = ?", (aid,)).fetchone()
        return articoli.get(aid)

    for r in righe_schema:
        cond = r["condizione"] or ""
        if (cond == "angoli_stampati" and not se["angoli_stampati"]) or \
                (cond == "senza_angoli_stampati" and se["angoli_stampati"]):
            continue
        nome = r["descrizione"] or r["codice"] or "riga"
        mod = modifiche.get(str(r["id"]), {}) if isinstance(modifiche.get(str(r["id"])), dict) else {}
        try:
            n = fo.calcola(r["pezzi"], var)
            misura = fo.calcola(r["misura"], var) if r["misura"] else None
            misura2 = fo.calcola(r["misura2"], var) if r["misura2"] else None
        except fo.ErroreFormula as e:
            avvisi.append(f"{nome}: {e}")
            continue
        angolo = r["angolo"]
        if r["tipo"] == "profilo" and misura is not None:
            if r["gruppo"] == "anta" and r["direzione"] == "V":
                misura += se["tolleranza_anta_h"] or 0
            elif r["gruppo"] == "anta" and r["direzione"] == "O":
                misura += (se["tolleranza_anta_l_mono"] if len(ante) == 1 else se["tolleranza_anta_l_multi"]) or 0
            if r["gruppo"] == "fermavetro" and not se["angoli_stampati"]:
                misura += se["extra_fermavetro_45"] or 0
                angolo = 45
        aid = r["articolo_id"]
        if r["variante"] == "fermavetro":
            aid = fv["articolo_id"] if fv else None
        elif r["variante"] == "guarnizione_vetro":
            aid = gv["articolo_id"] if gv else None
        modificata = False
        if mod.get("pezzi") not in (None, ""):
            n, modificata = fo.numero(mod["pezzi"]), True
        if mod.get("misura") not in (None, ""):
            misura, modificata = fo.numero(mod["misura"]), True
        if mod.get("misura2") not in (None, ""):
            misura2, modificata = fo.numero(mod["misura2"]), True
        if mod.get("articolo_id"):
            aid, modificata = int(mod["articolo_id"]), True
        if not n or n <= 0:
            continue
        if r["tipo"] == "accessorio" and not modificata and abs(n - round(n)) > 1e-6:
            n = float(math.ceil(n))       # "8 + un supporto ogni 800 mm": i pezzi si contano interi, per eccesso
        if r["da_verificare"]:
            da_verificare += 1
        riga = {"riga_id": r["id"], "tipo": r["tipo"], "gruppo": r["gruppo"], "direzione": r["direzione"],
                "descrizione": nome, "articolo_id": aid, "codice": None, "pezzi": round(n, 3), "misura": misura,
                "misura2": misura2, "angolo": angolo, "parte": r["parte"], "variante": r["variante"],
                "modificata": modificata, "da_verificare": bool(r["da_verificare"]), "nota": r["nota"],
                "um": None, "quantita": None, "kg": 0, "costo": None, "prezzo": None, "avvisi": []}
        a = art(aid)
        if a is not None:
            riga["codice"] = a["codice"]
        if r["tipo"] == "kit":
            righe_out.append(riga)          # si espande dopo, quando si conoscono le misure delle ante
            continue
        if a is None:
            riga["avvisi"].append("manca l'articolo: indica il codice")
        if r["tipo"] == "profilo":
            if misura is None:
                riga["avvisi"].append("regola di taglio da compilare nel catalogo")
            elif misura <= 0:
                riga["avvisi"].append("misura di taglio non valida")
            else:
                riga["um"], riga["quantita"] = "m", round(misura / 1000 * n, 4)
                riga["kg"] = round(riga["quantita"] * (a["peso_kg_m"] or 0), 3) if a is not None else 0
                if a is not None and not a["peso_kg_m"]:
                    riga["avvisi"].append("manca il peso al metro")
                if a is not None:
                    for _ in range(int(round(n)) * q):
                        pezzi_barre.setdefault(aid, []).append(ot.Pezzo(misura, nome, r["id"]))
        elif r["tipo"] == "vetro":
            if not misura or not misura2 or misura <= 0 or misura2 <= 0:
                riga["avvisi"].append("misure del vetro non valide")
                riga["um"], riga["quantita"] = "m2", 0
            else:
                lastra = misura * misura2 / 1e6
                minimo = vetro["minimo_m2"] if vetro else 0
                riga["m2"] = round(lastra * n, 4)
                riga["um"], riga["quantita"] = "m2", round(max(lastra, minimo or 0) * n, 4)
                riga["kg"] = round(lastra * n * (vetro["kg_m2"] or 0), 3) if vetro else 0
                if vetro is not None:
                    riga["articolo_id"], riga["codice"] = vetro["articolo_id"], vetro["codice"]
                    riga["descrizione"] = f"{nome} {vetro['composizione'] or vetro['descrizione'] or ''}".strip()
                    a = art(vetro["articolo_id"])
                    riga["avvisi"] = [x for x in riga["avvisi"] if not x.startswith("manca l'articolo")]
                else:
                    riga["avvisi"] = ["vetro non scelto"]
        elif r["tipo"] == "guarnizione":
            riga["um"] = "m"
            riga["quantita"] = round((misura or 0) / 1000 * n * (1 + (se["sfrido_guarnizioni_pct"] or 0) / 100), 3)
        else:
            riga["um"], riga["quantita"] = "pz", n
        _valorizza(riga, a, prezzo)
        righe_out.append(riga)

    # misure dell'anta (per kit, limiti e peso): dalle righe d'anta della distinta
    anta_h = next((r["misura"] for r in righe_out if r["tipo"] == "profilo" and r["gruppo"] == "anta"
                   and r["direzione"] == "V" and r["misura"]), None)
    anta_l = next((r["misura"] for r in righe_out if r["tipo"] == "profilo" and r["gruppo"] == "anta"
                   and r["direzione"] == "O" and r["misura"]), None)
    finali = []
    kit_usati = []
    var_kit = dict(var)
    var_kit.update({"HA": anta_h or H, "LA": anta_l or L})
    for riga in righe_out:
        if riga["tipo"] != "kit":
            finali.append(riga)
            continue
        k = ct.kit_per(conn, riga["variante"], anta_h or H, anta_l or L, sc["ferramenta"], sistema)
        if k is None:
            dove = f" del sistema {sistema}" if sistema else ""
            riga.update({"um": "pz", "quantita": riga["pezzi"], "costo": None,
                         "avvisi": [f"nessun kit{dove} nel catalogo per questa apertura e misura d'anta"]})
            finali.append(riga)
            continue
        kit_usati.append(k)
        # ante a cui si applica il kit (per i pezzi diversi a sinistra e a destra)
        stesse = [a for a in ante if a.get("apertura") == riga["variante"]]
        for rk in ct.righe_kit(conn, k["id"]):
            if not ct.riga_kit_vale(rk, anta_h or H, anta_l or L):
                continue
            quota = 1.0
            if rk["lato"]:
                quota = (sum((a.get("cerniere") or "sx") == rk["lato"] for a in stesse) / len(stesse)) if stesse else 0
                if not quota:
                    continue
            n = round(riga["pezzi"] * (rk["quantita"] or 1) * quota, 3)
            if rk["da_verificare"]:
                da_verificare += 1
            nome_rk = rk["descrizione"] or rk["articolo_descrizione"] or ""
            sub = {**riga, "tipo": "accessorio", "descrizione": f"{k['nome']}: {nome_rk}".strip(),
                   "articolo_id": rk["articolo_id"], "codice": rk["codice"], "pezzi": n, "um": "pz", "quantita": n,
                   "avvisi": [], "da_kit": True, "da_verificare": bool(rk["da_verificare"]), "kg": 0}
            if rk["tipo"] == "asta":
                aid = rk["articolo_id"] or (asta["articolo_id"] if asta else None)
                a = art(aid)
                sub.update({"tipo": "profilo", "gruppo": "asta", "direzione": None, "angolo": 90, "articolo_id": aid,
                            "codice": a["codice"] if a else None, "um": "m", "quantita": None, "misura": None})
                try:
                    misura = fo.calcola(rk["misura"], var_kit)
                except fo.ErroreFormula as e:
                    misura = None
                    sub["avvisi"].append(f"misura dell'asta: {e}")
                if a is None:
                    sub["avvisi"].append("manca l'asta della serie: indicala in Cataloghi (varianti, tipo asta)")
                if misura is not None and misura <= 0:
                    sub["avvisi"].append("misura di taglio non valida")
                elif misura is not None:
                    sub["misura"] = round(misura, 1)
                    sub["quantita"] = round(misura / 1000 * n, 4)
                    if a is not None:
                        sub["kg"] = round(sub["quantita"] * (a["peso_kg_m"] or 0), 3)
                        for _ in range(int(round(n)) * q):
                            pezzi_barre.setdefault(aid, []).append(ot.Pezzo(misura, sub["descrizione"], riga["riga_id"]))
                _valorizza(sub, a, prezzo)
            else:
                a = art(rk["articolo_id"])
                if a is None:
                    sub["avvisi"].append("manca l'articolo: indica il codice")
                _valorizza(sub, a, prezzo)
            finali.append(sub)
    righe_out = finali

    # barre: ottimizzazione del taglio per articolo (pezzi di tutte le q posizioni)
    barre = {}
    costo_profili = 0.0
    for aid, pezzi in pezzi_barre.items():
        a = art(aid)
        barra_mm = (a["lunghezza_barra_m"] or se["barra_m"] or imp["conf_barra_m"]) * 1000
        disponibili = []
        if spezzoni:
            disponibili = [(r["id"], r["lunghezza_mm"]) for r in conn.execute(
                "SELECT id, lunghezza_mm FROM spezzoni WHERE articolo_id = ? AND stato = 'disponibile' "
                "AND COALESCE(colore, '') = COALESCE(?, '')", (aid, chiave_colore))]
        ris = ot.ottimizza(pezzi, barra_mm, lama=imp["conf_lama_mm"], intestatura=imp["conf_intestatura_mm"],
                           lati_intestatura=int(imp["conf_intestatura_lati"]), sfrido_min=imp["conf_sfrido_min_mm"],
                           spezzoni=disponibili)
        p = prezzo(a)
        cu = costo_unitario(a, p, "m")
        costo = cu * ris["pagata_mm"] / 1000 / q if cu is not None else None
        barre[aid] = {"codice": a["codice"], "descrizione": a["descrizione"], "barra_mm": barra_mm,
                      "n_barre": ris["n_barre"], "netto_mm": ris["netto_mm"], "pagata_mm": ris["pagata_mm"],
                      "scarto_mm": ris["scarto_mm"], "avanzi_mm": ris["avanzi_mm"], "sfrido_pct": ris["sfrido_pct"],
                      "troppo_lunghi": len(ris["troppo_lunghi"]), "costo": cent(costo) if costo is not None else None,
                      "prezzo": _fonte(p), "costo_m": cu}
        if ris["troppo_lunghi"]:
            avvisi.append(f"{a['codice']}: {len(ris['troppo_lunghi'])} pezzi più lunghi della barra.")
        if costo is not None:
            costo_profili += costo
        # il costo delle barre si ripartisce sulle righe in proporzione ai metri netti
        netto = sum(r["quantita"] for r in righe_out if r["tipo"] == "profilo" and r["articolo_id"] == aid
                    and r.get("quantita"))
        for r in righe_out:
            if r["tipo"] == "profilo" and r["articolo_id"] == aid and r.get("quantita"):
                r["prezzo"] = _fonte(p)
                r["costo"] = cent(costo * r["quantita"] / netto) if costo is not None and netto else None
                if p is None:
                    r["avvisi"].append("prezzo mancante")
                elif cu is None:
                    r["avvisi"].append(f"prezzo in {p['um']} non convertibile in metri")
                elif p["vecchio"]:
                    r["avvisi"].append("prezzo vecchio")

    # pesi, superfici, colori
    kg_profili = sum(r.get("kg") or 0 for r in righe_out if r["tipo"] == "profilo")
    kg_telaio = sum(r.get("kg") or 0 for r in righe_out if r["tipo"] == "profilo" and r["gruppo"] == "telaio")
    kg_vetri = sum(r.get("kg") or 0 for r in righe_out if r["tipo"] == "vetro")
    peso_anta = (kg_profili - kg_telaio + kg_vetri) / len(ante) if ante else 0
    est_l, est_h = L + 2 * (se["aletta_mm"] or 0), H + 2 * (se["aletta_mm"] or 0)
    superficie = est_l * est_h / 1e6
    sov = 0.0
    tipi = [_sovrapprezzo(c) for c in (col_int, col_est) if c is not None]
    if tipi:
        parti = []
        for tipo, valore in tipi:
            if tipo == "pct":
                parti.append(costo_profili * valore / 100)
            elif tipo == "euro_kg":
                parti.append(kg_profili * valore)
            elif tipo == "euro_m2":
                parti.append(superficie * valore)
        sov = sum(parti) / len(parti)
        if len(tipi) == 2 and col_int["id"] != col_est["id"]:
            sov *= 1 + imp["conf_extra_bicolore_pct"] / 100

    # controlli tecnici
    if anta_l is not None and se["anta_l_min"] and anta_l < se["anta_l_min"]:
        controlli.append(f"Anta larga {anta_l:g} mm: sotto il minimo della serie ({se['anta_l_min']:g}).")
    if anta_l is not None and se["anta_l_max"] and anta_l > se["anta_l_max"]:
        controlli.append(f"Anta larga {anta_l:g} mm: sopra il massimo della serie ({se['anta_l_max']:g}).")
    if anta_h is not None and se["anta_h_min"] and anta_h < se["anta_h_min"]:
        controlli.append(f"Anta alta {anta_h:g} mm: sotto il minimo della serie ({se['anta_h_min']:g}).")
    if anta_h is not None and se["anta_h_max"] and anta_h > se["anta_h_max"]:
        controlli.append(f"Anta alta {anta_h:g} mm: sopra il massimo della serie ({se['anta_h_max']:g}).")
    if se["peso_anta_max"] and peso_anta > se["peso_anta_max"]:
        controlli.append(f"Anta di circa {peso_anta:.0f} kg: sopra la portata indicata ({se['peso_anta_max']:g} kg).")
    for k in {k["id"]: k for k in kit_usati}.values():
        if k["peso_max"] and peso_anta > k["peso_max"]:
            controlli.append(f"Anta di circa {peso_anta:.0f} kg: sopra la portata del kit {k['nome']} "
                             f"({k['peso_max']:g} kg).")
    if not pos.get("vetro_id"):
        controlli.append("Vetro non scelto: mancano costo, peso e Uw.")
    if any(r["variante"] == "fermavetro" for r in righe_out) and fv is None:
        controlli.append(f"Nessun fermavetro della serie per il vetro da {spessore:g} mm: sceglilo nella posizione "
                         "o indica gli spessori in Cataloghi." if spessore else
                         "Spessore del vetro sconosciuto: scegli il fermavetro nella posizione.")
    if da_verificare:
        avvisi.append(f"{da_verificare} righe della distinta sono da verificare sul catalogo (⚠).")
    if not sc["verificato"]:
        avvisi.append("Tipologia non ancora confermata sul catalogo.")

    uw = calcola_uw(se, vetro, [r for r in righe_out if r["tipo"] == "vetro"], est_l, est_h, imp["conf_psi_vetro"])
    if uw.get("uw") is not None and zona in ZONE_UW and uw["uw"] > ZONE_UW[zona]:
        controlli.append(f"Uw {uw['uw']:.2f}: sopra il limite per le detrazioni in zona {zona} ({ZONE_UW[zona]:.2f}).")

    # costi
    gruppi = {"profili": costo_profili, "colore": sov}
    for tipo, chiave in (("vetro", "vetri"), ("guarnizione", "guarnizioni"), ("accessorio", "accessori"),
                         ("kit", "accessori")):
        gruppi[chiave] = gruppi.get(chiave, 0) + sum(r.get("costo") or 0 for r in righe_out if r["tipo"] == tipo)
    extra = _json(pos.get("accessori"), [])
    gruppi["extra"] = sum((fo.numero(e.get("costo")) or 0) * (fo.numero(e.get("quantita")) or 1) for e in extra)
    mancanti = sum(1 for r in righe_out if r.get("costo") is None and r["tipo"] != "profilo") + \
        sum(1 for b in barre.values() if b["costo"] is None)
    vecchi = sum(1 for r in righe_out if "prezzo vecchio" in r["avvisi"])
    if mancanti:
        avvisi.append(f"{mancanti} voci senza prezzo: il costo è sottostimato.")
    if vecchi:
        avvisi.append(f"{vecchi} prezzi più vecchi di {imp['conf_mesi_prezzo_vecchio']:g} mesi.")
    ore = fo.numero(pos.get("ore_produzione"))
    if ore is None:
        ore = (se["ore_posizione"] if se["ore_posizione"] is not None else imp["conf_ore_posizione"]) + \
            (se["ore_anta"] if se["ore_anta"] is not None else imp["conf_ore_anta"]) * len(ante)
    materiali = sum(gruppi.values())
    lavorazione = ore * imp["conf_costo_orario_produzione"]
    out = {"modalita": "produzione", "L": L, "H": H, "esterno_l": est_l, "esterno_h": est_h,
           "tipo_misura": pos.get("tipo_misura") or "luce", "variabili": var, "ante": ante,
           "serie": se["nome"], "serie_id": se["id"], "materiale": se["materiale"], "marca": se["marca"],
           "schema": sc["nome"], "schema_id": sc["id"], "prodotto": sc["prodotto"], "ferramenta": sc["ferramenta"],
           "sistema_ferramenta": sistema if kit_usati or sistema else None,
           "kit": sorted({k["nome"] for k in kit_usati}),
           "vetro": dict(vetro) if vetro else None, "spessore_vetro": spessore,
           "fermavetro": fv["codice"] if fv else None,
           "colore_int": col_int["nome"] if col_int else None, "colore_est": col_est["nome"] if col_est else None,
           "righe": righe_out, "barre": list(barre.values()),
           "anta_l": anta_l, "anta_h": anta_h, "peso_anta": round(peso_anta, 1),
           "peso": round(kg_profili + kg_vetri, 1), "kg_profili": round(kg_profili, 2),
           "superficie_m2": round(superficie, 3), "uw": uw, "ore_produzione": round(ore, 2),
           "costi": {k: cent(v) for k, v in gruppi.items()}, "accessori": extra, "avvisi": avvisi,
           "controlli": controlli}
    _prezzi_finali(out, pos, imp, materiali, lavorazione, q)
    return out


def _fonte(p: dict | None) -> dict | None:
    if p is None:
        return None
    return {"prezzo": p["prezzo"], "um": p["um"], "fonte": p["fonte"], "data": p["data"], "vecchio": p["vecchio"],
            "fornitore": p.get("fornitore"), "dettaglio": p.get("dettaglio")}


def _valorizza(riga: dict, a, prezzo) -> None:
    if a is None:
        riga["costo"], riga["prezzo"] = None, None
        return
    p = prezzo(a)
    riga["prezzo"] = _fonte(p)
    if riga["tipo"] == "profilo":
        return                    # i profili si valorizzano a barre, dopo l'ottimizzazione
    cu = costo_unitario(a, p, riga["um"])
    riga["costo"] = cent(cu * riga["quantita"]) if cu is not None else None
    if p is None:
        riga["avvisi"].append("prezzo mancante")
    elif cu is None:
        riga["avvisi"].append(f"prezzo in {p['um']} non convertibile in {riga['um']}")
    elif p["vecchio"]:
        riga["avvisi"].append("prezzo vecchio")


def calcola_uw(se, vetro, vetri: list[dict], est_l: float, est_h: float, psi_predefinito: float) -> dict:
    """Uw = (Ag·Ug + Af·Uf + lg·Ψg) / Aw (UNI EN ISO 10077-1): Aw e' il serramento intero, Ag e lg il vetro
    in vista (tolto il bordo coperto dalla battuta)."""
    aw = est_l * est_h / 1e6
    c = se["vetro_coperto_mm"] or 0
    ag = lg = 0.0
    for r in vetri:
        if not r.get("misura") or not r.get("misura2"):
            continue
        lv, hv = max(0.0, r["misura"] - 2 * c), max(0.0, r["misura2"] - 2 * c)
        ag += lv * hv / 1e6 * r["pezzi"]
        lg += 2 * (lv + hv) / 1000 * r["pezzi"]
    out = {"aw": round(aw, 3), "ag": round(ag, 3), "af": round(aw - ag, 3), "lg": round(lg, 2), "uf": se["uf"],
           "ug": vetro["ug"] if vetro else None, "psi": None, "uw": None, "fonte": "UNI EN ISO 10077-1"}
    if vetro is None or vetro["ug"] is None or se["uf"] is None or not aw:
        out["manca"] = "serve " + " e ".join(x for x, v in (("l'Ug del vetro", vetro and vetro["ug"]),
                                                            ("l'Uf della serie", se["uf"])) if not v)
        return out
    psi = vetro["psi"] if vetro["psi"] is not None else psi_predefinito
    out["psi"] = psi
    out["psi_tipico"] = vetro["psi"] is None
    out["uw"] = round((ag * vetro["ug"] + (aw - ag) * se["uf"] + lg * psi) / aw, 2)
    return out


def _calcola_rivendita(conn, pos: dict, imp: dict, q: int, zona: str | None) -> dict:
    scheda = _json(pos.get("scheda"), {})
    avvisi, controlli = [], []
    costo = fo.numero(pos.get("prezzo_acquisto"))
    if costo is None:
        avvisi.append("Manca il prezzo d'acquisto del fornitore.")
    extra = _json(pos.get("accessori"), [])
    costo_extra = sum((fo.numero(e.get("costo")) or 0) * (fo.numero(e.get("quantita")) or 1) for e in extra)
    L, H = fo.numero(pos.get("larghezza_mm")), fo.numero(pos.get("altezza_mm"))
    uw = fo.numero(scheda.get("uw"))
    if uw is not None and zona in ZONE_UW and uw > ZONE_UW[zona]:
        controlli.append(f"Uw {uw:.2f}: sopra il limite per le detrazioni in zona {zona} ({ZONE_UW[zona]:.2f}).")
    ore = fo.numero(pos.get("ore_produzione")) or 0
    out = {"modalita": "rivendita", "L": L, "H": H, "esterno_l": L, "esterno_h": H, "tipo_misura": pos.get("tipo_misura"),
           "ante": _json(pos.get("ante"), []), "scheda": scheda, "righe": [], "barre": [],
           "superficie_m2": round(L * H / 1e6, 3) if L and H else None,
           "uw": {"uw": uw, "fonte": "dichiarato dal produttore"} if uw is not None else {},
           "peso": fo.numero(scheda.get("peso")), "ore_produzione": ore,
           "costi": {"acquisto": cent(costo or 0), "extra": cent(costo_extra)}, "accessori": extra, "avvisi": avvisi,
           "controlli": controlli}
    _prezzi_finali(out, pos, imp, (costo or 0) + costo_extra, ore * imp["conf_costo_orario_produzione"], q)
    return out


def _prezzi_finali(out: dict, pos: dict, imp: dict, materiali: float, lavorazione: float, q: int) -> None:
    sg_pct = imp["conf_spese_generali_pct"]
    ric = fo.numero(pos.get("ricarico_pct"))
    ric = imp["conf_ricarico_pct"] if ric is None else ric
    costo_posa = 0.0
    ore_posa = 0.0
    if pos.get("posa"):
        ore_posa = fo.numero(pos.get("ore_posa"))
        ore_posa = imp["conf_ore_posa"] if ore_posa is None else ore_posa
        costo_posa = ore_posa * imp["conf_costo_orario_posa"] + imp["conf_materiali_posa"]
    diretti = materiali + lavorazione
    sg = diretti * sg_pct / 100
    calcolato = cent(diretti * (1 + sg_pct / 100) * (1 + ric / 100))
    manuale = fo.numero(pos.get("prezzo_manuale"))
    unitario = cent(manuale) if manuale is not None else calcolato
    prezzo_posa = cent(costo_posa * (1 + sg_pct / 100) * (1 + ric / 100))
    out["costo"] = {"materiali": cent(materiali), "lavorazione": cent(lavorazione), "posa": cent(costo_posa),
                    "ore_posa": ore_posa, "spese_generali": cent(sg + costo_posa * sg_pct / 100),
                    "diretti": cent(diretti + costo_posa),
                    "pieno": cent((diretti + costo_posa) * (1 + sg_pct / 100))}
    out["prezzo"] = {"unitario": unitario, "calcolato": calcolato, "manuale": manuale is not None,
                     "posa": prezzo_posa, "ricarico_pct": ric, "spese_generali_pct": sg_pct, "quantita": q,
                     "totale": cent((unitario + prezzo_posa) * q)}
    margine = (unitario + prezzo_posa) - (diretti + costo_posa)
    out["prezzo"]["margine"] = cent(margine)
    out["prezzo"]["margine_pct"] = round(margine / (unitario + prezzo_posa) * 100, 1) \
        if (unitario + prezzo_posa) else None
    if manuale is not None and manuale < diretti:
        out["controlli"].append("Il prezzo scritto a mano è sotto il costo diretto.")


# ------------------------------------------------------------------ posizioni nel preventivo

CAMPI = ["nome", "quantita", "modalita", "schema_id", "larghezza_mm", "altezza_mm", "tipo_misura", "variabili",
         "ante", "sistema_ferramenta", "vetro_id", "fermavetro_id", "colore_int_id", "colore_est_id", "posa",
         "ricarico_pct",
         "prezzo_manuale", "ore_produzione", "ore_posa", "fornitore_id", "codice_fornitore", "descrizione",
         "prezzo_acquisto", "scheda", "accessori", "modifiche", "note"]
_JSON = {"variabili", "ante", "scheda", "accessori", "modifiche"}


def posizioni(conn, pid: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT p.*, sc.nome AS tipologia, se.nome AS serie FROM posizioni p "
                        "LEFT JOIN schemi sc ON sc.id = p.schema_id LEFT JOIN serie se ON se.id = sc.serie_id "
                        "WHERE p.preventivo_id = ? ORDER BY p.ordine, p.id", (pid,)).fetchall()


def posizione(conn, pos_id: int):
    return conn.execute("SELECT * FROM posizioni WHERE id = ?", (pos_id,)).fetchone()


def calcolo_salvato(row) -> dict | None:
    return _json(row["calcolo"], None) if row is not None else None


def _zona(conn, pid: int) -> str | None:
    r = conn.execute("SELECT zona_climatica FROM preventivi WHERE id = ?", (pid,)).fetchone()
    return r["zona_climatica"] if r else None


def salva(conn, pid: int, dati: dict, pos_id: int | None = None) -> int:
    """Salva la posizione e la ricalcola. Errore chiaro (niente salvato) se i dati non bastano."""
    vals = {}
    for k in CAMPI:
        if k not in dati:
            continue
        v = dati[k]
        if k in _JSON and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False) if v not in (None, [], {}) else None
        vals[k] = v
    vals["modalita"] = vals.get("modalita") or "produzione"
    if vals["modalita"] not in MODALITA:
        raise ValueError("Modalità non valida.")
    vals["quantita"] = max(1, int(fo.numero(vals.get("quantita")) or 1)) if "quantita" in vals else 1
    if pos_id:
        attuale = dict(posizione(conn, pos_id))
        attuale.update(vals)
        prova = attuale
    else:
        prova = vals
    calc = calcola(conn, prova, zona=_zona(conn, pid))       # prima calcolo: se non va, non salvo
    with conn:
        if pos_id:
            conn.execute(f"UPDATE posizioni SET {', '.join(k + ' = ?' for k in vals)} WHERE id = ? AND "
                         "preventivo_id = ?", list(vals.values()) + [pos_id, pid])
        else:
            vals["ordine"] = conn.execute("SELECT COALESCE(MAX(ordine), 0) + 1 FROM posizioni WHERE preventivo_id = ?",
                                          (pid,)).fetchone()[0]
            vals["nome"] = vals.get("nome") or f"Pos. {vals['ordine']}"
            cols = ["preventivo_id"] + list(vals)
            pos_id = conn.execute(f"INSERT INTO posizioni ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                  [pid] + list(vals.values())).lastrowid
        _scrivi_calcolo(conn, pos_id, calc)
    return pos_id


def _scrivi_calcolo(conn, pos_id: int, calc: dict) -> None:
    c, p = calc["costo"], calc["prezzo"]
    conn.execute("UPDATE posizioni SET calcolo = ?, calcolato_il = ?, costo_materiali = ?, costo_lavorazione = ?, "
                 "costo_posa = ?, spese_generali = ?, prezzo_unitario = ?, prezzo_posa = ?, avvisi = ? WHERE id = ?",
                 (json.dumps(calc, ensure_ascii=False, default=str), datetime.now().isoformat(timespec="seconds"),
                  c["materiali"], c["lavorazione"], c["posa"], c["spese_generali"], p["unitario"], p["posa"],
                  len(calc["avvisi"]) + len(calc["controlli"]), pos_id))


def ricalcola(conn, pos_id: int) -> dict:
    r = posizione(conn, pos_id)
    calc = calcola(conn, dict(r), zona=_zona(conn, r["preventivo_id"]))
    with conn:
        _scrivi_calcolo(conn, pos_id, calc)
    return calc


def ricalcola_preventivo(conn, pid: int) -> list[str]:
    """Ricalcola tutte le posizioni (prezzi e catalogo di oggi). Restituisce gli errori per posizione."""
    errori = []
    for r in posizioni(conn, pid):
        try:
            ricalcola(conn, r["id"])
        except ValueError as e:
            errori.append(f"{r['nome']}: {e}")
    return errori


def elimina(conn, pid: int, pos_id: int) -> None:
    conn.execute("DELETE FROM posizioni WHERE id = ? AND preventivo_id = ?", (pos_id, pid))
    conn.commit()


def sposta(conn, pid: int, pos_id: int, verso: int) -> None:
    righe = [r["id"] for r in posizioni(conn, pid)]
    if pos_id not in righe:
        return
    i = righe.index(pos_id)
    j = i + (1 if verso > 0 else -1)
    if 0 <= j < len(righe):
        righe[i], righe[j] = righe[j], righe[i]
    for n, rid in enumerate(righe, 1):
        conn.execute("UPDATE posizioni SET ordine = ? WHERE id = ?", (n, rid))
    conn.commit()


def duplica_posizione(conn, pid: int, pos_id: int) -> int:
    cols = [c for c in CAMPI] + ["calcolo", "calcolato_il", "costo_materiali", "costo_lavorazione", "costo_posa",
                                 "spese_generali", "prezzo_unitario", "prezzo_posa", "avvisi"]
    ordine = conn.execute("SELECT COALESCE(MAX(ordine), 0) + 1 FROM posizioni WHERE preventivo_id = ?",
                          (pid,)).fetchone()[0]
    nid = conn.execute(f"INSERT INTO posizioni (preventivo_id, ordine, {', '.join(cols)}) "
                       f"SELECT preventivo_id, ?, {', '.join(cols)} FROM posizioni WHERE id = ? AND preventivo_id = ?",
                       (ordine, pos_id, pid)).lastrowid
    conn.execute("UPDATE posizioni SET nome = COALESCE(nome, '') || ' (copia)' WHERE id = ?", (nid,))
    conn.commit()
    return nid


# campi che si possono cambiare su piu' serramenti insieme
CAMPI_MASSA = {"vetro_id": "Vetro", "colore_int_id": "Colore interno", "colore_est_id": "Colore esterno",
               "sistema_ferramenta": "Sistema di ferramenta", "posa": "Posa in opera", "ricarico_pct": "Ricarico"}
_SOLO_PRODUZIONE = {"vetro_id", "colore_int_id", "colore_est_id", "sistema_ferramenta"}


def modifica_massa(conn, pid: int, pos_ids: list[int], cambi: dict) -> dict:
    """Cambia gli stessi campi su piu' serramenti e li ricalcola. Si salva tutto o niente: se un serramento
    non si calcola con i nuovi valori, non cambia nessuno. Vetro, colori e ferramenta valgono solo per i
    serramenti in produzione; il sistema di ferramenta solo dove il tipo di ferramenta e' quello giusto.
    Cambiando il vetro il fermavetro torna automatico (si sceglie dallo spessore)."""
    cambi = {k: v for k, v in cambi.items() if k in CAMPI_MASSA}
    if not pos_ids:
        raise ValueError("Seleziona almeno un serramento.")
    if not cambi:
        raise ValueError("Scegli cosa cambiare.")
    if "vetro_id" in cambi and cambi["vetro_id"] is not None and ct.vetro(conn, cambi["vetro_id"]) is None:
        raise ValueError("Vetro non trovato.")
    for k in ("colore_int_id", "colore_est_id"):
        if cambi.get(k) is not None and not conn.execute("SELECT 1 FROM colori WHERE id = ?", (cambi[k],)).fetchone():
            raise ValueError("Colore non trovato.")
    ferr_sistema = None
    if cambi.get("sistema_ferramenta"):
        r = conn.execute("SELECT ferramenta FROM kit WHERE sistema = ? AND attivo = 1 LIMIT 1",
                         (cambi["sistema_ferramenta"],)).fetchone()
        if r is None:
            raise ValueError("Sistema di ferramenta non trovato tra i kit caricati.")
        ferr_sistema = r["ferramenta"]
    zona = _zona(conn, pid)
    da_scrivere, saltati, errori = [], [], []
    for pos_id in dict.fromkeys(pos_ids):
        r = conn.execute("SELECT p.*, sc.ferramenta FROM posizioni p LEFT JOIN schemi sc ON sc.id = p.schema_id "
                         "WHERE p.id = ? AND p.preventivo_id = ?", (pos_id, pid)).fetchone()
        if r is None:
            continue
        vals = {}
        for k, v in cambi.items():
            if k in _SOLO_PRODUZIONE and r["modalita"] != "produzione":
                continue
            if k == "sistema_ferramenta" and v and r["ferramenta"] != ferr_sistema:
                continue
            vals[k] = v
        if "vetro_id" in vals and vals["vetro_id"] != r["vetro_id"]:
            vals["fermavetro_id"] = None
        vals = {k: v for k, v in vals.items() if r[k] != v}
        if not vals:
            saltati.append(r["nome"])
            continue
        try:
            calc = calcola(conn, {**dict(r), **vals}, zona=zona)
        except ValueError as e:
            errori.append(f"{r['nome']}: {e}")
            continue
        da_scrivere.append((pos_id, vals, calc))
    if errori:
        raise ValueError("nessun serramento cambiato. " + "; ".join(errori))
    with conn:
        for pos_id, vals, calc in da_scrivere:
            conn.execute(f"UPDATE posizioni SET {', '.join(k + ' = ?' for k in vals)} WHERE id = ?",
                         list(vals.values()) + [pos_id])
            _scrivi_calcolo(conn, pos_id, calc)
    return {"cambiati": len(da_scrivere), "invariati": saltati}


def copia_posizioni(conn, da_pid: int, a_pid: int) -> None:
    """Per le revisioni del preventivo: le posizioni con il loro calcolo."""
    cols = ["ordine"] + CAMPI + ["calcolo", "calcolato_il", "costo_materiali", "costo_lavorazione", "costo_posa",
                                 "spese_generali", "prezzo_unitario", "prezzo_posa", "avvisi"]
    conn.execute(f"INSERT INTO posizioni (preventivo_id, {', '.join(cols)}) SELECT ?, {', '.join(cols)} "
                 "FROM posizioni WHERE preventivo_id = ? ORDER BY ordine, id", (a_pid, da_pid))


def totali_posizioni(conn, pid: int) -> dict:
    """Costi diretti e prezzi delle posizioni per tipo di riga del preventivo (per i totali e la commessa)."""
    out = {"materiale": {"costo": 0.0, "prezzo": 0.0}, "lavorazione": {"costo": 0.0, "prezzo": 0.0},
           "posa": {"costo": 0.0, "prezzo": 0.0}, "spese_generali": 0.0, "n": 0, "con_avvisi": 0,
           "da_calcolare": 0}
    for r in posizioni(conn, pid):
        out["n"] += 1
        if r["calcolato_il"] is None:
            out["da_calcolare"] += 1
            continue
        if r["avvisi"]:
            out["con_avvisi"] += 1
        qn = r["quantita"] or 1
        mat, lav = (r["costo_materiali"] or 0) * qn, (r["costo_lavorazione"] or 0) * qn
        prodotto = cent((r["prezzo_unitario"] or 0) * qn)
        # il prezzo del prodotto si divide tra materiali e lavorazione in proporzione ai costi
        quota = mat / (mat + lav) if (mat + lav) else 1.0
        out["materiale"]["costo"] += cent(mat)
        out["lavorazione"]["costo"] += cent(lav)
        out["materiale"]["prezzo"] += cent(prodotto * quota)
        out["lavorazione"]["prezzo"] += cent(prodotto - cent(prodotto * quota))
        out["posa"]["costo"] += cent((r["costo_posa"] or 0) * qn)
        out["posa"]["prezzo"] += cent((r["prezzo_posa"] or 0) * qn)
        out["spese_generali"] += cent((r["spese_generali"] or 0) * qn)
    return out


def materiali(conn, pid: int) -> dict[int, float]:
    """Materiali delle posizioni (nell'unita' dell'articolo) per l'impegno del magazzino: profili in barre
    dalla lunghezza pagata, vetri in m2, guarnizioni in m, accessori in pezzi."""
    out: dict[int, float] = {}
    for r in posizioni(conn, pid):
        calc = calcolo_salvato(r)
        if not calc or calc.get("modalita") != "produzione":
            continue
        qn = r["quantita"] or 1
        visti_profili = set()
        for b in calc.get("barre", []):
            art = conn.execute("SELECT * FROM articoli WHERE codice = ?", (b["codice"],)).fetchone()
            if art is None:
                continue
            visti_profili.add(art["id"])
            try:
                quantita = s.converti(b["pagata_mm"] / 1000, "m", art["um"], art)
            except ValueError:
                quantita = b["pagata_mm"] / 1000
            out[art["id"]] = out.get(art["id"], 0.0) + quantita
        for riga in calc.get("righe", []):
            aid = riga.get("articolo_id")
            if not aid or riga["tipo"] == "profilo" or not riga.get("quantita"):
                continue
            art = conn.execute("SELECT * FROM articoli WHERE id = ?", (aid,)).fetchone()
            if art is None:
                continue
            quantita = riga["quantita"] * qn
            if riga.get("um") and riga["um"] != art["um"]:
                try:
                    quantita = s.converti(quantita, riga["um"], art["um"], art)
                except ValueError:
                    pass
            out[aid] = out.get(aid, 0.0) + quantita
    return out


# ------------------------------------------------------------------ lista di taglio e ordini

def lista_taglio(conn, preventivi_ids: list[int], *, usa_spezzoni: bool = True) -> dict:
    """Ottimizzazione su tutte le posizioni dei preventivi indicati (es. quelli di una commessa), per profilo
    e colore, usando prima gli spezzoni in magazzino."""
    imp = impostazioni(conn)
    gruppi: dict[tuple, dict] = {}
    for pid in preventivi_ids:
        for r in posizioni(conn, pid):
            calc = calcolo_salvato(r)
            if not calc or calc.get("modalita") != "produzione":
                continue
            colore = "/".join(x for x in (calc.get("colore_int"), calc.get("colore_est")) if x) or None
            for riga in calc["righe"]:
                if riga["tipo"] != "profilo" or not riga.get("articolo_id") or not riga.get("misura"):
                    continue
                g = gruppi.setdefault((riga["articolo_id"], colore), {"pezzi": [], "codice": riga["codice"]})
                for _ in range(int(round(riga["pezzi"])) * (r["quantita"] or 1)):
                    g["pezzi"].append(ot.Pezzo(riga["misura"], f"{r['nome']} · {riga['descrizione']}",
                                               {"posizione_id": r["id"], "angolo": riga.get("angolo")}))
    out = []
    for (aid, colore), g in sorted(gruppi.items(), key=lambda x: x[1]["codice"] or ""):
        art = conn.execute("SELECT * FROM articoli WHERE id = ?", (aid,)).fetchone()
        serie_barra = conn.execute("SELECT s.barra_m FROM serie s JOIN schemi sc ON sc.serie_id = s.id "
                                   "JOIN righe_schema r ON r.schema_id = sc.id WHERE r.articolo_id = ? "
                                   "AND s.barra_m IS NOT NULL LIMIT 1", (aid,)).fetchone()
        barra_mm = (art["lunghezza_barra_m"] or (serie_barra["barra_m"] if serie_barra else None)
                    or imp["conf_barra_m"]) * 1000
        disponibili = [(r["id"], r["lunghezza_mm"]) for r in conn.execute(
            "SELECT id, lunghezza_mm FROM spezzoni WHERE articolo_id = ? AND stato = 'disponibile' "
            "AND COALESCE(colore, '') = COALESCE(?, '')", (aid, colore))] if usa_spezzoni else []
        ris = ot.ottimizza(g["pezzi"], barra_mm, lama=imp["conf_lama_mm"], intestatura=imp["conf_intestatura_mm"],
                           lati_intestatura=int(imp["conf_intestatura_lati"]), sfrido_min=imp["conf_sfrido_min_mm"],
                           spezzoni=disponibili)
        out.append({"articolo_id": aid, "codice": art["codice"], "descrizione": art["descrizione"], "colore": colore,
                    "barra_mm": barra_mm, "kg_m": art["peso_kg_m"], **ris})
    return {"profili": out, "lama": imp["conf_lama_mm"], "intestatura": imp["conf_intestatura_mm"],
            "lati": int(imp["conf_intestatura_lati"]), "sfrido_min": imp["conf_sfrido_min_mm"]}


def registra_taglio(conn, preventivi_ids: list[int], *, commessa_id: int | None = None,
                    magazzino_id: int | None = None) -> dict:
    """Dopo il taglio: gli spezzoni usati escono dal magazzino, gli avanzi riutilizzabili entrano."""
    lista = lista_taglio(conn, preventivi_ids)
    usati = nuovi = 0
    oggi = datetime.now().isoformat(timespec="seconds")
    with conn:
        for p in lista["profili"]:
            for sid in p["spezzoni_usati"]:
                conn.execute("UPDATE spezzoni SET stato = 'usato', usato_il = ?, commessa_id = COALESCE(?, commessa_id) "
                             "WHERE id = ? AND stato = 'disponibile'", (oggi, commessa_id, sid))
                usati += 1
            for b in p["barre"]:
                if b["riutilizzabile"]:
                    conn.execute("INSERT INTO spezzoni (articolo_id, colore, lunghezza_mm, magazzino_id, origine, "
                                 "commessa_id, preventivo_id) VALUES (?,?,?,?,?,?,?)",
                                 (p["articolo_id"], p["colore"], b["residuo"], magazzino_id,
                                  "avanzo di taglio", commessa_id, preventivi_ids[0] if preventivi_ids else None))
                    nuovi += 1
    return {"spezzoni_usati": usati, "spezzoni_nuovi": nuovi}


def spezzoni_disponibili(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT sp.*, a.codice, a.descrizione, m.codice AS magazzino, c.numero AS commessa "
                        "FROM spezzoni sp JOIN articoli a ON a.id = sp.articolo_id "
                        "LEFT JOIN magazzini m ON m.id = sp.magazzino_id LEFT JOIN commesse c ON c.id = sp.commessa_id "
                        "WHERE sp.stato = 'disponibile' ORDER BY a.codice, sp.lunghezza_mm DESC").fetchall()


def scarta_spezzone(conn, sid: int) -> None:
    conn.execute("UPDATE spezzoni SET stato = 'scartato', usato_il = ? WHERE id = ? AND stato = 'disponibile'",
                 (datetime.now().isoformat(timespec="seconds"), sid))
    conn.commit()


def ordine_vetri(conn, preventivi_ids: list[int]) -> list[dict]:
    """Lastre da ordinare al vetraio: per vetro e misura, con le posizioni."""
    righe: dict[tuple, dict] = {}
    for pid in preventivi_ids:
        for r in posizioni(conn, pid):
            calc = calcolo_salvato(r)
            if not calc or calc.get("modalita") != "produzione":
                continue
            for v in calc["righe"]:
                if v["tipo"] != "vetro" or not v.get("misura"):
                    continue
                k = (v.get("codice"), round(v["misura"], 1), round(v["misura2"], 1))
                d = righe.setdefault(k, {"codice": v.get("codice"), "descrizione": v["descrizione"],
                                         "larghezza": k[1], "altezza": k[2], "pezzi": 0, "posizioni": [],
                                         "m2": 0.0})
                n = int(round(v["pezzi"])) * (r["quantita"] or 1)
                d["pezzi"] += n
                d["m2"] = round(d["m2"] + k[1] * k[2] / 1e6 * n, 3)
                d["posizioni"].append(r["nome"])
    return sorted(righe.values(), key=lambda x: (x["codice"] or "", -x["larghezza"], -x["altezza"]))


def ordini_rivendita(conn, preventivi_ids: list[int]) -> list[dict]:
    """Serramenti in rivendita da ordinare, per fornitore."""
    per: dict = {}
    for pid in preventivi_ids:
        for r in conn.execute("SELECT p.*, f.nome AS fornitore FROM posizioni p LEFT JOIN fornitori f "
                              "ON f.id = p.fornitore_id WHERE p.preventivo_id = ? AND p.modalita = 'rivendita' "
                              "ORDER BY p.ordine", (pid,)):
            g = per.setdefault(r["fornitore_id"], {"fornitore": r["fornitore"] or "Fornitore non indicato",
                                                   "fornitore_id": r["fornitore_id"], "righe": [], "totale": 0.0})
            g["righe"].append(dict(r))
            g["totale"] = cent(g["totale"] + (r["prezzo_acquisto"] or 0) * (r["quantita"] or 1))
    return list(per.values())
