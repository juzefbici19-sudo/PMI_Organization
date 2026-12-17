"""Cataloghi in PDF dei fornitori.

Il PDF resta dentro il catalogo e si sfoglia dal programma. Al caricamento si legge il testo di ogni pagina
(per cercare e per trovare i codici articolo); le immagini delle pagine si fanno quando servono e restano
in archivio. Una pagina intera, o un riquadro (la sezione di un profilo, la foto di una finestra), si collega
con un clic alla serie, alla tipologia o all'articolo giusto e poi compare li'.
Le distinte di taglio e le regole dei kit si leggono solo dai formati che un lettore conosce (vedi
lettori_cataloghi/): ogni produttore impagina a modo suo e spesso le regole sono nei disegni. Per gli altri
le prepara Claude dal PDF (vedi cataloghi_dati/).

I file stanno in dati/archivio_file/cataloghi/<catalogo>/: nel database solo percorsi relativi, cosi' la
cartella del programma si puo' spostare.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
import time
from pathlib import Path

log = logging.getLogger(__name__)

CARTELLA = "cataloghi"
IN_ARRIVO = "_in_arrivo"           # PDF caricati e non ancora confermati
# codici con lettere e cifre (PR78101, PRG106, LA2130); i soli numeri (Roto 742199) a inizio o fine riga,
# dove i cataloghi mettono la colonna del codice (in mezzo al testo sono quasi sempre misure)
CODICE = re.compile(r"\b([A-Z]{1,5}[-.]?\d{3,8}[A-Z0-9]{0,4})\b")
NUMERICO_INIZIO = re.compile(r"^\s*(\d{6,7})\s+(?=\S*[A-Za-z])")
NUMERICO_FINE = re.compile(r"(?<=[A-Za-z])\S*\s+(\d{6,7})\s*$")
NUMERICO = re.compile(r"\b(\d{6,7})\b")
DPI_MINIATURA = 40
DPI_PAGINA = 110
DPI_RITAGLIO = 150


class ErrorePdf(ValueError):
    pass


def migra(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS documenti_catalogo (
        id           INTEGER PRIMARY KEY,
        catalogo_id  INTEGER NOT NULL REFERENCES cataloghi(id) ON DELETE CASCADE,
        file         TEXT NOT NULL,          -- percorso dentro archivio_file
        nome_file    TEXT NOT NULL,
        edizione     TEXT,                   -- codice ed edizione letti dal PDF (es. CTL_107_IT v0 02/2024)
        pagine       INTEGER NOT NULL DEFAULT 0,
        sha256       TEXT,
        caricato_il  TEXT NOT NULL DEFAULT (datetime('now','localtime')));
    CREATE TABLE IF NOT EXISTS pagine_catalogo (
        id           INTEGER PRIMARY KEY,
        documento_id INTEGER NOT NULL REFERENCES documenti_catalogo(id) ON DELETE CASCADE,
        numero       INTEGER NOT NULL,       -- dalla prima pagina del PDF, da 1
        testo        TEXT,
        codici       TEXT,                   -- JSON: codici articolo trovati nella pagina
        UNIQUE (documento_id, numero));
    CREATE TABLE IF NOT EXISTS immagini_catalogo (
        id           INTEGER PRIMARY KEY,
        documento_id INTEGER NOT NULL REFERENCES documenti_catalogo(id) ON DELETE CASCADE,
        pagina       INTEGER NOT NULL,
        x0 REAL, y0 REAL, x1 REAL, y1 REAL,  -- riquadro in frazioni della pagina; vuoto = pagina intera
        file         TEXT,                   -- immagine del riquadro (percorso dentro archivio_file)
        descrizione  TEXT,
        serie_id     INTEGER REFERENCES serie(id),
        schema_id    INTEGER REFERENCES schemi(id),
        articolo_id  INTEGER REFERENCES articoli(id),
        kit_id       INTEGER REFERENCES kit(id),
        CHECK (serie_id IS NOT NULL OR schema_id IS NOT NULL OR articolo_id IS NOT NULL OR kit_id IS NOT NULL));
    CREATE INDEX IF NOT EXISTS ix_immagini_schema ON immagini_catalogo(schema_id);
    CREATE INDEX IF NOT EXISTS ix_immagini_articolo ON immagini_catalogo(articolo_id);
    CREATE INDEX IF NOT EXISTS ix_immagini_kit ON immagini_catalogo(kit_id);
    CREATE INDEX IF NOT EXISTS ix_pagine_documento ON pagine_catalogo(documento_id, numero);
    """)
    conn.commit()


