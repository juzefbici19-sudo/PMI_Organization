"""Interfaccia grafica del gestionale: si apre nel browser, gira solo sul PC.

Avvio:  python -m gestionale.web     (oppure doppio clic su AVVIA_GESTIONALE.bat)
"""
from __future__ import annotations

import io
import threading
import webbrowser
from datetime import date, datetime, timedelta
from pathlib import Path

from flask import (Flask, flash, g, redirect, render_template, request, send_file, session,
                   url_for)

from . import archivio_db as adb
from . import rete
from . import fatture as fa
from . import gestione as ge
from . import materiali as m
from . import avvisi as av
from . import servizi as s
from glob import escape as glob_escape

from . import VERSIONE
from .db import DB_PREDEFINITO, connetti

MESI = ["", "Gennaio", "Febbraio", "Marzo", "Aprile", "Maggio", "Giugno", "Luglio", "Agosto",
        "Settembre", "Ottobre", "Novembre", "Dicembre"]
FAMIGLIE = m.FAMIGLIE
UM = ["pz", "m", "m2", "kg", "barre"]


def _chiave_sessioni(percorso_db: str) -> str:
    """Chiave segreta dei cookie, diversa per ogni installazione (serve con l'accesso dalla rete)."""
    import secrets
    if percorso_db == ":memory:":
        return secrets.token_hex(32)
    f = Path(percorso_db).resolve().parent / ".chiave_sessioni"
    try:
        if f.exists() and len(f.read_text().strip()) >= 32:
            return f.read_text().strip()
        f.parent.mkdir(parents=True, exist_ok=True)
        chiave = secrets.token_hex(32)
        f.write_text(chiave)
        return chiave
    except OSError:
        return secrets.token_hex(32)


# menu delle Impostazioni, nell'ordine: (chiave, gruppo, titolo)
SEZIONI_IMPOSTAZIONI = {
    "ditta": ("Azienda", "Dati dell'azienda"),
    "iva": ("Contabilità", "Aliquote IVA"),
    "categorie": ("Contabilità", "Categorie di spesa e ricavo"),
    "gruppi": ("Contabilità", "Gruppi di lavoro"),
    "file": ("Dati", "Importa file"),
    "backup": ("Dati", "Copie di sicurezza e condivisione"),
    "storico": ("Dati", "Storico delle modifiche"),
    "rete": ("Sistema", "Accesso da telefono e altri PC"),
    "sistema": ("Sistema", "Cartelle e assistenza"),
}


def _cat_filtro(v):
    """Filtro categoria: un id, oppure 'g:<voce>' per tutta una macro-voce (es. g:Servizi)."""
    v = (v or "").strip()
    if v.startswith("g:"):
        return v
    return int(v) if v.isdigit() and int(v) else None


