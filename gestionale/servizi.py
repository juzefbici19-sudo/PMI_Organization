"""Logica del modulo inventario: articoli, prezzi datati, magazzini, movimenti.

Regola generale: si aggiunge, non si sovrascrive. Ogni prezzo, distinta e
movimento ha una data; le funzioni "a una data" restituiscono l'ultimo valore
valido a quella data, e lo storico resta interrogabile.
"""
from __future__ import annotations

import csv
import hashlib
import sqlite3
from datetime import date
from pathlib import Path

from .distinta_pdf import Distinta, RigaDistinta, leggi_pdf

Data = str | date


def _d(x: Data | None) -> str:
    if x is None:
        return date.today().isoformat()
    return x.isoformat() if isinstance(x, date) else str(x)


def _sha256(percorso: Path) -> str:
    return hashlib.sha256(percorso.read_bytes()).hexdigest()


# --------------------------------------------------------------- anagrafiche

def articolo(conn: sqlite3.Connection, codice: str) -> sqlite3.Row:
    r = conn.execute("SELECT * FROM articoli WHERE codice = ?", (codice,)).fetchone()
    if r is None:
        raise KeyError(f"Articolo non trovato: {codice}")
    return r


def assicura_articolo(conn, codice: str, *, um: str, famiglia: str = "altro",
                      descrizione: str = "", sistema=None, serie=None,
                      lunghezza_barra_m=None, peso_kg_m=None) -> int:
    """Crea l'articolo se manca; se esiste completa solo i campi vuoti."""
    r = conn.execute("SELECT * FROM articoli WHERE codice = ?", (codice,)).fetchone()
    if r is None:
        cur = conn.execute(
            "INSERT INTO articoli (codice, descrizione, famiglia, sistema, serie, um, "
            "lunghezza_barra_m, peso_kg_m) VALUES (?,?,?,?,?,?,?,?)",
            (codice, descrizione, famiglia, sistema, serie, um, lunghezza_barra_m, peso_kg_m),
        )
        return cur.lastrowid
    conn.execute(
        "UPDATE articoli SET descrizione = COALESCE(NULLIF(descrizione,''), ?), "
        "sistema = COALESCE(sistema, ?), serie = COALESCE(serie, ?), "
        "lunghezza_barra_m = COALESCE(lunghezza_barra_m, ?), peso_kg_m = COALESCE(peso_kg_m, ?) "
        "WHERE id = ?",
        (descrizione, sistema, serie, lunghezza_barra_m, peso_kg_m, r["id"]),
    )
    return r["id"]


def assicura_magazzino(conn, codice: str, nome: str | None = None) -> int:
    r = conn.execute("SELECT id FROM magazzini WHERE codice = ?", (codice,)).fetchone()
    if r:
        return r["id"]
    return conn.execute("INSERT INTO magazzini (codice, nome) VALUES (?,?)",
                        (codice, nome or codice)).lastrowid


def assicura_fornitore(conn, nome: str | None) -> int | None:
    if not nome:
        return None
    r = conn.execute("SELECT id FROM fornitori WHERE nome = ?", (nome,)).fetchone()
    if r:
        return r["id"]
    return conn.execute("INSERT INTO fornitori (nome) VALUES (?)", (nome,)).lastrowid


def assicura_commessa(conn, numero: str, cliente: str | None = None) -> int:
    r = conn.execute("SELECT id FROM commesse WHERE numero = ?", (numero,)).fetchone()
    if r:
        return r["id"]
    return conn.execute("INSERT INTO commesse (numero, cliente) VALUES (?,?)",
                        (numero, cliente)).lastrowid


def registra_caricamento(conn, tipo: str, data_riferimento: Data, file: Path | None = None,
                         note: str | None = None) -> int:
    return conn.execute(
        "INSERT INTO caricamenti (tipo, file_nome, file_sha256, data_riferimento, note) "
        "VALUES (?,?,?,?,?)",
        (tipo, file.name if file else None, _sha256(file) if file else None,
         _d(data_riferimento), note),
    ).lastrowid