def _pdfium():
    try:
        import pypdfium2 as pdfium          # arriva con pdfplumber, gia' usato per le fatture
    except ImportError as e:                # pragma: no cover
        raise ErrorePdf("manca la libreria pypdfium2 per leggere i PDF.") from e
    return pdfium


def _apri(percorso: Path):
    try:
        return _pdfium().PdfDocument(str(percorso))
    except Exception as e:                   # file rovinato o non PDF
        raise ErrorePdf("il file non è un PDF leggibile.") from e


def _nome_sicuro(nome: str) -> str:
    base = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in Path(nome).name).strip() or "catalogo.pdf"
    return base if base.lower().endswith(".pdf") else base + ".pdf"


def codici_nel_testo(testo: str, noti: set[str]) -> list[str]:
    """Codici articolo in una pagina: quelli con lettere e cifre, e i soli numeri se sono gia' articoli
    o se aprono una riga seguita da una descrizione."""
    trovati = dict.fromkeys(CODICE.findall(testo or ""))
    for riga in (testo or "").splitlines():
        for m in (NUMERICO_INIZIO.match(riga), NUMERICO_FINE.search(riga)):
            if m:
                trovati.setdefault(m.group(1))
    for n in NUMERICO.findall(testo or ""):
        if n in noti:
            trovati.setdefault(n)
    return list(trovati)


def testi(percorso: Path) -> list[str]:
    """Il testo di ogni pagina, in ordine."""
    pdf = _apri(percorso)
    out = []
    try:
        for i in range(len(pdf)):
            p = pdf[i]
            tp = p.get_textpage()
            out.append(tp.get_text_range().replace("\r\n", "\n").replace("\ufffe", ""))
            tp.close()
            p.close()
    finally:
        pdf.close()
    return out


def metti_in_arrivo(archivio: Path, dati: bytes) -> str:
    """Tiene il PDF appena caricato finche' non si conferma cosa farne; da' la sua impronta.
    I PDF lasciati li' da piu' di due giorni si tolgono."""
    if archivio is None:
        raise ErrorePdf("i PDF si possono allegare solo con il database su disco.")
    if not dati[:5] == b"%PDF-":
        raise ErrorePdf("il file non è un PDF.")
    cartella = archivio / CARTELLA / IN_ARRIVO
    cartella.mkdir(parents=True, exist_ok=True)
    limite = time.time() - 2 * 86400
    for vecchio in cartella.glob("*.pdf"):
        if vecchio.stat().st_mtime < limite:
            vecchio.unlink(missing_ok=True)
    impronta = hashlib.sha256(dati).hexdigest()
    (cartella / f"{impronta}.pdf").write_bytes(dati)
    return impronta


def file_in_arrivo(archivio: Path, impronta: str) -> Path:
    if archivio is None or not re.fullmatch(r"[0-9a-f]{64}", impronta or ""):
        raise ErrorePdf("file non valido.")
    f = archivio / CARTELLA / IN_ARRIVO / f"{impronta}.pdf"
    if not f.exists():
        raise ErrorePdf("il PDF caricato non c'è più: caricalo di nuovo.")
    return f


def togli_da_arrivo(archivio: Path, impronta: str) -> None:
    try:
        file_in_arrivo(archivio, impronta).unlink(missing_ok=True)
    except ErrorePdf:
        pass


