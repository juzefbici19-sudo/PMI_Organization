"""Esporta e importa l'intero database del gestionale (Altro -> Area file -> Database).

- Esporta: copia coerente del database (anche con il gestionale aperto), da sola (.db)
  o insieme ai file archiviati (fatture, distinte...) in uno .zip.
- Importa: controlla che il file sia un database del gestionale, mostra il confronto con
  quello attuale e, solo dopo la conferma, fa una copia di sicurezza e lo sostituisce.
"""
from __future__ import annotations

import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

# (tabella, etichetta) mostrate nel confronto prima di importare
CONTEGGI = [
    ("articoli", "Articoli"), ("fornitori", "Fornitori"), ("clienti", "Clienti"),
    ("prezzi", "Prezzi"), ("movimenti", "Movimenti di magazzino"), ("commesse", "Commesse"),
    ("fatture", "Fatture"), ("movimenti_bilancio", "Voci del Bilancio"),
    ("dipendenti", "Dipendenti"), ("buste_paga", "Buste paga"),
]
NOME_DB = "gestionale.db"


def copia(conn: sqlite3.Connection, destinazione: Path) -> Path:
    """Copia coerente del database aperto (API di backup di SQLite)."""
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    if destinazione.exists():
        destinazione.unlink()
    dest = sqlite3.connect(str(destinazione))
    with dest:
        conn.backup(dest)
    dest.close()
    return destinazione


def _da_saltare(parti: tuple) -> bool:
    """File che non vanno nel file da condividere: in attesa di conferma, o immagini delle pagine dei
    cataloghi PDF (si rifanno da sole dal PDF quando servono)."""
    return ("fatture_in_attesa" in parti or "_in_arrivo" in parti
            or (parti[:1] == ("cataloghi",) and any(p.startswith("pagine_") for p in parti)))


def esporta(conn, cartella: Path, *, con_file: Path | None = None) -> Path:
    """Crea il file da condividere: .db, oppure .zip con il database e i file archiviati."""
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    db = copia(conn, cartella / f"gestionale_{stamp}.db")
    if con_file is None:
        return db
    zip_path = cartella / f"gestionale_{stamp}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(db, NOME_DB)
        if con_file.exists():
            for f in con_file.rglob("*"):
                if f.is_file() and not _da_saltare(f.relative_to(con_file).parts):
                    z.write(f, Path("archivio_file") / f.relative_to(con_file))
    db.unlink()
    return zip_path


def riepilogo(conn) -> dict:
    tabelle = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    conteggi = [{"tabella": t, "etichetta": e,
                 "n": conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if t in tabelle else 0}
                for t, e in CONTEGGI]
    ultimo = None
    for t, col in (("caricamenti", "caricato_il"), ("movimenti_bilancio", "inserito_il"),
                   ("fatture", "inserito_il"), ("prezzi", "inserito_il")):
        if t in tabelle:
            v = conn.execute(f"SELECT MAX({col}) FROM {t}").fetchone()[0]
            if v and (ultimo is None or v > ultimo):
                ultimo = v
    return {"conteggi": conteggi, "ultimo": ultimo}


def prepara_import(nome: str, dati: bytes, cartella: Path) -> tuple[Path, Path | None]:
    """Salva il file ricevuto e restituisce (database, cartella dei file archiviati o None).
    Solleva ValueError se non e' un database del gestionale."""
    cartella.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=cartella))
    file_archivio = None
    if nome.lower().endswith(".zip") or dati[:2] == b"PK":
        with zipfile.ZipFile(__import__("io").BytesIO(dati)) as z:
            nomi_db = [n for n in z.namelist() if n.lower().endswith((".db", ".sqlite"))]
            if not nomi_db:
                raise ValueError("Nello ZIP non c'è un database del gestionale.")
            for info in z.infolist():
                dest = (tmp / info.filename).resolve()
                if not str(dest).startswith(str(tmp.resolve())):   # percorsi pericolosi
                    continue
                if info.is_dir():
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(z.read(info))
            db = tmp / nomi_db[0]
            if (tmp / "archivio_file").exists():
                file_archivio = tmp / "archivio_file"
    else:
        db = tmp / NOME_DB
        db.write_bytes(dati)
    if not db.read_bytes()[:16].startswith(b"SQLite format 3"):
        raise ValueError("Il file non è un database del gestionale.")
    c = sqlite3.connect(str(db))
    try:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Il database è danneggiato.")
        tabelle = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if not {"articoli", "magazzini", "caricamenti"} <= tabelle:
            raise ValueError("Il file è un database, ma non del gestionale.")
    finally:
        c.close()
    return db, file_archivio


def ripristina(conn, sorgente: Path, cartella_backup: Path, *,
               file_archivio: Path | None = None, archivio: Path | None = None) -> Path:
    """Copia di sicurezza del database attuale, poi lo sostituisce con 'sorgente'."""
    backup = copia(conn, cartella_backup / f"prima_di_import_{datetime.now():%Y-%m-%d_%H%M%S}.db")
    src = sqlite3.connect(str(sorgente))
    try:
        conn.commit()
        src.backup(conn)       # sostituisce il contenuto, anche con il gestionale aperto
    finally:
        src.close()
    if file_archivio and archivio:
        for f in file_archivio.rglob("*"):
            if f.is_file():
                dest = archivio / f.relative_to(file_archivio)
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(f.read_bytes())
    return backup


def copie_sicurezza(cartella: Path) -> list[dict]:
    if not cartella.exists():
        return []
    return [{"nome": f.name, "dimensione": f.stat().st_size,
             "data": datetime.fromtimestamp(f.stat().st_mtime)}
            for f in sorted(cartella.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)]