# ------------------------------------------------------------------- distinte

class FileGiaImportato(Exception):
    """Lo stesso file (stesso contenuto) e' gia' stato caricato."""


def gia_importato(conn, file: Path, tipo: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM caricamenti WHERE tipo = ? AND file_sha256 = ?", (tipo, _sha256(file))
    ).fetchone() is not None


def importa_distinta(conn, sorgente: str | Path | Distinta, *, commessa: str | None = None,
                     scarica_da: str | None = None, data: Data | None = None) -> int:
    """Importa una distinta materiale. Ritorna l'id della distinta.

    Se la stessa commessa viene ricaricata, si crea una nuova versione:
    la distinta corrente e' l'ultima, le precedenti restano nello storico.
    Con `scarica_da` registra anche lo scarico dei materiali da quel magazzino.
    """
    file = None
    if isinstance(sorgente, Distinta):
        dist = sorgente
    else:
        file = Path(sorgente)
        if gia_importato(conn, file, "distinta"):
            raise FileGiaImportato(f"{file.name} e' gia' stato importato.")
        dist = leggi_pdf(file)
    numero = commessa or dist.riferimento
    if not numero:
        raise ValueError("Numero commessa non trovato nel documento: indicalo a mano.")
    data_doc = _d(data or dist.data_documento)

    with conn:
        car_id = registra_caricamento(conn, "distinta", data_doc, file,
                                      note=f"Commessa {numero}, {len(dist.righe)} righe")
        com_id = assicura_commessa(conn, numero)
        dist_id = conn.execute(
            "INSERT INTO distinte (commessa_id, caricamento_id, data_documento) VALUES (?,?,?)",
            (com_id, car_id, data_doc),
        ).lastrowid
        mag_id = assicura_magazzino(conn, scarica_da) if scarica_da else None
        for r in dist.righe:
            art_id = _articolo_da_riga(conn, r)
            conn.execute(
                "INSERT INTO righe_distinta (distinta_id, articolo_id, quantita, um, n_barre, "
                "peso_kg, lunghezza_utilizzata_m, sfrido_pct, larghezza_mm, altezza_mm, "
                "n_pezzi, codice_ident) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (dist_id, art_id, r.quantita, r.um, r.n_barre, r.peso_kg,
                 r.lunghezza_utilizzata_m, r.sfrido_pct, r.larghezza_mm, r.altezza_mm,
                 r.n_pezzi, r.codice_ident),
            )
            if mag_id:
                conn.execute(
                    "INSERT INTO movimenti (data, tipo, articolo_id, magazzino_id, quantita, "
                    "commessa_id, caricamento_id, note) VALUES (?,?,?,?,?,?,?,?)",
                    (data_doc, "scarico", art_id, mag_id, -r.quantita, com_id, car_id,
                     f"Scarico distinta {numero}"),
                )
    return dist_id


def _articolo_da_riga(conn, r: RigaDistinta) -> int:
    return assicura_articolo(
        conn, r.codice, um=r.um, famiglia=r.famiglia, descrizione=r.descrizione,
        sistema=r.sistema, serie=r.serie, lunghezza_barra_m=r.lunghezza_barra_m,
        peso_kg_m=r.peso_kg_m,
    )


def distinta_corrente(conn, commessa: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT d.* FROM distinte d JOIN commesse c ON c.id = d.commessa_id "
        "WHERE c.numero = ? ORDER BY d.data_documento DESC, d.id DESC LIMIT 1",
        (commessa,),
    ).fetchone()


def righe_distinta(conn, distinta_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT rd.*, a.codice, a.descrizione, a.famiglia FROM righe_distinta rd "
        "JOIN articoli a ON a.id = rd.articolo_id WHERE rd.distinta_id = ? ORDER BY rd.id",
        (distinta_id,),
    ).fetchall()