def carica(conn, catalogo_id: int, dati: bytes, nome_file: str, archivio: Path, *,
           edizione: str | None = None) -> dict:
    """Allega il PDF al catalogo: lo salva in archivio e ne legge il testo pagina per pagina."""
    if archivio is None:
        raise ErrorePdf("i PDF si possono allegare solo con il database su disco.")
    if not dati[:5] == b"%PDF-":
        raise ErrorePdf("il file non è un PDF.")
    if not conn.execute("SELECT 1 FROM cataloghi WHERE id = ?", (catalogo_id,)).fetchone():
        raise ErrorePdf("catalogo non trovato.")
    impronta = hashlib.sha256(dati).hexdigest()
    if conn.execute("SELECT 1 FROM documenti_catalogo WHERE catalogo_id = ? AND sha256 = ?",
                    (catalogo_id, impronta)).fetchone():
        raise ErrorePdf("questo PDF è già allegato al catalogo.")
    cartella = archivio / CARTELLA / str(catalogo_id)
    cartella.mkdir(parents=True, exist_ok=True)
    nome = _nome_sicuro(nome_file)
    dest, n = cartella / nome, 1
    while dest.exists():
        n += 1
        dest = cartella / f"{Path(nome).stem}_{n}.pdf"
    dest.write_bytes(dati)
    try:
        noti = {r[0] for r in conn.execute("SELECT codice FROM articoli")}
        pagine = [(i + 1, t, json.dumps(codici_nel_testo(t, noti))) for i, t in enumerate(testi(dest))]
        with conn:
            did = conn.execute("INSERT INTO documenti_catalogo (catalogo_id, file, nome_file, edizione, pagine, sha256) "
                               "VALUES (?,?,?,?,?,?)", (catalogo_id, dest.relative_to(archivio).as_posix(),
                                                        Path(nome_file).name, edizione, len(pagine),
                                                        impronta)).lastrowid
            conn.executemany("INSERT INTO pagine_catalogo (documento_id, numero, testo, codici) VALUES (?,?,?,?)",
                             [(did,) + p for p in pagine])
    except Exception:
        dest.unlink(missing_ok=True)          # niente file orfani se qualcosa va storto
        raise
    codici = {c for _, _, js in pagine for c in json.loads(js)}
    return {"documento_id": did, "pagine": len(pagine), "codici_noti": len(codici & noti),
            "codici_nuovi": len(codici - noti)}


def documenti(conn, catalogo_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT d.*, (SELECT COUNT(*) FROM immagini_catalogo i WHERE i.documento_id = d.id) AS n_collegate "
                        "FROM documenti_catalogo d WHERE d.catalogo_id = ? ORDER BY d.id", (catalogo_id,)).fetchall()


def documento(conn, documento_id: int):
    return conn.execute("SELECT * FROM documenti_catalogo WHERE id = ?", (documento_id,)).fetchone()


def pagina(conn, documento_id: int, numero: int):
    return conn.execute("SELECT * FROM pagine_catalogo WHERE documento_id = ? AND numero = ?",
                        (documento_id, numero)).fetchone()


def cerca(conn, catalogo_id: int, testo: str, limite: int = 60) -> list[dict]:
    """Pagine dei PDF del catalogo che contengono il testo (o il codice)."""
    testo = (testo or "").strip()
    if len(testo) < 2:
        return []
    out = []
    for r in conn.execute("SELECT p.documento_id, p.numero, p.testo FROM pagine_catalogo p JOIN documenti_catalogo d "
                          "ON d.id = p.documento_id WHERE d.catalogo_id = ? AND p.testo LIKE ? ORDER BY d.id, p.numero "
                          "LIMIT ?", (catalogo_id, f"%{testo}%", limite)):
        i = r["testo"].lower().find(testo.lower())
        estratto = " ".join(r["testo"][max(0, i - 60): i + len(testo) + 60].split())
        out.append({"documento_id": r["documento_id"], "numero": r["numero"], "estratto": estratto})
    return out


def pagine_con_codice(conn, codice: str) -> list[sqlite3.Row]:
    """Dove compare un codice articolo nei PDF dei cataloghi (per la scheda dell'articolo)."""
    return conn.execute("SELECT p.documento_id, p.numero, d.catalogo_id, c.nome AS catalogo FROM pagine_catalogo p "
                        "JOIN documenti_catalogo d ON d.id = p.documento_id JOIN cataloghi c ON c.id = d.catalogo_id "
                        "WHERE EXISTS (SELECT 1 FROM json_each(p.codici) j WHERE j.value = ?) "
                        "ORDER BY c.nome, p.numero LIMIT 30", (codice,)).fetchall()