def crea_app(percorso_db: str | Path | None = None) -> Flask:
    app = Flask(__name__)
    app.config["DB"] = str(percorso_db or DB_PREDEFINITO)
    app.secret_key = _chiave_sessioni(app.config["DB"])
    app.permanent_session_lifetime = timedelta(days=30)
    # I percorsi dei file si salvano relativi alla cartella del programma (quella che contiene dati\),
    # cosi' restano validi se la cartella si sposta, su un altro PC o in un eseguibile.
    archivio = Path(app.config["DB"]).resolve().parent / "archivio_file" if app.config["DB"] != ":memory:" \
        else None
    base = archivio.parent.parent if archivio is not None else None
    condivisa = {}

    def db():
        if "db" not in g:
            if app.config["DB"] == ":memory:":     # per i test: una sola connessione
                if "c" not in condivisa:
                    condivisa["c"] = connetti(":memory:")
                    condivisa["c"].execute("PRAGMA foreign_keys = ON")
                g.db = condivisa["c"]
            else:
                g.db = connetti(app.config["DB"])
        return g.db

    @app.teardown_appcontext
    def chiudi(_exc):
        c = g.pop("db", None)
        if c is not None and app.config["DB"] != ":memory:":
            c.close()

    @app.template_test("match_pdf")
    def t_pdf(nome):
        return str(nome).lower().endswith(".pdf")

    @app.template_filter("num")
    def f_num(v, dec=2):
        if v is None:
            return "–"
        testo = f"{v:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
        if dec and "," in testo:
            testo = testo.rstrip("0").rstrip(",")
        return testo

    @app.template_filter("euro")
    def f_euro(v):
        if v is None:
            return "–"
        return "€ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

    @app.template_filter("todate")
    def f_todate(v):
        return date.fromisoformat(str(v)[:10])

    @app.template_filter("combine_args")
    def f_combine_args(base, **nuovi):
        d = dict(base or {})
        for k, v in nuovi.items():
            if v in (None, "", 0):
                d.pop(k, None)
            else:
                d[k] = v
        return d

    @app.template_filter("data")
    def f_data(v):
        if not v:
            return ""
        try:
            return datetime.fromisoformat(str(v)[:10]).strftime("%d/%m/%Y")
        except ValueError:
            return v

    @app.context_processor
    def globali():
        a = date.today().year
        return {"oggi": date.today().isoformat(), "FAMIGLIE": FAMIGLIE, "UM": UM,
                "ANNI": list(range(a - 5, a + 6)), "GRUPPI_LAVORO": ge.gruppi(db()), "NATURE": ge.NATURE,
                "SCADUTI": ge.scaduti(db()), "VERSIONE": VERSIONE,
                "ASSISTENZA": {"email": fa.impostazione(db(), "assistenza_email"),
                               "telefono": fa.impostazione(db(), "assistenza_telefono")},
                "magazzini": db().execute("SELECT * FROM magazzini ORDER BY codice").fetchall(),
                "AVVISI": lambda: av.avvisi(db()),
                # i dati di esempio si propongono solo finche' la tabella e' vuota (azienda appena iniziata)
                "VUOTA": lambda t: t in ("articoli", "movimenti_bilancio", "dipendenti") and
                not db().execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone(),
                "MARCHIO": {"logo": bool(_logo_file() and _logo_file().exists()),
                            "nome": fa.impostazione(db(), "ditta_nome_breve")}}

    def salva_upload(f) -> Path:
        nome = Path(f.filename or "file").name
        if archivio is None:
            import tempfile
            dest = Path(tempfile.mkdtemp()) / nome
        else:
            cartella = archivio / datetime.now().strftime("%Y-%m-%d_%H%M%S")
            cartella.mkdir(parents=True, exist_ok=True)
            dest = cartella / nome
        f.save(dest)
        return _gia_archiviato(dest) or dest

    def _gia_archiviato(nuovo: Path) -> Path | None:
        """Se lo stesso file (stesso nome e contenuto) e' gia' nell'archivio, tiene quello e toglie la copia."""
        if archivio is None:
            return None
        import hashlib
        dati = nuovo.read_bytes()
        impronta = hashlib.sha256(dati).digest()
        for vecchio in sorted(archivio.glob(f"*/{glob_escape(nuovo.name)}")):
            if vecchio == nuovo or vecchio.stat().st_size != len(dati):
                continue
            if hashlib.sha256(vecchio.read_bytes()).digest() == impronta:
                nuovo.unlink()
                try:
                    nuovo.parent.rmdir()          # solo se vuota
                except OSError:
                    pass
                return vecchio
        return None

    def _relativo(p: Path) -> str:
        """Percorso da salvare nel database: relativo alla cartella del programma, con le /."""
        p = Path(p).resolve()
        if base is not None:
            try:
                return p.relative_to(base).as_posix()
            except ValueError:
                pass
        return p.as_posix()

    def _manutenzione_avvio() -> None:
        """All'avvio: una copia di sicurezza automatica al giorno (tiene le ultime 14)
        e pulizia delle anteprime di fatture mai confermate (piu' vecchie di 7 giorni)."""
        import time
        cartella = archivio.parent / "copie_sicurezza"
        oggi = cartella / f"automatica_{date.today().isoformat()}.db"
        if Path(app.config["DB"]).exists() and not oggi.exists():
            adb.copia(db(), oggi)
            quante = max(1, int(fa.impostazione(db(), "copie_automatiche", "14") or 14))
            for vecchia in sorted(cartella.glob("automatica_*.db"))[:-quante]:
                vecchia.unlink(missing_ok=True)
        attesa = archivio / "fatture_in_attesa"
        if attesa.exists():
            limite = time.time() - 7 * 86400
            for f in attesa.glob("*.json"):
                if f.stat().st_mtime < limite:
                    f.unlink(missing_ok=True)

    def normalizza_percorsi() -> int:
        """Porta i percorsi gia' salvati (assoluti, con le \\ o di un altro PC) alla forma relativa
        dati/archivio_file/...: il file resta lo stesso, cambia solo come e' scritto."""
        if archivio is None:
            return 0
        radice = _relativo(archivio)
        c = db()
        n = 0
        for r in c.execute("SELECT id, file_percorso FROM fatture WHERE file_percorso IS NOT NULL").fetchall():
            parti = r["file_percorso"].replace("\\", "/").split("/")
            if "archivio_file" not in parti:
                continue
            nuovo = "/".join([radice] + parti[parti.index("archivio_file") + 1:])
            if nuovo != r["file_percorso"]:
                c.execute("UPDATE fatture SET file_percorso = ? WHERE id = ?", (nuovo, r["id"]))
                n += 1
        c.commit()
        return n

    def _preset_periodi(c):
        """Pulsanti rapidi del periodo (Riepilogo e Bilancio): (nome, dal, al)."""
        import calendar as _cal
        a = date.today().year
        oggi_d = date.today()
        trim = (oggi_d.month - 1) // 3 * 3 + 1
        fine_trim = date(oggi_d.year + (trim + 3 > 12), (trim + 2) % 12 + 1, 1) - timedelta(days=1)
        primo, ultimo = c.execute("SELECT MIN(data), MAX(data) FROM movimenti_bilancio").fetchone()
        return [
            ("Questo mese", oggi_d.replace(day=1).isoformat(),
             oggi_d.replace(day=_cal.monthrange(oggi_d.year, oggi_d.month)[1]).isoformat()),
            ("Trimestre", date(oggi_d.year, trim, 1).isoformat(), fine_trim.isoformat()),
            (f"Anno precedente ({a - 1})", f"{a - 1}-01-01", f"{a - 1}-12-31"),
            (f"Anno corrente ({a})", f"{a}-01-01", f"{a}-12-31"),
            (f"Anno successivo ({a + 1})", f"{a + 1}-01-01", f"{a + 1}-12-31"),
            ("Tutto", min(primo or f"{a}-01-01", f"{a}-01-01"), max(ultimo or f"{a}-12-31", f"{a}-12-31")),
        ]

    def _ditta(c):
        return {k: fa.impostazione(c, k) for k, _ in fa.CAMPI_DITTA}

    def _scarica(dati: bytes, nome: str):
        return send_file(io.BytesIO(dati), as_attachment=True, download_name=nome,
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    # --------------------------------------------------------------- importa
    @app.route("/importa", methods=["GET", "POST"])
    def importa():
        c = db()
        if request.method == "POST":
            tipo = request.form.get("tipo")
            files = [f for f in request.files.getlist("file") if f and f.filename]
            if not files:
                flash("Scegli almeno un file.", "errore")
                return redirect(url_for("importa"))
            for f in files:
                percorso = salva_upload(f)
                try:
                    if tipo == "inventario":
                        r = m.importa_inventario(c, percorso, request.form["data"],
                                                 request.form.get("magazzino") or "SEDE")
                        flash(f"{f.filename}: {r['righe']} articoli contati in {', '.join(r['magazzini'])}, "
                              f"{r['rettifiche']} giacenze corrette, {r['creati']} articoli nuovi creati.",
                              "ok")
                    elif tipo == "distinta":
                        did = s.importa_distinta(
                            c, percorso, commessa=request.form.get("commessa") or None,
                            scarica_da=request.form.get("scarica_da") or None)
                        n = len(s.righe_distinta(c, did))
                        flash(f"{f.filename}: distinta importata, {n} righe.", "ok")
                    else:
                        n = s.importa_listino(c, percorso, request.form["valido_dal"],
                                              fornitore=request.form.get("fornitore") or None)
                        flash(f"{f.filename}: {n} prezzi importati.", "ok")
                except s.FileGiaImportato as e:
                    flash(str(e), "avviso")
                except Exception as e:  # mostra l'errore all'utente invece di bloccarsi
                    c.rollback()
                    flash(f"{f.filename}: errore: {e}", "errore")
            return redirect(url_for("importa"))
        return render_template("importa.html")

    def _impagina(righe: list, per: int = 100, chiave=None) -> tuple[list, dict]:
        """Una pagina dell'elenco (con migliaia di righe la pagina resta veloce). chiave: le righe con la
        stessa chiave (es. un articolo con piu' fornitori) restano sulla stessa pagina."""
        gruppi: list[list] = []
        for r in righe:
            if chiave and gruppi and chiave(gruppi[-1][0]) == chiave(r):
                gruppi[-1].append(r)
            else:
                gruppi.append([r])
        n = len(gruppi)
        pagine = max(1, -(-n // per))
        try:
            p = min(max(1, int(request.args.get("pagina") or 1)), pagine)
        except ValueError:
            p = 1
        scelti = gruppi[(p - 1) * per:p * per]
        return [r for g in scelti for r in g], {"pagina": p, "pagine": pagine, "totale": n,
                                                 "da": (p - 1) * per + 1 if n else 0, "a": min(p * per, n)}

    # ------------------------------------------------------------ preventivi
    def _num(v, predefinito=None):
        v = (v or "").strip() if isinstance(v, str) else v
        if v in (None, ""):
            return predefinito
        return _float(v)

    def _float(v):
        return float(str(v).replace("€", "").replace(".", "").replace(",", ".")) if "," in str(v) \
            else float(str(v).replace("€", ""))

    # --------------------------------------------------------------- fatture
    in_attesa_dir = (archivio / "fatture_in_attesa") if archivio else None

    def _attesa_dir() -> Path:
        nonlocal in_attesa_dir
        if in_attesa_dir is None:
            import tempfile
            in_attesa_dir = Path(tempfile.mkdtemp())
        in_attesa_dir.mkdir(parents=True, exist_ok=True)
        return in_attesa_dir

    def _attesa_leggi(token: str) -> dict | None:
        import json
        import re as _re
        if not _re.fullmatch(r"[0-9a-f]{16}", token or ""):
            return None
        p = _attesa_dir() / f"{token}.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def _attesa_scrivi(token: str, dati: dict) -> None:
        import json
        (_attesa_dir() / f"{token}.json").write_text(json.dumps(dati, ensure_ascii=False), encoding="utf-8")

    def _nuovo_token() -> str:
        import secrets
        return secrets.token_hex(8)

    def _logo_file() -> Path | None:
        return (archivio.parent / "logo.png") if archivio is not None else None

    def _stessa_ditta(c, tabella, sog):
        """La stessa ditta nell'altra anagrafica (fornitore che e' anche cliente), riconosciuta dalla P.IVA o dal C.F."""
        return fa.trova_soggetto(c, tabella, {"piva": sog["piva"], "cf": sog["cf"], "nome": None}) \
            if (sog["piva"] or sog["cf"]) else None

    # ------------------------------------------------- strumenti: database
    def _info_rete(c):
        acceso = fa.impostazione(c, "accesso_rete") == "1"
        url = rete.link()
        return {"acceso": acceso, "in_ascolto": rete.attivo() or not app.config.get("AVVIA_RETE"),
                "link": url, "pin": fa.impostazione(c, "rete_pin"),
                "senza_pin": fa.impostazione(c, "rete_senza_pin") == "1",
                "qr": rete.qr_svg(url) if acceso and url else None}

    def _pin_versione(c) -> str:
        import hashlib
        return hashlib.sha256((app.secret_key + fa.impostazione(c, "rete_pin")).encode()).hexdigest()[:16]

    @app.before_request
    def _stessa_origine():
        """Protezione da richieste di altri siti (CSRF): una pagina web aperta nel browser non puo'
        mandare moduli al gestionale. Il browser dichiara sempre da dove arriva un POST (Origin o Referer)."""
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return None
        from urllib.parse import urlsplit
        origine = request.headers.get("Origin") or request.headers.get("Referer")
        if origine is None:                  # programmi locali e test: nessun browser coinvolto
            return None
        if origine == "null" or urlsplit(origine).netloc != request.host:
            return render_template("errore.html", titolo="Richiesta bloccata",
                                   testo="Questa richiesta arriva da un'altra pagina web e non dal gestionale: "
                                             "per sicurezza non è stata eseguita."), 403
        return None

    @app.before_request
    def _chi_modifica():
        """Per lo storico: nome di questo PC, oppure IP e tipo di dispositivo per chi arriva dalla rete."""
        from .db import imposta_chi, nome_pc
        if not rete.da_fuori(request.remote_addr):
            imposta_chi(None, nome_pc())
            return None
        ua = request.headers.get("User-Agent", "")
        tipo = next((n for k, n in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                    ("Windows", "PC Windows"), ("Macintosh", "Mac"), ("Linux", "PC Linux"))
                     if k in ua), "dispositivo")
        imposta_chi(None, f"{tipo} {request.remote_addr}")
        return None

    @app.before_request
    def _controllo_rete():
        if not rete.da_fuori(request.remote_addr):
            return None
        if request.endpoint == "static":
            return None
        c = db()
        if fa.impostazione(c, "accesso_rete") != "1":
            return render_template("accesso.html", spento=True), 403
        if fa.impostazione(c, "rete_senza_pin") == "1":      # modalita' sviluppo
            return None
        if session.get("rete") == _pin_versione(c) or request.endpoint == "accesso":
            return None
        return redirect(url_for("accesso", dopo=request.full_path.rstrip("?") if request.method == "GET" else "/"))

    def _excel(righe, nome, titolo):
        import tempfile
        tmp = Path(tempfile.mkdtemp()) / nome
        s.esporta_excel(righe, tmp, titolo)
        return send_file(io.BytesIO(tmp.read_bytes()), as_attachment=True, download_name=nome)

    @app.errorhandler(404)
    def non_trovata(_e):
        return render_template("errore.html", titolo="Pagina non trovata",
                               testo="La pagina o il documento cercato non esiste (forse è stato eliminato)."), 404

    @app.errorhandler(Exception)
    def errore(e):
        from werkzeug.exceptions import HTTPException
        if isinstance(e, HTTPException):
            return e
        import traceback
        dettaglio = traceback.format_exc()
        registro = None
        if archivio is not None:
            registro = archivio.parent / "errori.log"
            with open(registro, "a", encoding="utf-8") as fh:
                fh.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} {request.method} {request.full_path}\n{dettaglio}")
        app.logger.error(dettaglio)
        try:
            g.pop("db", None)        # connessione nuova: annulla quel che l'operazione non ha confermato
            return render_template("errore.html", titolo="Qualcosa è andato storto",
                                   testo="L'operazione si è interrotta: controlla se il dato risulta salvato "
                                         "prima di riprovare.",
                                   errore=f"{type(e).__name__}: {e}", registro=registro), 500
        except Exception:
            return (f"<h1>Errore</h1><p>{type(e).__name__}: {e}</p><p>Registro: {registro}</p>", 500)

    from types import SimpleNamespace
    from . import rotte
    rotte.registra_tutte(app, SimpleNamespace(**locals()))

    if archivio is not None:
        with app.app_context():
            normalizza_percorsi()
            _manutenzione_avvio()
    return app


def main():
    import socket
    url = f"http://127.0.0.1:{rete.PORTA_LOCALE}"
    with socket.socket() as prova:
        occupata = prova.connect_ex(("127.0.0.1", rete.PORTA_LOCALE)) == 0
    if occupata:       # gia' aperto (per esempio doppio clic due volte): apre solo il browser
        print(f"Il gestionale e' gia' aperto: {url}\nSe hai appena aggiornato, chiudi l'altra finestra nera e riaprilo.")
        webbrowser.open(url)
        import time
        time.sleep(4)
        return
    app = crea_app()
    app.config["AVVIA_RETE"] = True
    c = connetti(app.config["DB"])
    try:
        if fa.impostazione(c, "accesso_rete") == "1" and rete.avvia(app):
            print(f"Accesso dalla rete acceso: dal telefono apri {rete.link()} (PIN in Impostazioni)")
    finally:
        c.close()
    threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    from . import server
    srv = server.crea(app, "127.0.0.1", rete.PORTA_LOCALE)
    print(f"Gestionale avviato: {url}  (server {server.nome()})\nPer chiudere, chiudi questa finestra.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