# --------------------------------------------------------------------- prezzi

def aggiungi_prezzo(conn, codice: str, prezzo: float, um_prezzo: str, valido_dal: Data, *,
                    fornitore: str | None = None, finitura: str | None = None,
                    caricamento_id: int | None = None) -> int:
    art = articolo(conn, codice)
    return conn.execute(
        "INSERT INTO prezzi (articolo_id, fornitore_id, finitura, prezzo, um_prezzo, "
        "valido_dal, caricamento_id) VALUES (?,?,?,?,?,?,?)",
        (art["id"], assicura_fornitore(conn, fornitore), finitura, float(prezzo), um_prezzo,
         _d(valido_dal), caricamento_id),
    ).lastrowid


def prezzo_valido(conn, articolo_id: int, alla_data: Data | None = None,
                  fornitore_id: int | None = None) -> sqlite3.Row | None:
    """Ultimo prezzo con 'valido_dal' non successivo alla data richiesta.
    Usa il fornitore indicato o, se l'articolo ne ha uno preferito, quello;
    se quel fornitore non ha prezzi, l'ultimo prezzo di qualsiasi fornitore."""
    if fornitore_id is None:
        r = conn.execute("SELECT fornitore_id FROM articoli WHERE id = ?", (articolo_id,)).fetchone()
        fornitore_id = r["fornitore_id"] if r and "fornitore_id" in r.keys() else None
    sql = ("SELECT p.*, f.nome AS fornitore FROM prezzi p LEFT JOIN fornitori f ON f.id = p.fornitore_id "
           "WHERE p.articolo_id = ? AND p.valido_dal <= ? ")
    if fornitore_id:
        r = conn.execute(sql + "AND p.fornitore_id = ? ORDER BY p.valido_dal DESC, p.id DESC LIMIT 1",
                         (articolo_id, _d(alla_data), fornitore_id)).fetchone()
        if r is not None:
            return r
    return conn.execute(sql + "ORDER BY p.valido_dal DESC, p.id DESC LIMIT 1",
                        (articolo_id, _d(alla_data))).fetchone()


def storico_prezzi(conn, codice: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT p.id, p.valido_dal, p.prezzo, p.um_prezzo, p.finitura, p.fornitore_id, f.nome AS fornitore, "
        "c.file_nome, p.inserito_il, fa.id AS fattura_id, fa.numero AS fattura_numero "
        "FROM prezzi p JOIN articoli a ON a.id = p.articolo_id "
        "LEFT JOIN fornitori f ON f.id = p.fornitore_id "
        "LEFT JOIN caricamenti c ON c.id = p.caricamento_id "
        "LEFT JOIN fatture fa ON fa.caricamento_id = p.caricamento_id AND p.caricamento_id IS NOT NULL "
        "WHERE a.codice = ? ORDER BY p.valido_dal, p.id",
        (codice,),
    ).fetchall()


def importa_listino(conn, percorso: str | Path, valido_dal: Data, *,
                    fornitore: str | None = None) -> int:
    """Importa un listino CSV o Excel. Colonne richieste: codice, prezzo, um.
    Facoltative: descrizione, famiglia, fornitore, finitura.
    Gli articoli mancanti vengono creati. Ritorna il numero di prezzi inseriti."""
    percorso = Path(percorso)
    righe = list(_leggi_tabella(percorso))
    n = 0
    with conn:
        car_id = registra_caricamento(conn, "listino", valido_dal, percorso,
                                      note=f"Fornitore: {fornitore or '-'}")
        for r in righe:
            codice = (r.get("codice") or "").strip()
            if not codice or r.get("prezzo") in (None, ""):
                continue
            um = (r.get("um") or "pz").strip()
            assicura_articolo(conn, codice, um=um, descrizione=(r.get("descrizione") or "").strip(),
                              famiglia=(r.get("famiglia") or "altro").strip())
            prezzo = r["prezzo"]
            if isinstance(prezzo, str):
                prezzo = float(prezzo.replace("€", "").strip().replace(".", "").replace(",", ".")) \
                    if "," in prezzo else float(prezzo.replace("€", "").strip())
            aggiungi_prezzo(conn, codice, prezzo, um, valido_dal,
                            fornitore=(r.get("fornitore") or fornitore),
                            finitura=r.get("finitura") or None, caricamento_id=car_id)
            n += 1
    return n