TITOLO = re.compile(r"^\s*\d{1,2}(?:\.\d{1,2}){1,4}\.?\s+([A-Za-zÀ-ÿ][^\d]{2,80})$")   # "7.1.2 Sicurezza"


def descrizione_proposta(testo: str, codice: str) -> str:
    """Descrizione per un codice trovato nel PDF: il titolo di sezione piu' vicino sopra il codice
    (es. "7.1.2 Sicurezza") e il resto della riga, senza i numeri sciolti. Da controllare."""
    righe = (testo or "").splitlines()
    i = next((n for n, x in enumerate(righe) if codice in x), None)
    if i is None:
        return ""
    titolo = next((m.group(1).strip() for x in reversed(righe[:i]) if (m := TITOLO.match(x))), "")
    resto = [p for p in righe[i].replace(codice, " ").split() if not re.fullmatch(r"[\d.,/–\-|]+", p)]
    parti = [x for x in (titolo, " ".join(resto)) if x]
    return " · ".join(parti)[:110]


def codici_trovati(conn, catalogo_id: int) -> dict:
    """Codici trovati nei PDF del catalogo: quelli gia' in Articoli (con il link) e quelli nuovi, con la
    pagina e una descrizione proposta (da controllare) per aggiungerli."""
    noti = {r["codice"]: r for r in conn.execute("SELECT id, codice, descrizione, famiglia FROM articoli")}
    visti: dict[str, dict] = {}
    for r in conn.execute("SELECT p.documento_id, p.numero, p.testo, p.codici FROM pagine_catalogo p "
                          "JOIN documenti_catalogo d ON d.id = p.documento_id WHERE d.catalogo_id = ? "
                          "ORDER BY d.id, p.numero", (catalogo_id,)):
        for cod in json.loads(r["codici"] or "[]"):
            v = visti.get(cod)
            if v is None:
                a = noti.get(cod)
                visti[cod] = v = {"codice": cod, "pagine": [], "documento_id": r["documento_id"],
                                  "articolo": dict(a) if a else None,
                                  "descrizione": a["descrizione"] if a else descrizione_proposta(r["testo"], cod)}
            if len(v["pagine"]) < 5 and r["numero"] not in v["pagine"]:
                v["pagine"].append(r["numero"])
    tutti = sorted(visti.values(), key=lambda x: (x["pagine"][0], x["codice"]))
    return {"noti": [v for v in tutti if v["articolo"]], "nuovi": [v for v in tutti if not v["articolo"]]}


def riconosci(percorso: Path, nome_file: str | None = None, t: list[str] | None = None):
    """Testo delle pagine, che catalogo e' (info del lettore) e i dati da importare (None se non si
    importano). Un solo punto per l'esame del PDF e per la conferma, cosi' leggono le stesse cose."""
    from . import lettori_cataloghi as lc
    t = testi(percorso) if t is None else t
    info = lc.riconosci(t, nome_file=nome_file)
    try:
        dati = lc.leggi(info, t, pdf=percorso)
    except Exception as e:          # un PDF impaginato in modo strano non deve fermare l'aggiunta
        log.warning("lettura del catalogo %s non riuscita: %s", nome_file or percorso.name, e)
        if info:
            info = {**info, "conosciuta": False, "avviso": (
                "Ho riconosciuto il catalogo ma non sono riuscito a leggerne le tabelle: si allega il PDF "
                "(pagine e codici) senza importare le distinte.")}
        dati = None
    return t, info, dati