def _leggi_tabella(percorso: Path):
    if percorso.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        ws = load_workbook(percorso, read_only=True, data_only=True).active
        it = ws.iter_rows(values_only=True)
        intest = [str(c or "").strip().lower() for c in next(it)]
        for valori in it:
            yield dict(zip(intest, valori))
    else:
        testo = percorso.read_text(encoding="utf-8-sig")
        dialetto = csv.Sniffer().sniff(testo.splitlines()[0], delimiters=";,\t")
        for r in csv.DictReader(testo.splitlines(), dialect=dialetto):
            yield {k.strip().lower(): v for k, v in r.items() if k}


# ---------------------------------------------------------------- conversioni

def converti(quantita: float, da_um: str, a_um: str, art: sqlite3.Row) -> float:
    """Converte una quantita' tra unita' di misura (es. barre -> kg per i profili)."""
    if da_um == a_um:
        return quantita
    lb, kgm = art["lunghezza_barra_m"], art["peso_kg_m"]
    metri = None
    if da_um == "barre" and lb:
        metri = quantita * lb
    elif da_um == "m":
        metri = quantita
    elif da_um == "kg" and kgm:
        metri = quantita / kgm
    if metri is not None:
        if a_um == "m":
            return metri
        if a_um == "kg" and kgm:
            return metri * kgm
        if a_um == "barre" and lb:
            return metri / lb
    raise ValueError(f"Conversione {da_um} -> {a_um} non possibile per {art['codice']}")


def valore(conn, art: sqlite3.Row, quantita: float, alla_data: Data | None = None):
    """(prezzo_row, valore) della quantita' nell'unita' dell'articolo.
    Valore None se manca il prezzo o se l'unita' del prezzo non si converte (es. prezzo al kg senza peso al metro)."""
    p = prezzo_valido(conn, art["id"], alla_data)
    if p is None:
        return None, None
    try:
        q = converti(quantita, art["um"], p["um_prezzo"], art)
    except ValueError:
        return p, None
    from .numeri import cent
    return p, cent(q * p["prezzo"])


# ------------------------------------------------------------------ magazzino

def movimento(conn, tipo: str, codice: str, quantita: float, magazzino: str, *,
              data: Data | None = None, commessa: str | None = None, note: str | None = None,
              caricamento_id: int | None = None) -> int:
    art = articolo(conn, codice)
    with conn:
        return conn.execute(
            "INSERT INTO movimenti (data, tipo, articolo_id, magazzino_id, quantita, "
            "commessa_id, caricamento_id, note) VALUES (?,?,?,?,?,?,?,?)",
            (_d(data), tipo, art["id"], assicura_magazzino(conn, magazzino), quantita,
             assicura_commessa(conn, commessa) if commessa else None, caricamento_id, note),
        ).lastrowid


def carico(conn, codice, quantita, magazzino, **kw) -> int:
    return movimento(conn, "carico", codice, abs(quantita), magazzino, **kw)


def scarico(conn, codice, quantita, magazzino, **kw) -> int:
    return movimento(conn, "scarico", codice, -abs(quantita), magazzino, **kw)


def trasferisci(conn, codice, quantita, da: str, a: str, **kw) -> None:
    movimento(conn, "trasferimento", codice, -abs(quantita), da, **kw)
    movimento(conn, "trasferimento", codice, abs(quantita), a, **kw)