def esamina(conn, archivio: Path, impronta: str, nome_file: str | None = None) -> dict:
    """Cosa c'e' nel PDF appena caricato, senza salvare niente: che catalogo e' (se un lettore lo riconosce),
    i dati che se ne possono importare, i codici articolo trovati e i cataloghi gia' presenti dello stesso
    documento, con i codici che nella nuova edizione non ci sono piu'."""
    from . import cataloghi as ct
    pdf = file_in_arrivo(archivio, impronta)
    t = testi(pdf)
    if not any(x.strip() for x in t):
        raise ErrorePdf("nel PDF non c'è testo (forse è una scansione): si può solo allegare e sfogliare.")
    t, info, dati = riconosci(pdf, nome_file, t)
    noti = {r[0] for r in conn.execute("SELECT codice FROM articoli")}
    trovati: dict[str, dict] = {}
    for n, x in enumerate(t, 1):
        for cod in codici_nel_testo(x, noti):
            trovati.setdefault(cod, {"codice": cod, "pagina": n, "descrizione": descrizione_proposta(x, cod)})
    nuovi = [v for k, v in trovati.items() if k not in noti]
    candidati = []
    if info:
        candidati = conn.execute("SELECT * FROM cataloghi WHERE nome = ? OR (marca IS NOT NULL AND marca = ?) "
                                 "ORDER BY (nome = ?) DESC, attivo DESC, anno DESC, id DESC",
                                 (info["nome"], info.get("marca"), info["nome"])).fetchall()
    spariti = []
    if candidati and not dati:      # edizione nuova: cosa del catalogo che hai non e' piu' nel PDF
        usati = {a["codice"] for a in ct.articoli_usati(conn, candidati[0]["id"])}
        spariti = sorted(c for c in usati if c not in trovati and any(ch.isdigit() for ch in c))
    gia = conn.execute("SELECT d.catalogo_id, c.nome FROM documenti_catalogo d JOIN cataloghi c ON c.id = d.catalogo_id "
                       "WHERE d.sha256 = ?", (impronta,)).fetchall()
    return {"impronta": impronta, "pagine": len(t), "info": info, "dati": dati,
            "prova": ct.anteprima_dati(conn, dati) if dati else None,
            "codici_noti": len(set(trovati) & noti), "codici_nuovi": len(nuovi), "esempi": nuovi[:12],
            "candidati": candidati, "spariti": spariti, "gia_allegato": gia,
            # per riconoscere chi lo vende: i codici trovati e le pagine dove di solito c'e' il rivenditore
            "codici": sorted(trovati), "testi_inizio": t[:3] + t[-2:]}


# ------------------------------------------------------------------ immagini

def _file_pdf(archivio: Path, doc) -> Path:
    p = (archivio / doc["file"]).resolve()
    if archivio.resolve() not in p.parents:
        raise ErrorePdf("percorso del PDF non valido.")
    if not p.exists():
        raise ErrorePdf(f"il PDF {doc['nome_file']} non è più nell'archivio.")
    return p


def immagine_pagina(archivio: Path, doc, numero: int, dpi: int = DPI_PAGINA) -> Path:
    """PNG della pagina (fatta una volta e tenuta in archivio)."""
    if not 1 <= numero <= doc["pagine"]:
        raise ErrorePdf("pagina inesistente.")
    dpi = max(20, min(int(dpi), 200))
    dest = archivio / CARTELLA / str(doc["catalogo_id"]) / f"pagine_{doc['id']}" / f"{numero}_{dpi}.png"
    if not dest.exists():
        pdf = _apri(_file_pdf(archivio, doc))
        try:
            p = pdf[numero - 1]
            img = p.render(scale=dpi / 72).to_pil()
            p.close()
        finally:
            pdf.close()
        dest.parent.mkdir(parents=True, exist_ok=True)
        img.save(dest, "PNG")
    return dest