def giacenze(conn, alla_data: Data | None = None, magazzino: str | None = None) -> list[sqlite3.Row]:
    sql = (
        "SELECT a.*, m.codice AS magazzino, SUM(mv.quantita) AS giacenza "
        "FROM movimenti mv JOIN articoli a ON a.id = mv.articolo_id "
        "JOIN magazzini m ON m.id = mv.magazzino_id WHERE mv.data <= ? "
    )
    par: list = [_d(alla_data)]
    if magazzino:
        sql += "AND m.codice = ? "
        par.append(magazzino)
    sql += "GROUP BY a.id, m.id HAVING ABS(SUM(mv.quantita)) > 1e-9 ORDER BY m.codice, a.famiglia, a.codice"
    return conn.execute(sql, par).fetchall()


def registra_inventario_fisico(conn, magazzino: str, conteggi: dict[str, float],
                               data: Data | None = None) -> int:
    """Conteggio fisico a una data: crea solo le rettifiche necessarie.
    Ritorna il numero di rettifiche registrate."""
    data = _d(data)
    attuali = {r["codice"]: r["giacenza"] for r in giacenze(conn, data, magazzino)}
    car_id = registra_caricamento(conn, "inventario", data, note=f"Magazzino {magazzino}")
    n = 0
    for codice, contato in conteggi.items():
        diff = float(contato) - attuali.get(codice, 0.0)
        if abs(diff) > 1e-9:
            movimento(conn, "rettifica", codice, diff, magazzino, data=data,
                      caricamento_id=car_id, note="Rettifica da inventario fisico")
            n += 1
    conn.commit()
    return n


def inventario_valorizzato(conn, alla_data: Data | None = None,
                           magazzino: str | None = None) -> list[dict]:
    out = []
    for g in giacenze(conn, alla_data, magazzino):
        p, v = valore(conn, g, g["giacenza"], alla_data)
        out.append({
            "magazzino": g["magazzino"], "codice": g["codice"], "descrizione": g["descrizione"],
            "famiglia": g["famiglia"], "giacenza": round(g["giacenza"], 3), "um": g["um"],
            "prezzo": p["prezzo"] if p else None, "um_prezzo": p["um_prezzo"] if p else None,
            "prezzo_valido_dal": p["valido_dal"] if p else None, "valore": v,
        })
    return out


def distinta_valorizzata(conn, commessa: str, alla_data: Data | None = None) -> list[dict]:
    """Costo materiali della distinta corrente di una commessa: base del preventivo."""
    d = distinta_corrente(conn, commessa)
    if d is None:
        raise KeyError(f"Nessuna distinta per la commessa {commessa}")
    out = []
    for r in righe_distinta(conn, d["id"]):
        art = conn.execute("SELECT * FROM articoli WHERE id = ?", (r["articolo_id"],)).fetchone()
        p, v = valore(conn, art, r["quantita"], alla_data)
        out.append({
            "codice": r["codice"], "descrizione": r["descrizione"], "famiglia": r["famiglia"],
            "quantita": r["quantita"], "um": r["um"],
            "prezzo": p["prezzo"] if p else None, "um_prezzo": p["um_prezzo"] if p else None,
            "valore": v,
        })
    return out


def esporta_excel(righe: list[dict], percorso: str | Path, titolo: str = "Inventario") -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = titolo[:31]
    if righe:
        colonne = list(righe[0].keys())
        ws.append(colonne)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in righe:
            ws.append([r[k] for k in colonne])
        n = len(righe) + 1
        campo = "valore" if "valore" in colonne else ("importo" if "importo" in colonne else None)
        if campo:
            col = chr(ord("A") + colonne.index(campo))
            ws.append([])
            ws.append(["Totale"] + [None] * (colonne.index(campo) - 1) + [f"=SUM({col}2:{col}{n})"])
    percorso = Path(percorso)
    percorso.parent.mkdir(parents=True, exist_ok=True)
    wb.save(percorso)
    return percorso