def collega(conn, archivio: Path, documento_id: int, numero: int, *, riquadro: tuple | None = None,
            serie_id: int | None = None, schema_id: int | None = None, articolo_id: int | None = None,
            kit_id: int | None = None, descrizione: str | None = None) -> int:
    """Collega la pagina (o un suo riquadro, in frazioni 0-1: x0, y0, x1, y1) a serie, tipologia, articolo o kit."""
    doc = documento(conn, documento_id)
    if doc is None:
        raise ErrorePdf("documento non trovato.")
    if not (serie_id or schema_id or articolo_id or kit_id):
        raise ErrorePdf("scegli a cosa collegare l'immagine.")
    if not 1 <= numero <= doc["pagine"]:
        raise ErrorePdf("pagina inesistente.")
    box = None
    if riquadro:
        x0, y0, x1, y1 = (max(0.0, min(1.0, float(v))) for v in riquadro)
        x0, x1, y0, y1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1)
        if x1 - x0 < 0.02 or y1 - y0 < 0.02:
            raise ErrorePdf("il riquadro è troppo piccolo.")
        box = (x0, y0, x1, y1)
    with conn:
        iid = conn.execute("INSERT INTO immagini_catalogo (documento_id, pagina, x0, y0, x1, y1, descrizione, serie_id, "
                           "schema_id, articolo_id, kit_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (documento_id, numero, *(box or (None,) * 4), (descrizione or "").strip() or None,
                            serie_id, schema_id, articolo_id, kit_id)).lastrowid
        if box:
            img = _ritaglio(archivio, doc, numero, box)
            dest = archivio / CARTELLA / str(doc["catalogo_id"]) / "ritagli" / f"{iid}.png"
            dest.parent.mkdir(parents=True, exist_ok=True)
            img.save(dest, "PNG")
            conn.execute("UPDATE immagini_catalogo SET file = ? WHERE id = ?",
                         (dest.relative_to(archivio).as_posix(), iid))
    return iid


def _ritaglio(archivio: Path, doc, numero: int, box: tuple):
    """Il riquadro della pagina come immagine PIL."""
    from PIL import Image
    pagina_png = immagine_pagina(archivio, doc, numero, DPI_RITAGLIO)
    with Image.open(pagina_png) as im:
        w, h = im.size
        return im.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h))).copy()


def scollega(conn, archivio: Path, immagine_id: int) -> None:
    r = conn.execute("SELECT file FROM immagini_catalogo WHERE id = ?", (immagine_id,)).fetchone()
    if r is None:
        return
    with conn:
        conn.execute("DELETE FROM immagini_catalogo WHERE id = ?", (immagine_id,))
    if r["file"]:
        (archivio / r["file"]).unlink(missing_ok=True)


def immagini(conn, *, documento_id: int | None = None, pagina_n: int | None = None, serie_id: int | None = None,
             schema_id: int | None = None, articolo_id: int | None = None, kit_id: int | None = None,
             catalogo_id: int | None = None) -> list[dict]:
    sql = ("SELECT i.*, d.catalogo_id, d.nome_file, sc.nome AS tipologia, se.nome AS serie, a.codice AS articolo, "
           "k.nome AS kit FROM immagini_catalogo i JOIN documenti_catalogo d ON d.id = i.documento_id "
           "LEFT JOIN schemi sc ON sc.id = i.schema_id LEFT JOIN serie se ON se.id = i.serie_id "
           "LEFT JOIN articoli a ON a.id = i.articolo_id LEFT JOIN kit k ON k.id = i.kit_id WHERE 1=1 ")
    par: list = []
    for col, v in (("i.documento_id", documento_id), ("i.pagina", pagina_n), ("i.serie_id", serie_id),
                   ("i.schema_id", schema_id), ("i.articolo_id", articolo_id), ("i.kit_id", kit_id),
                   ("d.catalogo_id", catalogo_id)):
        if v is not None:
            sql += f"AND {col} = ? "
            par.append(v)
    return [dict(r) for r in conn.execute(sql + "ORDER BY i.id", par)]


def elimina_documento(conn, archivio: Path, documento_id: int) -> None:
    """Toglie il PDF dal catalogo, con le sue pagine e le immagini collegate."""
    doc = documento(conn, documento_id)
    if doc is None:
        return
    with conn:
        conn.execute("DELETE FROM documenti_catalogo WHERE id = ?", (documento_id,))
    import shutil
    try:
        _file_pdf(archivio, doc).unlink(missing_ok=True)
    except ErrorePdf:
        pass
    shutil.rmtree(archivio / CARTELLA / str(doc["catalogo_id"]) / f"pagine_{documento_id}", ignore_errors=True)
