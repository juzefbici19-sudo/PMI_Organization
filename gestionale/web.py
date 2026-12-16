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

from . import bilancio as b
from . import dipendenti as dp
from . import archivio_db as adb
from . import delta
from . import rete
from . import preventivi_import as pimp
from . import commesse as cm
from . import preventivi as pv
from . import fatture as fa
from . import gestione as ge
from . import materiali as m
from . import magazzino as mg
from . import storico as st
from . import ricerca as rc
from . import panoramica as pn
from . import report as rp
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

    # ------------------------------------------------------------- riepilogo
    VOCI_RIEPILOGO = {
        "ricavi": ("Ricavi", {"tipo": "entrata"}),
        "costi": ("Costi", {"natura": "costo"}),
        "diretti": ("Costi diretti", {"natura": "diretto"}),
        "indiretti": ("Costi indiretti", {"natura": "indiretto"}),
        "margine": ("Ricavi e costi del margine", {"natura": "economico"}),
        "crediti": ("Crediti verso clienti (da incassare)", {"tipo": "entrata", "stato": "aperto"}),
        "debiti": ("Debiti verso fornitori e altri (da pagare)", {"tipo": "uscita", "stato": "aperto"}),
        "tutte": ("Tutte le voci", {}),
    }

    def _filtri_globali():
        """Periodo e filtri comuni a Riepilogo e dettaglio (dalla barra dei filtri)."""
        a = request.args
        anno = date.today().year
        dal = a.get("dal") or f"{anno}-01-01"
        al = a.get("al") or f"{anno}-12-31"
        if al < dal:
            dal, al = al, dal
        filtri = {
            "tipo": a.get("tipo") or None,
            "categoria_id": _cat_filtro(a.get("categoria")),
            "gruppo_id": int(a.get("gruppo") or 0) or None,
            "controparte": a.get("controparte", "").strip() or None,
            "commessa_id": int(a.get("commessa") or 0) or None,
            "stato": a.get("stato") or None,
            "articolo": a.get("articolo", "").strip() or None,
        }
        return dal, al, filtri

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

    def _contesto_filtri(c, dal, al, filtri):
        preset = _preset_periodi(c)
        soggetti = [r[0] for r in c.execute(
            "SELECT nome FROM fornitori UNION SELECT nome FROM clienti UNION "
            "SELECT DISTINCT controparte FROM movimenti_bilancio WHERE controparte IS NOT NULL ORDER BY 1")]
        attivi = sum(1 for v in filtri.values() if v)
        return {"dal": dal, "al": al, "flt": filtri, "preset": preset, "soggetti": soggetti,
                "n_filtri": attivi, "categorie": b.categorie(c),
                "commesse": c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall(),
                "args_filtri": {k: v for k, v in request.args.items() if k != "voce" and v}}

    @app.route("/")
    def riepilogo():
        c = db()
        dal, al, filtri = _filtri_globali()
        rie = ge.riepilogo(c, dal, al, **filtri)
        inv = s.inventario_valorizzato(c, min(al, date.today().isoformat()))
        margini = ge.margini_per_gruppo(c, dal, al, **filtri)
        oggi_s = date.today().isoformat()
        scadenze = b.scadenze(c, (date.today() + timedelta(days=30)).isoformat())
        conteggi = {
            "articoli": c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0],
            "commesse": c.execute("SELECT COUNT(*) FROM commesse").fetchone()[0],
            "commesse_periodo": c.execute(
                "SELECT COUNT(DISTINCT commessa_id) FROM movimenti_bilancio WHERE commessa_id IS NOT NULL "
                "AND data BETWEEN ? AND ?", (dal, al)).fetchone()[0],
            "senza_prezzo": c.execute(
                "SELECT COUNT(*) FROM articoli a WHERE NOT EXISTS "
                "(SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id)").fetchone()[0],
            "fatture_da_registrare": 0,
        }
        caricamenti = c.execute("SELECT * FROM caricamenti ORDER BY id DESC LIMIT 8").fetchall()
        mx = max([max(m["ricavi"], m["costi"]) for m in rie["mesi"]] + [1])
        return render_template("riepilogo.html", conteggi=conteggi, caricamenti=caricamenti, rie=rie, k=rie["kpi"],
                               valore=sum(r["valore"] or 0 for r in inv), margini=margini, max_mese=mx,
                               scadenze=scadenze, oggi_s=oggi_s, MESI=MESI, **_contesto_filtri(c, dal, al, filtri))

    def _ditta(c):
        return {k: fa.impostazione(c, k) for k, _ in fa.CAMPI_DITTA}

    def _scarica(dati: bytes, nome: str):
        return send_file(io.BytesIO(dati), as_attachment=True, download_name=nome,
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.route("/riepilogo/report")
    def riepilogo_report():
        c = db()
        dal, al, filtri = _filtri_globali()
        dati = rp.periodo(c, dal, al, **filtri)
        if request.args.get("excel"):
            return _scarica(rp.periodo_excel(dati), f"report_{dal}_{al}.xlsx")
        ctx = _contesto_filtri(c, dal, al, filtri)
        descr = []
        if filtri["gruppo_id"]:
            descr.append("gruppo " + next((g["nome"] for g in ge.gruppi(c, solo_attivi=False) if g["id"] == filtri["gruppo_id"]), ""))
        if filtri["commessa_id"]:
            descr.append("commessa " + next((x["numero"] for x in ctx["commesse"] if x["id"] == filtri["commessa_id"]), ""))
        if filtri["controparte"]:
            descr.append(filtri["controparte"])
        if filtri["tipo"]:
            descr.append("solo entrate" if filtri["tipo"] == "entrata" else "solo uscite")
        return render_template("report_periodo.html", d=dati, k=dati["kpi"], DITTA=_ditta(c),
                               filtri_testo=", ".join(x for x in descr if x), MESI=MESI, NOMI_STATI=cm.NOMI_STATI,
                               args=ctx["args_filtri"], generato=datetime.now())

    @app.route("/riepilogo/voci")
    def riepilogo_voci():
        c = db()
        dal, al, filtri = _filtri_globali()
        voce = request.args.get("voce", "tutte")
        titolo, extra = VOCI_RIEPILOGO.get(voce, VOCI_RIEPILOGO["tutte"])
        f2 = dict(filtri)
        for k, v in extra.items():
            f2[k] = v if not f2.get(k) or k == "natura" else f2[k]
        righe = ge.movimenti(c, dal, al, **f2)
        if request.args.get("excel"):
            return _excel(b.righe_excel(righe), f"voci_{voce}_{dal}_{al}.xlsx", titolo)
        tot = {"imponibile": sum((r["imponibile"] or 0) * (1 if r["tipo"] == "entrata" else -1) for r in righe),
               "iva": sum((r["iva"] or 0) * (1 if r["tipo"] == "entrata" else -1) for r in righe),
               "totale": sum(r["importo"] * (1 if r["tipo"] == "entrata" else -1) for r in righe)}
        return render_template("riepilogo_voci.html", righe=righe, titolo=titolo, voce=voce, tot=tot,
                               VOCI=VOCI_RIEPILOGO, **_contesto_filtri(c, dal, al, filtri))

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

    # -------------------------------------------------------------- articoli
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

    @app.route("/articoli")
    def articoli():
        c = db()
        f = request.args
        forn = int(f.get("fornitore") or 0) or None
        righe = m.elenco(c, q=f.get("q", "").strip(), famiglia=f.get("famiglia", ""),
                         gruppo=f.get("gruppo", ""), fornitore_id=forn, disattivati=bool(f.get("disattivati")),
                         senza_prezzo=f.get("prezzo") == "manca", prezzo_vecchio=f.get("prezzo") == "vecchio",
                         senza_ricarico=f.get("ricarico") == "manca")
        righe, pag = _impagina(righe, 100, chiave=lambda r: r["a"]["id"])
        n_esempi = c.execute("SELECT COUNT(*) FROM articoli WHERE descrizione LIKE ?",
                             (m.ESEMPIO + "%",)).fetchone()[0]
        return render_template("articoli.html", righe=righe, q=f.get("q", ""), famiglia=f.get("famiglia", ""),
                               gruppo=f.get("gruppo", ""), fornitore=forn or 0, gruppi=m.gruppi(c),
                               fornitori=m.fornitori(c), TIPI=m.TIPI_RICARICO, n_esempi=n_esempi,
                               disattivati=bool(f.get("disattivati")), solo_senza_prezzo=f.get("prezzo") == "manca",
                               f_prezzo=f.get("prezzo", ""), f_ricarico=f.get("ricarico", ""),
                               pan=pn.articoli(c), pag=pag,
                               n_senza_prezzo=c.execute(
                                   "SELECT COUNT(*) FROM articoli a WHERE a.attivo = 1 AND NOT EXISTS "
                                   "(SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id)").fetchone()[0],
                               n_disattivati=c.execute("SELECT COUNT(*) FROM articoli WHERE attivo = 0").fetchone()[0],
                               filtri=request.query_string.decode())

    @app.route("/articoli/<int:aid>/scorta", methods=["POST"])
    def articolo_scorta(aid):
        c = db()
        v = request.form.get("scorta_minima", "").strip()
        try:
            q = _float(v) if v else None
            if q is not None and q < 0:
                raise ValueError
        except ValueError:
            return {"ok": False, "errore": "Scrivi un numero, per esempio 10 o 2,5."}
        c.execute("UPDATE articoli SET scorta_minima = ? WHERE id = ?", (q or None, aid))
        c.commit()
        return {"ok": True, "valore": (f"{q:g}".replace(".", ",") if q else "")}

    @app.route("/articoli/nuovo", methods=["POST"])
    def articolo_nuovo():
        c = db()
        f = request.form
        try:
            aid = m.nuovo_articolo(
                c, codice=f["codice"], descrizione=f.get("descrizione", "").strip(),
                famiglia=f["famiglia"], um=f["um"], gruppo=f.get("gruppo", "").strip() or None,
                fornitore=f.get("fornitore", "").strip() or None,
                prezzo=_float(f["prezzo"]) if f.get("prezzo") else None, valido_dal=f.get("valido_dal"),
                ricarico_tipo=f.get("ricarico_tipo") or None,
                ricarico_valore=_float(f["ricarico_valore"]) if f.get("ricarico_valore") else None,
                iva_pct=_float(f["iva_pct"]) if f.get("iva_pct") else None)
            flash("Articolo creato.", "ok")
            return redirect(url_for("articolo", aid=aid))
        except Exception as e:
            flash(f"Errore: {e}", "errore")
            return redirect(url_for("articoli"))

    @app.route("/articoli/massa", methods=["POST"])
    def articoli_massa():
        c = db()
        f = request.form
        ids = [int(x) for x in f.getlist("ids")]
        torna = url_for("articoli") + ("?" + f["filtri"] if f.get("filtri") else "")
        if not ids:
            flash("Seleziona almeno un articolo.", "errore")
            return redirect(torna)
        try:
            if f["azione"] == "ricarico":
                tipo = f.get("ricarico_tipo") or None
                n = m.imposta_ricarico(c, ids, tipo, _float(f["valore"]) if f.get("valore") else None,
                                       _float(f["iva_pct"]) if f.get("iva_pct") else None)
                flash(f"Ricarico applicato a {n} articoli.", "ok")
            else:
                if not f.get("valore_aumento"):
                    raise ValueError("Indica di quanto aumentare il prezzo.")
                val = _float(f["valore_aumento"])
                forn = int(f.get("fornitore_id") or 0) or None
                kw = {"pct": val if f["azione"] == "aumento_pct" else None,
                      "euro": val if f["azione"] == "aumento_euro" else None,
                      "valido_dal": f.get("valido_dal") or date.today().isoformat(), "fornitore_id": forn}
                if not f.get("conferma"):
                    return render_template("aumento_anteprima.html", righe=m.anteprima_aumento(c, ids, **kw),
                                           ids=ids, f=f, kw=kw, torna=torna)
                n = m.aumenta_listino(c, ids, **kw)
                flash(f"Creati {n} nuovi prezzi d'acquisto validi dal {kw['valido_dal']}. "
                      "I prezzi precedenti restano nello storico.", "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return redirect(torna)

    @app.route("/articoli/esempi", methods=["POST"])
    def articoli_esempi():
        c = db()
        if request.form.get("azione") == "elimina":
            m.elimina_esempi(c)
            flash("Articoli e fornitori di esempio eliminati.", "ok")
        else:
            n = m.carica_esempi(c)
            flash(f"Caricati {n} articoli di esempio con 2 fornitori, ricarichi e giacenze in SEDE.", "ok")
        return redirect(url_for("articoli"))

    # -------------------------------------------------------------- fornitori
    def _form_fornitore(f):
        return {k: f.get(k, "").strip() for k in
                ("nome", "piva", "referente", "telefono", "email", "indirizzo", "note")}

    @app.route("/fornitori", methods=["GET", "POST"])
    def fornitori():
        c = db()
        if request.method == "POST":
            try:
                dati = _form_fornitore(request.form)
                gia = m.fornitore_con_piva(c, dati.get("piva"))
                if gia is not None:
                    flash(f"Con questa partita IVA c'è già {gia['nome']}: ti porto alla sua scheda.", "avviso")
                    return redirect(url_for("fornitore", fid=gia["id"]))
                omonimo = m.fornitori_omonimi(c, dati.get("nome"))
                fid = m.salva_fornitore(c, dati)
                flash("Fornitore aggiunto.", "ok")
                if omonimo:
                    flash(f"Esiste già un fornitore che si chiama {dati.get('nome')}: controlla che non sia lo stesso.", "avviso")
                return redirect(url_for("fornitore", fid=fid))
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("fornitori"))
        return render_template("fornitori.html", righe=m.riepilogo_fornitori(c))

    @app.route("/fornitori/<int:fid>", methods=["GET", "POST"])
    def fornitore(fid):
        c = db()
        fo = c.execute("SELECT * FROM fornitori WHERE id = ?", (fid,)).fetchone()
        if fo is None:
            return redirect(url_for("fornitori"))
        f = request.values
        gruppo = f.get("gruppo") or ""
        prodotti = m.articoli_fornitore(c, fid, gruppo or None)
        anteprima = None
        if request.method == "POST":
            azione = f.get("azione")
            try:
                if azione == "elimina":
                    an = m.elimina_fornitore(c, fid)
                    parti = [f"Fornitore {fo['nome']} eliminato"]
                    if an["n_prezzi"]:
                        parti.append(f"{an['n_prezzi']} " + ("prezzo tolto" if an["n_prezzi"] == 1 else "prezzi tolti"))
                    if an["eliminati"]:
                        parti.append(f"{len(an['eliminati'])} " + ("articolo eliminato" if len(an["eliminati"]) == 1 else "articoli eliminati"))
                    if an["disattivati"]:
                        parti.append(f"{len(an['disattivati'])} " + ("articolo disattivato" if len(an["disattivati"]) == 1 else "articoli disattivati"))
                    flash(", ".join(parti) + ".", "ok")
                    return redirect(url_for("fornitori"))
                if azione in ("disattiva", "riattiva"):
                    m.imposta_fornitore_attivo(c, fid, azione == "riattiva")
                    flash("Fornitore riattivato." if azione == "riattiva" else
                          "Fornitore disattivato: non compare piu' nelle scelte, prezzi e storico restano.",
                          "ok")
                    return redirect(url_for("fornitore", fid=fid))
                if azione == "anagrafica":
                    m.salva_fornitore(c, _form_fornitore(f), fid)
                    flash("Dati del fornitore salvati.", "ok")
                    if m.fornitori_omonimi(c, f.get("nome"), fid):
                        flash(f"Esiste già un altro fornitore che si chiama {f.get('nome')}: controlla che non sia lo stesso.", "avviso")
                    return redirect(url_for("fornitore", fid=fid))
                tipo, val, dal = f["tipo"], _float(f["valore"]), f["valido_dal"]
                ids = [p["a"]["id"] for p in prodotti]
                kw = {"pct": val if tipo == "pct" else None, "euro": val if tipo == "euro" else None,
                      "valido_dal": dal, "fornitore_id": fid}
                if azione == "conferma":
                    n = m.aumenta_listino(c, ids, **kw)
                    flash(f"Listino aggiornato: {n} prodotti con il nuovo prezzo dal {dal}. "
                          "I prezzi precedenti restano nello storico.", "ok")
                    return redirect(url_for("fornitore", fid=fid, gruppo=gruppo))
                anteprima = {"righe": m.anteprima_aumento(c, ids, **kw), "tipo": tipo, "valore": val,
                             "dal": dal}
            except Exception as e:
                flash(f"Errore: {e}", "errore")
        aumenti = c.execute("SELECT * FROM caricamenti WHERE tipo = 'listino' AND note LIKE ? "
                            "ORDER BY id DESC LIMIT 20", (f"%listino {fo['nome']}",)).fetchall()
        gruppi_f = sorted({p["a"]["gruppo"] for p in m.articoli_fornitore(c, fid) if p["a"]["gruppo"]})
        return render_template("fornitore.html", fo=fo, prodotti=prodotti, gruppo=gruppo, gruppi=gruppi_f,
                               anche=_stessa_ditta(c, "clienti", fo), omonimi=m.fornitori_omonimi(c, fo["nome"], fid),
                               anteprima=anteprima, aumenti=aumenti,
                               da_eliminare=m.anteprima_elimina_fornitore(c, fid))

    @app.route("/articoli/<int:aid>", methods=["GET", "POST"])
    def articolo(aid):
        c = db()
        a = c.execute("SELECT a.*, f.nome AS fornitore_pref FROM articoli a "
                      "LEFT JOIN fornitori f ON f.id = a.fornitore_id WHERE a.id = ?", (aid,)).fetchone()
        if a is None:
            return redirect(url_for("articoli"))
        if request.method == "POST":
            f = request.form
            try:
                azione = f.get("azione")
                if azione == "anagrafica":
                    m.salva_articolo(c, aid, descrizione=f.get("descrizione", "").strip(),
                                     famiglia=f["famiglia"], gruppo=f.get("gruppo", "").strip(),
                                     um=f["um"], fornitore=f.get("fornitore", "").strip() or None)
                    if "scorta_minima" in f:          # il pannello laterale salva anche la scorta
                        v = f.get("scorta_minima", "").strip()
                        q = _float(v) if v else None
                        if q is not None and q < 0:
                            raise ValueError("La scorta minima non può essere negativa.")
                        c.execute("UPDATE articoli SET scorta_minima = ? WHERE id = ?", (q or None, aid))
                        c.commit()
                    flash(f"Articolo {a['codice']} salvato.", "ok")
                elif azione == "elimina":
                    m.elimina_articolo(c, aid)
                    flash(f"Articolo {a['codice']} eliminato.", "ok")
                    return redirect(url_for("articoli"))
                elif azione in ("disattiva", "riattiva"):
                    m.imposta_articolo_attivo(c, aid, azione == "riattiva")
                    flash(f"Articolo {a['codice']} " + ("riattivato: si può di nuovo usare nei preventivi." if azione == "riattiva"
                          else "disattivato: resta nello storico ma non si usa più nei nuovi preventivi."), "ok")
                elif azione == "scorta":
                    v = f.get("scorta_minima", "").strip()
                    q = _float(v) if v else None
                    if q is not None and q < 0:
                        raise ValueError("La scorta minima non può essere negativa.")
                    c.execute("UPDATE articoli SET scorta_minima = ? WHERE id = ?", (q or None, aid))
                    c.commit()
                    flash("Scorta minima salvata." if q else "Scorta minima tolta.", "ok")
                elif azione == "ricarico":
                    m.imposta_ricarico(c, [aid], f.get("ricarico_tipo") or None,
                                       _float(f["valore"]) if f.get("valore") else None,
                                       _float(f["iva_pct"]) if f.get("iva_pct") else None)
                    flash("Ricarico salvato.", "ok")
                elif azione == "storico_prezzi":
                    if f.get("elimina_prezzo"):
                        fid = m.elimina_prezzo(c, int(f["elimina_prezzo"]))
                        flash("Prezzo tolto dallo storico.", "ok")
                        if fid and not m.dipendenze_fornitore(c, fid):
                            return redirect(url_for("articolo", aid=aid, fornitore_libero=fid) + "#storico")
                        return redirect(url_for("articolo", aid=aid, modifica=1) + "#storico")
                    cambiati = 0
                    for pid in f.getlist("pid"):
                        cambiati += m.modifica_prezzo(c, int(pid), _float(f.get(f"prezzo_{pid}")), f.get(f"um_{pid}"),
                                                      f.get(f"dal_{pid}"), f.get(f"forn_{pid}"))
                    c.commit()
                    flash(f"{cambiati} {'prezzo corretto' if cambiati == 1 else 'prezzi corretti'}." if cambiati
                          else "Nessuna modifica.", "ok")
                    return redirect(url_for("articolo", aid=aid) + "#storico")
                elif azione == "elimina_fornitore":
                    fo = c.execute("SELECT nome FROM fornitori WHERE id = ?", (int(f["fornitore_id"]),)).fetchone()
                    m.elimina_fornitore(c, int(f["fornitore_id"]))
                    flash(f"Fornitore {fo['nome'] if fo else ''} eliminato.", "ok")
                elif azione == "preferito":
                    c.execute("UPDATE articoli SET fornitore_id = ? WHERE id = ?",
                              (int(f["fornitore_id"]) or None, aid))
                    c.commit()
                    flash("Fornitore preferito aggiornato.", "ok")
                else:
                    s.aggiungi_prezzo(c, a["codice"], _float(f["prezzo"]), f["um_prezzo"], f["valido_dal"],
                                      fornitore=f.get("fornitore") or None,
                                      finitura=f.get("finitura") or None)
                    c.commit()
                    flash("Prezzo aggiunto. Il prezzo precedente resta nello storico.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            torna = f.get("torna", "")
            if torna.startswith("/") and not torna.startswith("//"):     # dal pannello laterale di Articoli
                return redirect(torna)
            return redirect(url_for("articolo", aid=aid))
        storico = s.storico_prezzi(c, a["codice"])
        giac = c.execute(
            "SELECT m.codice AS magazzino, SUM(mv.quantita) AS q FROM movimenti mv "
            "JOIN magazzini m ON m.id = mv.magazzino_id WHERE mv.articolo_id = ? "
            "GROUP BY m.id ORDER BY m.codice", (aid,)).fetchall()
        movimenti = c.execute(
            "SELECT mv.*, m.codice AS magazzino, co.numero AS commessa FROM movimenti mv "
            "JOIN magazzini m ON m.id = mv.magazzino_id LEFT JOIN commesse co ON co.id = mv.commessa_id "
            "WHERE mv.articolo_id = ? ORDER BY mv.data DESC, mv.id DESC LIMIT 100", (aid,)).fetchall()
        prezzo = s.prezzo_valido(c, aid)
        netto, lordo = m.prezzo_vendita(a, prezzo["prezzo"] if prezzo else None)
        disp = next((r for r in mg.disponibilita(c) if r["articolo_id"] == aid), None)
        dipendenze = m.dipendenze_articolo(c, aid)
        return render_template("articolo.html", a=a, storico=storico, giac=giac, movimenti=movimenti, disp=disp, dipendenze=dipendenze,
                               n_prezzi=len(storico),
                               prezzo=prezzo, confronto=m.prezzi_per_fornitore(c, aid),
                               vendita_netto=netto, vendita_lordo=lordo, TIPI=m.TIPI_RICARICO,
                               gruppi=m.gruppi(c), fornitori=m.fornitori(c),
                               modifica=bool(request.args.get("modifica")),
                               fornitore_libero=_fornitore_libero(c, request.args.get("fornitore_libero")))

    @app.route("/articoli/gruppo", methods=["GET", "POST"])
    def articoli_gruppo():
        """Modifica di gruppo: il pannello (GET) e il salvataggio dei soli campi toccati (POST)."""
        c = db()
        if request.method == "GET":
            ids = [int(x) for x in request.args.getlist("ids") if x.isdigit()]
            arts = c.execute(f"SELECT id, codice, descrizione FROM articoli WHERE id IN ({','.join('?' * len(ids))}) "
                             "ORDER BY codice", ids).fetchall() if ids else []
            if len(arts) < 2:
                return "Seleziona almeno due articoli.", 400
            return render_template("_articoli_gruppo.html", arts=arts, v=m.valori_comuni(c, ids), DIVERSI=m.DIVERSI,
                                   CAMPI=m.CAMPI_GRUPPO, TIPI=m.TIPI_RICARICO, gruppi=m.gruppi(c),
                                   fornitori=m.fornitori(c), torna=request.args.get("torna") or url_for("articoli"))
        f = request.form
        ids = [int(x) for x in f.getlist("ids") if x.isdigit()]
        torna = f.get("torna", "")
        if not (torna.startswith("/") and not torna.startswith("//")):
            torna = url_for("articoli")
        valori = {}
        try:
            for k in dict.fromkeys(f.getlist("campi")):
                if k not in m.CAMPI_GRUPPO:
                    continue
                x = f.get(k, "").strip()
                if k in ("scorta_minima", "ricarico_valore", "iva_pct"):
                    valori[k] = _float(x) if x else None
                elif k == "fornitore_id":
                    valori[k] = int(x) if x.isdigit() else None
                elif k == "attivo":
                    valori[k] = x == "1"
                else:
                    valori[k] = x
            n = m.modifica_gruppo(c, ids, valori)
            flash(f"Modificati {n} articoli: " + ", ".join(m.CAMPI_GRUPPO[k] for k in valori) +
                  ". Il resto è rimasto com'era.", "ok")
        except Exception as e:
            flash(f"Nessun articolo modificato: {e}", "errore")
        return redirect(torna)

    @app.route("/articoli/<int:aid>/pannello")
    def articolo_pannello(aid):
        """Dati principali dell'articolo da modificare nel pannello laterale dell'elenco."""
        c = db()
        a = c.execute("SELECT a.*, f.nome AS fornitore_pref FROM articoli a "
                      "LEFT JOIN fornitori f ON f.id = a.fornitore_id WHERE a.id = ?", (aid,)).fetchone()
        if a is None:
            return "Articolo non trovato.", 404
        prezzo = s.prezzo_valido(c, aid)
        netto, lordo = m.prezzo_vendita(a, prezzo["prezzo"] if prezzo else None)
        giacenza = c.execute("SELECT COALESCE(SUM(quantita), 0) FROM movimenti WHERE articolo_id = ?",
                             (aid,)).fetchone()[0]
        return render_template("_articolo_pannello.html", a=a, prezzo=prezzo, vendita_netto=netto,
                               vendita_lordo=lordo, giacenza=giacenza, TIPI=m.TIPI_RICARICO,
                               confronto=m.prezzi_per_fornitore(c, aid), gruppi=m.gruppi(c),
                               fornitori=m.fornitori(c), torna=request.args.get("torna") or url_for("articoli"))

    def _fornitore_libero(c, fid):
        """Fornitore rimasto senza prezzi, fatture e movimenti: si propone di eliminarlo."""
        if not (fid or "").isdigit():
            return None
        fo = c.execute("SELECT id, nome FROM fornitori WHERE id = ?", (int(fid),)).fetchone()
        return fo if fo and not m.dipendenze_fornitore(c, fo["id"]) else None   # anche senza prezzi

    # ------------------------------------------------------------- magazzino
    @app.route("/magazzino")
    def magazzino():
        c = db()
        a = request.args
        vista = a.get("vista") if a.get("vista") in ("disponibilita", "inventario", "movimenti") else "disponibilita"
        codici = c.execute("SELECT codice, descrizione FROM articoli ORDER BY codice").fetchall()
        ctx = {"vista": vista, "codici": codici, "fornitori": m.fornitori(c), "FAMIGLIE": FAMIGLIE,
               "commesse_aperte": c.execute(
                   "SELECT numero, cliente FROM commesse WHERE stato NOT IN ('chiusa','annullata') "
                   "ORDER BY numero DESC").fetchall()}
        if vista == "inventario":
            data = a.get("data") or date.today().isoformat()
            mag = a.get("magazzino") or None
            righe = s.inventario_valorizzato(c, data, mag)
            visibili, pag = _impagina(righe, 200)
            ctx.update(righe=visibili, pag=pag, data=data, mag=mag or "", totale=sum(r["valore"] or 0 for r in righe),
                       senza_prezzo=sum(1 for r in righe if r["valore"] is None))
        elif vista == "movimenti":
            filtri = {k: a.get(k, "") for k in ("tipo", "q", "magazzino", "dal", "al")}
            righe = mg.movimenti(c, **filtri)
            ctx.update(righe=righe, f=filtri, nome_movimento=mg.nome_movimento)
        else:
            q, fam, solo = a.get("q", ""), a.get("famiglia", ""), a.get("solo", "")
            righe = mg.disponibilita(c, q=q, famiglia=fam, solo=solo)
            tutte = mg.disponibilita(c) if (q or fam or solo) else righe
            visibili, pag = _impagina(righe, 100)
            ctx.update(righe=visibili, pag=pag, q=q, famiglia=fam, solo=solo,
                       n_sotto_scorta=sum(1 for r in tutte if r["sotto_scorta"]),
                       n_impegnati=sum(1 for r in tutte if r["impegnato"] > 1e-9),
                       n_da_ordinare=sum(1 for r in tutte if r["da_ordinare"] > 1e-9))
        ctx["pan"] = pn.magazzino(c)
        return render_template("magazzino.html", **ctx)

    @app.route("/magazzino/movimento", methods=["POST"])
    def movimento():
        c = db()
        f = request.form
        torna = f.get("torna") or url_for("magazzino")
        try:
            q = float(f["quantita"].replace(",", "."))
            if q <= 0:
                raise ValueError("La quantità deve essere maggiore di zero.")
            kw = {"data": f.get("data") or None, "commessa": f.get("commessa") or None,
                  "note": f.get("note") or None}
            tipo = f["tipo"]
            if tipo == "trasferimento":
                s.trasferisci(c, f["codice"], q, f["magazzino"], f["a_magazzino"], **kw)
            elif tipo == "carico":
                s.carico(c, f["codice"], q, f["magazzino"], **kw)
            elif tipo == "reso_fornitore":
                mg.reso_fornitore(c, f["codice"], q, f["magazzino"],
                                  int(f["fornitore_id"]) if f.get("fornitore_id") else None, **kw)
            elif tipo == "reso_cantiere":
                kw.pop("commessa")
                mg.reso_cantiere(c, f["codice"], q, f["magazzino"], f.get("commessa", "").strip(), **kw)
            else:
                s.scarico(c, f["codice"], q, f["magazzino"], **kw)
            flash(f"{mg.CAUSALI.get(tipo, 'Movimento')} registrato.", "ok")
        except KeyError:
            flash(f"Articolo non trovato: {f.get('codice')}. Crealo prima in Articoli.", "errore")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return redirect(torna)

    @app.route("/magazzino/tutto")
    def magazzino_tutto():
        return _scarica(rp.excel([("Magazzino", mg.esporta_tutto(db()))]), f"magazzino_completo_{date.today()}.xlsx")

    @app.route("/magazzino/da-ordinare")
    def magazzino_da_ordinare():
        return _excel(mg.da_ordinare_excel(db()), f"da_ordinare_{date.today()}.xlsx", "Da ordinare")

    @app.route("/commesse/<int:cid>/preleva", methods=["GET", "POST"])
    def commessa_preleva(cid):
        c = db()
        co = c.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
        if co is None:
            return redirect(url_for("commesse"))
        mags = [r["codice"] for r in c.execute("SELECT codice FROM magazzini ORDER BY codice")]
        mag = request.values.get("magazzino") or (mags[0] if mags else "")
        if request.method == "POST":
            if request.form.get("azione") != "conferma":
                flash("Prelievo annullato: il magazzino non è cambiato.", "ok")
                return redirect(url_for("commessa", cid=cid))
            quantita = {}
            for k, v in request.form.items():
                if k.startswith("q_") and v.strip():
                    quantita[int(k[2:])] = _float(v)
            n = mg.preleva(c, cid, mag, quantita, request.form.get("data") or None)
            flash(f"Prelevati {n} articoli da {mag} per la commessa {co['numero']}." if n
                  else "Nessuna quantità da prelevare.", "ok")
            return redirect(url_for("commessa", cid=cid))
        righe = mg.anteprima_prelievo(c, cid, mag) if mag else []
        return render_template("commessa_preleva.html", co=co, righe=righe, mag=mag, magazzini_codici=mags)

    @app.route("/magazzino/nuovo", methods=["POST"])
    def magazzino_nuovo():
        c = db()
        codice = request.form.get("codice", "").strip().upper()
        if codice:
            s.assicura_magazzino(c, codice, request.form.get("nome") or codice)
            c.commit()
            flash(f"Magazzino {codice} creato.", "ok")
        return redirect(url_for("magazzino"))

    @app.route("/magazzino/modello")
    def magazzino_modello():
        mag = request.args.get("magazzino") or None
        return _excel(m.modello_inventario(db(), mag), f"modello_inventario_{date.today()}.xlsx",
                      "Conteggio")

    @app.route("/magazzino/excel")
    def magazzino_excel():
        data = request.args.get("data") or date.today().isoformat()
        righe = s.inventario_valorizzato(db(), data, request.args.get("magazzino") or None)
        return _excel(righe, f"inventario_{data}.xlsx", "Inventario")


    # -------------------------------------------------------------- commesse
    @app.route("/commesse", methods=["GET", "POST"])
    def commesse():
        c = db()
        if request.method == "POST":
            f = request.form
            try:
                cid = cm.crea(c, f.get("numero", ""), cliente=f.get("cliente", "").strip() or None,
                              descrizione=f.get("descrizione", "").strip() or None,
                              gruppo_lavoro_id=int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None,
                              valore_previsto=_float(f["valore_previsto"]) if f.get("valore_previsto") else None,
                              stato=f.get("stato") or "richiesta", indirizzo=f.get("indirizzo", "").strip() or None)
            except ValueError as e:
                flash(str(e), "errore")
                return redirect(url_for("commesse"))
            flash("Commessa creata.", "ok")
            return redirect(url_for("commessa", cid=cid))
        stato = request.args.get("stato", "aperte")
        q = request.args.get("q", "").strip()
        return render_template("commesse.html", righe=cm.elenco(c, None if stato == "tutte" else stato, q),
                               stato=stato, q=q, STATI=cm.STATI, ANNULLATA=cm.ANNULLATA, NOMI_STATI=cm.NOMI_STATI,
                               conteggi=cm.conteggio_stati(c),
                               n_aperte=sum(n for k, n in cm.conteggio_stati(c).items() if k in cm.APERTI), prossimo=cm.prossimo_numero(c),
                               clienti=c.execute("SELECT nome FROM clienti ORDER BY nome").fetchall())

    @app.route("/commesse/report")
    def commesse_report():
        c = db()
        stato = request.args.get("stato", "aperte")
        q = request.args.get("q", "").strip()
        righe = rp.commesse(c, stato, q)
        if request.args.get("excel"):
            return _scarica(rp.commesse_excel(righe), f"commesse_{date.today()}.xlsx")
        tot = {k: sum((r[k] or 0) for r in righe) for k in ("valore_previsto", "costi_previsti", "margine_previsto",
                                                          "ricavi", "costi", "da_fatturare")}
        tot["margine"] = sum(r["margine"] for r in righe if r["margine"] is not None)
        return render_template("report_commesse.html", righe=righe, tot=tot, DITTA=_ditta(c), stato=stato, q=q,
                               NOMI_STATI=cm.NOMI_STATI, generato=datetime.now())

    @app.route("/commesse/<int:cid>", methods=["GET", "POST"])
    def commessa(cid):
        c = db()
        co = c.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
        if co is None:
            return redirect(url_for("commesse"))
        f = request.form
        if request.method == "POST" and f.get("azione") == "stato":
            try:
                cm.cambia_stato(c, cid, f.get("stato", ""), f.get("data") or None, f.get("nota", "").strip())
                flash(f"Stato: {cm.NOMI_STATI[f['stato']]}.", "ok")
            except (ValueError, KeyError) as e:
                flash(str(e), "errore")
            return redirect(url_for("commessa", cid=cid))
        if request.method == "POST":
            try:
                cm.aggiorna(c, cid, {
                    "cliente": f.get("cliente", "").strip() or None, "descrizione": f.get("descrizione", "").strip() or None,
                    "indirizzo": f.get("indirizzo", "").strip() or None, "note": f.get("note") or None,
                    "gruppo_lavoro_id": int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None,
                    "valore_previsto": _float(f["valore_previsto"]) if f.get("valore_previsto") else None,
                    "costo_previsto": _float(f["costo_previsto"]) if f.get("costo_previsto") else None,
                    "consegna_prevista": f.get("consegna_prevista") or None})
                flash("Commessa aggiornata.", "ok")
            except ValueError:
                flash("Importo non valido.", "errore")
            return redirect(url_for("commessa", cid=cid))
        data = request.args.get("data") or date.today().isoformat()
        versioni = c.execute(
            "SELECT d.*, k.file_nome, k.caricato_il FROM distinte d "
            "JOIN caricamenti k ON k.id = d.caricamento_id WHERE d.commessa_id = ? "
            "ORDER BY d.data_documento DESC, d.id DESC", (cid,)).fetchall()
        ce = cm.conto_economico(c, cid, data)
        per_fam: dict[str, float] = {}
        for r in ce["distinta"]:
            per_fam[r["famiglia"]] = per_fam.get(r["famiglia"], 0) + (r["valore"] or 0)
        fabbisogno = mg.fabbisogno_commessa(c, cid)
        return render_template("commessa.html", co=co, ce=ce, righe=ce["distinta"], versioni=versioni,
                               fabbisogno=fabbisogno, impegna=co["stato"] in mg.STATI_IMPEGNO,
                               manodopera=ce["manodopera"],
                               totale_manodopera=ce["consuntivo"]["manodopera"],
                               data=data, per_fam=per_fam, totale=ce["costo_distinta"],
                               senza_prezzo=ce["senza_prezzo"], STATI=cm.STATI, ANNULLATA=cm.ANNULLATA,
                               NOMI_STATI=cm.NOMI_STATI, storico=cm.storico_stati(c, cid),
                               fatture_commessa=c.execute("SELECT id, tipo, numero, data, controparte, totale "
                                                          "FROM fatture WHERE commessa_id = ? ORDER BY data",
                                                          (cid,)).fetchall(),
                               clienti=c.execute("SELECT nome FROM clienti ORDER BY nome").fetchall(),
                               preventivi_commessa=[x for x in pv.elenco(c) if x["commessa_id"] == cid],
                               oggi=date.today().isoformat())

    # ------------------------------------------------------------ preventivi
    def _num(v, predefinito=None):
        v = (v or "").strip() if isinstance(v, str) else v
        if v in (None, ""):
            return predefinito
        return _float(v)

    @app.route("/preventivi", methods=["GET", "POST"])
    def preventivi():
        c = db()
        if request.method == "POST":
            f = request.form
            try:
                cid = int(f["commessa_id"]) if f.get("commessa_id") else None
                pid = pv.crea(c, numero=f.get("numero"), cliente=f.get("cliente", "").strip() or None,
                              oggetto=f.get("oggetto", "").strip() or None, commessa_id=cid,
                              aliquota_id=int(f["aliquota_id"]) if f.get("aliquota_id") else None,
                              condizioni=fa.impostazione(c, "condizioni_preventivo") or None)
                n = 0
                if cid and f.get("da_distinta") and c.execute("SELECT 1 FROM distinte WHERE commessa_id = ?",
                                                              (cid,)).fetchone():
                    n = pv.da_distinta(c, pid, cid, _num(f.get("ricarico"), 30))
            except ValueError as e:
                flash(str(e), "errore")
                return redirect(url_for("preventivi"))
            flash("Preventivo creato" + (f" con {n} materiali dalla distinta." if n else "."), "ok")
            return redirect(url_for("preventivo", pid=pid))
        stato = request.args.get("stato", "")
        q = request.args.get("q", "").strip()
        conteggi = {r[0]: r[1] for r in c.execute("SELECT stato, COUNT(*) FROM preventivi GROUP BY stato")}
        return render_template("preventivi.html", righe=pv.elenco(c, stato or None, q), stato=stato, q=q,
                               STATI=pv.STATI, NOMI_STATI=pv.NOMI_STATI, conteggi=conteggi,
                               prossimo=pv.prossimo_numero(c), ALIQUOTE_IVA=pv.aliquote(c),
                               commessa_sel=int(request.args.get("commessa") or 0),
                               commesse=c.execute("SELECT c.id, c.numero, c.cliente, EXISTS(SELECT 1 FROM distinte d "
                                                  "WHERE d.commessa_id = c.id) AS ha_distinta FROM commesse c "
                                                  "ORDER BY c.id DESC").fetchall(),
                               clienti=c.execute("SELECT nome FROM clienti ORDER BY nome").fetchall())

    @app.route("/preventivi/carica", methods=["POST"])
    def preventivi_carica():
        """Passo 1: legge i PDF e mostra l'anteprima modificabile. Passo 2 (salva): crea i preventivi."""
        c = db()
        f = request.form
        if f.get("azione") == "salva":
            creati, saltati = [], 0
            for i in range(int(f.get("n", 0))):
                k = f"p{i}_"
                if not f.get(k + "carica"):
                    saltati += 1
                    continue
                voci = []
                for j in range(int(f.get(k + "nv", 0))):
                    d = f.get(f"{k}v{j}_descr", "").strip()
                    if d and not f.get(f"{k}v{j}_togli"):
                        voci.append({"descrizione": d, "quantita": _num(f.get(f"{k}v{j}_q"), 1),
                                     "prezzo": _num(f.get(f"{k}v{j}_prezzo"))})
                letto = {"cliente": f.get(k + "cliente", "").strip(), "oggetto": f.get(k + "oggetto", "").strip(),
                         "data": f.get(k + "data"), "voci": voci, "file": f.get(k + "file"),
                         "condizioni": [x for x in f.get(k + "condizioni", "").splitlines() if x.strip()]}
                try:
                    pid = pimp.salva(c, letto, numero=f.get(k + "numero"), stato=f.get(k + "stato", "inviato"),
                                     aliquota_id=int(f[k + "aliquota_id"]) if f.get(k + "aliquota_id") else None)
                    creati.append(pid)
                except ValueError as e:
                    flash(f"{letto['file']}: {e}", "errore")
            if creati:
                flash(f"Caricati {len(creati)} preventivi." if len(creati) > 1 else "Preventivo caricato.", "ok")
            if len(creati) == 1:
                return redirect(url_for("preventivo", pid=creati[0]))
            return redirect(url_for("preventivi"))
        letti = []
        for file in request.files.getlist("file"):
            if not file or not file.filename:
                continue
            try:
                if not file.filename.lower().endswith(".pdf"):
                    raise ValueError("per ora leggo solo i PDF (dal Word: File › Salva come › PDF).")
                letti.append(pimp.leggi_pdf(file.filename, file.read()))
            except Exception as e:
                flash(f"{file.filename}: {e}", "errore")
        if not letti:
            if not request.files.getlist("file") or not any(x.filename for x in request.files.getlist("file")):
                flash("Scegli uno o più file.", "errore")
            return redirect(url_for("preventivi"))
        base = pv.prossimo_numero(c)
        pre, anno = base[1:].split("/")
        for i, x in enumerate(letti):
            x["numero"] = f"P{int(pre) + i}/{anno}"
            x["totale"] = round(sum(v["quantita"] * (v["prezzo"] or 0) for v in x["voci"]), 2)
            x["cliente_nuovo"] = not c.execute("SELECT 1 FROM clienti WHERE LOWER(TRIM(nome)) = LOWER(TRIM(?))",
                                               (x["cliente"],)).fetchone()
            x["doppio"] = c.execute("SELECT numero FROM preventivi WHERE LOWER(cliente) = LOWER(?) AND data = ?",
                                    (x["cliente"], x["data"])).fetchone()
        return render_template("preventivi_carica.html", letti=letti, STATI=pv.STATI, ALIQUOTE_IVA=pv.aliquote(c),
                               clienti=c.execute("SELECT nome FROM clienti ORDER BY nome").fetchall())

    @app.route("/preventivi/<int:pid>", methods=["GET", "POST"])
    def preventivo(pid):
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            flash("Preventivo non trovato.", "errore")
            return redirect(url_for("preventivi"))
        f = request.form
        if request.method == "POST":
            azione = f.get("azione", "salva")
            try:
                if azione in ("salva", "aggiungi", "ricarico", "distinta"):
                    pv.aggiorna_testata(c, pid, {
                        "cliente": f.get("cliente", "").strip() or None, "oggetto": f.get("oggetto", "").strip() or None,
                        "indirizzo": f.get("indirizzo", "").strip() or None, "data": f.get("data") or p["data"],
                        "validita_giorni": int(f.get("validita_giorni") or 30), "sconto_pct": _num(f.get("sconto_pct"), 0),
                        "iva_pct": p["iva_pct"], "condizioni": f.get("condizioni") or None,
                        "note": f.get("note") or None})
                    if f.get("aliquota_id"):
                        pv.imposta_aliquota(c, pid, int(f["aliquota_id"]))
                    if "impegna_presente" in f:
                        c.execute("UPDATE preventivi SET impegna_magazzino = ? WHERE id = ?",
                                  (1 if f.get("impegna_magazzino") else 0, pid))
                    ids = f.getlist("r_id")
                    pv.salva_righe(c, pid, [{
                        "id": int(rid), "ordine": i, "tipo": f.get(f"r_tipo_{rid}", "materiale"),
                        "descrizione": f.get(f"r_desc_{rid}", ""), "quantita": _num(f.get(f"r_q_{rid}"), 0),
                        "um": f.get(f"r_um_{rid}") or None, "costo": _num(f.get(f"r_costo_{rid}")),
                        "prezzo": _num(f.get(f"r_prezzo_{rid}")), "elimina": f.get(f"r_del_{rid}")}
                        for i, rid in enumerate(ids)])
                if azione == "aggiungi":
                    info = pv.costo_articolo(c, f["n_codice"]) if f.get("n_codice", "").strip() else None
                    if info and not info["attivo"]:
                        raise ValueError(f"l'articolo {info['codice']} è disattivato. Riattivalo dalla sua scheda "
                                         "per usarlo nei preventivi.")
                    pv.aggiungi_riga(
                        c, pid, tipo=f.get("n_tipo", "materiale"),
                        descrizione=f.get("n_desc", "").strip() or (info["descrizione"] if info else ""),
                        quantita=_num(f.get("n_q"), 1), um=f.get("n_um") or (info["um"] if info else None),
                        costo_unitario=_num(f.get("n_costo"), info["costo"] if info else None),
                        prezzo_unitario=_num(f.get("n_prezzo"), info["prezzo"] if info else None),
                        codice=info["codice"] if info else (f.get("n_codice") or None),
                        articolo_id=info["articolo_id"] if info else None)
                    flash("Riga aggiunta.", "ok")
                elif azione == "ricarico":
                    n = pv.applica_ricarico(c, pid, _num(f.get("ricarico_pct"), 0), f.get("ricarico_tipo") or None)
                    flash(f"Ricarico applicato a {n} righe.", "ok")
                elif azione == "distinta" and p["commessa_id"]:
                    n = pv.da_distinta(c, pid, p["commessa_id"], _num(f.get("ricarico_pct"), 30))
                    flash(f"Aggiunti {n} materiali dalla distinta.", "ok")
                elif azione == "salva":
                    flash("Preventivo salvato.", "ok")
                elif azione in ("inviato", "rifiutato", "scaduto", "bozza"):
                    pv.cambia_stato(c, pid, azione)
                    flash(f"Stato: {pv.NOMI_STATI[azione]}.", "ok")
                elif azione == "duplica":
                    nid = pv.duplica(c, pid)
                    flash("Creata una nuova revisione: il preventivo di prima resta com'era.", "ok")
                    return redirect(url_for("preventivo", pid=nid))
                elif azione == "elimina":
                    pv.elimina(c, pid)
                    flash(f"Preventivo {p['numero']} eliminato.", "ok")
                    return redirect(url_for("preventivi"))
            except (ValueError, KeyError) as e:
                flash(f"Non salvato: {e}", "errore")
            return redirect(url_for("preventivo", pid=pid) + ("#righe" if azione in ("aggiungi", "ricarico", "distinta") else ""))
        return render_template("preventivo.html", p=p, righe=pv.righe(c, pid), t=pv.totali(c, pid),
                               verifica=mg.verifica_preventivo(c, pid),
                               STATI=pv.STATI, NOMI_STATI=pv.NOMI_STATI, TIPI=pv.TIPI, NOMI_TIPI=pv.NOMI_TIPI,
                               ALIQUOTE_IVA=_aliquote_per(c, p),
                               ha_distinta=bool(p["commessa_id"] and c.execute(
                                   "SELECT 1 FROM distinte WHERE commessa_id = ?", (p["commessa_id"],)).fetchone()),
                               revisioni=c.execute("SELECT id, numero, stato FROM preventivi WHERE id != ? AND "
                                                   "(origine_id = ? OR id = ? OR (origine_id IS NOT NULL AND origine_id = ?))",
                                                   (pid, pid, p["origine_id"] or 0, p["origine_id"] or 0)).fetchall(),
                               articoli=c.execute("SELECT codice, descrizione FROM articoli WHERE attivo = 1 "
                                                  "ORDER BY codice").fetchall(),
                               clienti=c.execute("SELECT nome FROM clienti ORDER BY nome").fetchall())

    def _aliquote_per(c, p):
        """Aliquote valide alla data del preventivo, piu' quella gia' scelta anche se ora scaduta o disattivata."""
        elenco = list(pv.aliquote(c, p["data"]))
        if p["aliquota_id"] and all(a["id"] != p["aliquota_id"] for a in elenco):
            vecchia = c.execute("SELECT * FROM aliquote_iva WHERE id = ?", (p["aliquota_id"],)).fetchone()
            if vecchia:
                elenco.insert(0, vecchia)
        return elenco

    def _cartelle_sistema():
        if archivio is None:
            return []
        dati = archivio.parent
        return [("Cartella del programma", str(base), "dove si avvia il gestionale"),
                ("Database", str(Path(app.config["DB"]).resolve()), "tutti i dati"),
                ("File originali", str(archivio), "PDF e XML delle fatture caricate, distinte"),
                ("Copie di sicurezza", str(dati / "copie_sicurezza"), "automatiche e prima di ogni importazione"),
                ("Registro errori", str(dati / "errori.log"), "da mandarmi se qualcosa non va")]

    @app.route("/assistenza", methods=["POST"])
    def assistenza():
        """Segnalazione o richiesta: salvata in dati/segnalazioni e, se c'e' l'email dell'assistenza,
        pronta da inviare con il programma di posta."""
        f = request.form
        testo = f.get("messaggio", "").strip()
        if not testo:
            return {"ok": False, "errore": "Scrivi due righe su cosa ti serve."}, 400
        righe = [f"Tipo: {f.get('tipo', 'Domanda')}", f"Data: {datetime.now():%d/%m/%Y %H:%M}",
                 f"Versione: {VERSIONE}", f"Pagina: {f.get('pagina', '')}", "", testo]
        registro = (archivio.parent / "errori.log") if archivio is not None else None
        if f.get("con_registro") and registro and registro.exists():
            coda = registro.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
            righe += ["", "--- ultime righe del registro errori ---"] + coda
        contenuto = "\n".join(righe)
        nome = None
        if archivio is not None:
            cart = archivio.parent / "segnalazioni"
            cart.mkdir(parents=True, exist_ok=True)
            nome = cart / f"{datetime.now():%Y-%m-%d_%H%M%S}.txt"
            nome.write_text(contenuto, encoding="utf-8")
        email = fa.impostazione(db(), "assistenza_email")
        mailto = None
        if email:
            from urllib.parse import quote
            corpo = contenuto if len(contenuto) < 1800 else contenuto[:1800] + "\n[…] il resto è nel file salvato"
            mailto = f"mailto:{email}?subject={quote('BCI PMI - ' + f.get('tipo', 'Domanda'))}&body={quote(corpo)}"
        return {"ok": True, "file": str(nome) if nome else None, "mailto": mailto}

    @app.route("/impostazioni/sistema", methods=["POST"])
    def impostazioni_sistema():
        f = request.form
        if f.get("rete"):
            c = db()
            if f["rete"] == "accendi":
                if not fa.impostazione(c, "rete_pin"):
                    fa.imposta(c, "rete_pin", rete.nuovo_pin())
                fa.imposta(c, "accesso_rete", "1")
                if app.config.get("AVVIA_RETE") and not rete.avvia(app):
                    fa.imposta(c, "accesso_rete", "0")
                    flash(rete.errore(), "errore")
                else:
                    flash("Accesso dalla rete acceso.", "ok")
            elif f["rete"] == "spegni":
                fa.imposta(c, "accesso_rete", "0")
                rete.ferma()
                flash("Accesso dalla rete spento: il gestionale si apre solo da questo PC.", "ok")
            elif f["rete"] in ("senza_pin", "con_pin"):
                fa.imposta(c, "rete_senza_pin", "1" if f["rete"] == "senza_pin" else "0")
                flash("PIN tolto: chi è sulla stessa rete entra senza PIN (modalità sviluppo)." if f["rete"] == "senza_pin"
                      else "PIN di nuovo richiesto.", "ok")
            elif f["rete"] == "pin":
                fa.imposta(c, "rete_pin", rete.nuovo_pin())
                flash("Nuovo PIN: i telefoni e i PC già collegati dovranno inserirlo di nuovo.", "ok")
            c.commit()
            return redirect(url_for("strumenti", sezione="rete"))
        if "assistenza_email" in f:
            fa.imposta(db(), "assistenza_email", f.get("assistenza_email", "").strip())
            fa.imposta(db(), "assistenza_telefono", f.get("assistenza_telefono", "").strip())
            flash("Contatti dell'assistenza salvati.", "ok")
            return redirect(url_for("strumenti", sezione="sistema"))
        try:
            n = int(request.form.get("copie_automatiche", "14"))
            if not 1 <= n <= 365:
                raise ValueError
            fa.imposta(db(), "copie_automatiche", str(n))
            flash(f"Terrò le ultime {n} copie automatiche.", "ok")
        except ValueError:
            flash("Scrivi un numero da 1 a 365.", "errore")
        return redirect(url_for("strumenti", sezione="backup"))

    @app.route("/impostazioni/iva", methods=["POST"])
    def impostazioni_iva():
        f = request.form
        try:
            pv.salva_aliquota(db(), {"pct": _num(f.get("pct")), "descrizione": f.get("descrizione", ""),
                                     "condizione": f.get("condizione", "").strip(), "valida_dal": f.get("valida_dal"),
                                     "valida_al": f.get("valida_al"), "ordine": f.get("ordine") or 0,
                                     "attiva": f.get("attiva", "1") == "1"},
                              int(f["id"]) if f.get("id") else None)
            flash("Aliquota IVA salvata.", "ok")
        except ValueError as e:
            flash(str(e), "errore")
        return redirect(url_for("strumenti", sezione="iva"))

    @app.route("/preventivi/articolo")
    def preventivo_articolo():
        info = pv.costo_articolo(db(), request.args.get("codice", ""))
        return info or {}, 200 if info else 404

    @app.route("/preventivi/<int:pid>/accetta", methods=["GET", "POST"])
    def preventivo_accetta(pid):
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            return redirect(url_for("preventivi"))
        if request.method == "POST":
            if request.form.get("azione") != "conferma":
                flash("Nessuna modifica: il preventivo è com'era.", "ok")
                return redirect(url_for("preventivo", pid=pid))
            cid = pv.accetta(c, pid)
            flash("Preventivo accettato: valori previsti portati sulla commessa.", "ok")
            return redirect(url_for("commessa", cid=cid))
        return render_template("preventivo_accetta.html", p=p, a=pv.anteprima_accettazione(c, pid), t=pv.totali(c, pid))

    @app.route("/preventivi/<int:pid>/stampa")
    def preventivo_stampa(pid):
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            return redirect(url_for("preventivi"))
        ditta = {k: fa.impostazione(c, k) for k, _ in fa.CAMPI_DITTA}
        rr = pv.righe(c, pid)
        gruppi = [(k, [r for r in rr if r["tipo"] == k]) for k, _ in pv.TIPI]
        return render_template("preventivo_stampa.html", p=p, gruppi=[x for x in gruppi if x[1]], t=pv.totali(c, pid),
                               DITTA=ditta, NOMI_TIPI=pv.NOMI_TIPI, dettaglio=request.args.get("dettaglio", "1") == "1")

    @app.route("/commesse/<int:cid>/excel")
    def commessa_excel(cid):
        c = db()
        co = c.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
        data = request.args.get("data") or date.today().isoformat()
        righe = s.distinta_valorizzata(c, co["numero"], data)
        return _excel(righe, f"costo_commessa_{co['numero'].replace('/', '-')}.xlsx",
                      "Costo materiali")

    # -------------------------------------------------------------- bilancio
    def _periodo():
        """Periodo del Bilancio: mese/anno, oppure dal-al (trimestre, piu' anni... dai pulsanti rapidi);
        con dal-al il mese e' 0."""
        oggi = date.today()
        d1, d2 = request.values.get("dal") or "", request.values.get("al") or ""
        if len(d1) == 10 and len(d2) == 10:
            d1, d2 = min(d1, d2), max(d1, d2)
            return int(d1[:4]), 0, d1, d2
        anno = int(request.values.get("anno") or oggi.year)
        m = request.values.get("mese")
        mese = int(m) if m not in (None, "") else oggi.month
        if mese:
            import calendar
            dal = date(anno, mese, 1).isoformat()
            al = date(anno, mese, calendar.monthrange(anno, mese)[1]).isoformat()
        else:
            dal, al = f"{anno}-01-01", f"{anno}-12-31"
        return anno, mese, dal, al

    @app.route("/bilancio")
    def bilancio():
        c = db()
        anno, mese, dal, al = _periodo()
        tipo = request.args.get("tipo") or None
        cat = _cat_filtro(request.args.get("categoria"))
        da_pagare = bool(request.args.get("da_pagare"))
        gruppo = int(request.args.get("gruppo") or 0) or None
        natura = request.args.get("natura") or None
        origine = request.args.get("origine") or None
        tutte = b.movimenti(c, dal, al)
        righe = b.movimenti(c, dal, al, tipo=tipo, categoria_id=cat, solo_da_pagare=da_pagare,
                            gruppo_id=gruppo, natura=natura, origine=origine)
        scadute = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(importo),0) FROM movimenti_bilancio "
            "WHERE pagato = 0 AND tipo = 'uscita' AND data < ?", (date.today().isoformat(),)).fetchone()
        from datetime import timedelta
        prossime = b.scadenze(c, (date.today() + timedelta(days=30)).isoformat(),
                              dal=date.today().isoformat())
        su_misura = bool(request.args.get("dal") and request.args.get("al"))
        d1, d2 = date.fromisoformat(dal), date.fromisoformat(al)
        if not su_misura:
            periodo_txt = f"{MESI[mese]} {anno}" if mese else f"anno {anno}"
        elif (d1.month, d1.day, d2.month, d2.day) == (1, 1, 12, 31) and d1.year == d2.year:
            periodo_txt = f"anno {d1.year}"
        elif d1.day == 1 and d1.year == d2.year and (d2 + timedelta(days=1)).day == 1:
            periodo_txt = (MESI[d1.month] if d1.month == d2.month else f"{MESI[d1.month]} – {MESI[d2.month]}") + f" {d1.year}"
        else:
            periodo_txt = f"dal {d1:%d/%m/%Y} al {d2:%d/%m/%Y}"
        return render_template(
            "bilancio.html", prossime=prossime, anno=anno, mese=mese, MESI=MESI, righe=righe, tot=b.totali(tutte),
            preset=_preset_periodi(c), dal=dal, al=al, su_misura=su_misura, periodo_txt=periodo_txt,
            gruppi=b.per_gruppo(righe), filtrato=any([tipo, cat, da_pagare, gruppo, natura, origine]),
            andamento=b.andamento_annuale(c, anno),
            categorie=b.categorie(c), tipo=tipo or "", cat=cat or 0, da_pagare=da_pagare,
            gruppo=gruppo or 0, natura=natura or "", origine=origine or "",
            scadute=scadute,
            da_confermare=c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE da_confermare = 1 "
                                    "AND data <= ?", (date.today().isoformat(),)).fetchone()[0],
            n_esempi=c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE descrizione LIKE ?",
                               (b.ESEMPIO + "%",)).fetchone()[0],
            n_ricorrenti=len([r for r in b.ricorrenti(c) if r["attiva"]]),
            commesse=c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall())

    def _torna():
        return redirect(request.form.get("torna") or url_for("bilancio"))

    def _float(v):
        return float(str(v).replace("€", "").replace(".", "").replace(",", ".")) if "," in str(v) \
            else float(str(v).replace("€", ""))

    @app.route("/bilancio/movimento", methods=["POST"])
    def bilancio_movimento():
        c = db()
        f = request.form
        try:
            if not f.get("conferma_doppione"):
                cat = c.execute("SELECT tipo FROM categorie_bilancio WHERE id = ?", (int(f["categoria_id"]),)).fetchone()
                simili = ge.simili_manuale(c, cat["tipo"], _float(f["importo"]), f["data"], f.get("controparte"))
                if simili:
                    return render_template("bilancio_doppione.html", simili=simili, campi=f)
            b.registra(c, data=f["data"], categoria_id=int(f["categoria_id"]),
                       gruppo_lavoro_id=int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None,
                       importo=_float(f["importo"]), descrizione=f.get("descrizione", "").strip(),
                       controparte=f.get("controparte") or None, pagato=bool(f.get("pagato")),
                       iva_pct=_float(f["iva_pct"]) if f.get("iva_pct") else None,
                       metodo=f.get("metodo") or None,
                       commessa_id=int(f["commessa_id"]) if f.get("commessa_id") else None,
                       note=f.get("note") or None)
            msg = "Registrato."
            if f.get("mese") is not None:
                _, mese_v, dal, al = _periodo()
                if not dal <= f["data"] <= al:
                    d = date.fromisoformat(f["data"])
                    msg += (f" È del {d:%d/%m/%Y}, fuori dal periodo che stai guardando: "
                            f"lo vedi scegliendo {MESI[d.month]} {d.year}.")
            flash(msg, "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return _torna()

    @app.route("/bilancio/<int:mid>/pagato", methods=["POST"])
    def bilancio_pagato(mid):
        d = (request.form.get("data_pagamento") or "").strip()
        try:
            d = min(date.fromisoformat(d), date.today()).isoformat() if d else None   # niente date future
        except ValueError:
            d = None
        b.segna_pagato(db(), mid, request.form.get("valore") == "1", d)
        return _torna()

    @app.route("/bilancio/<int:mid>/gruppo", methods=["POST"])
    def bilancio_gruppo(mid):
        g_id = request.form.get("gruppo_lavoro_id")
        ge.assegna_gruppo(db(), mid, int(g_id) if g_id else None)
        return _torna()

    @app.route("/fatture/<int:fid>/gruppo", methods=["POST"])
    def fattura_gruppo(fid):
        c = db()
        g_id = request.form.get("gruppo_lavoro_id")
        c.execute("UPDATE fatture SET gruppo_lavoro_id = ? WHERE id = ?", (int(g_id) if g_id else None, fid))
        c.commit()
        flash("Gruppo di lavoro aggiornato.", "ok")
        return redirect(url_for("fattura", fid=fid))

    @app.route("/bilancio/<int:mid>/conferma", methods=["POST"])
    def bilancio_conferma(mid):
        try:
            b.conferma_importo(db(), mid, _float(request.form["importo"]))
            flash("Importo della bolletta confermato.", "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return _torna()

    @app.route("/bilancio/<int:mid>/elimina", methods=["POST"])
    def bilancio_elimina(mid):
        b.elimina(db(), mid)
        flash("Voce eliminata.", "ok")
        return _torna()

    @app.route("/bilancio/genera", methods=["POST"])
    def bilancio_genera():
        anno, mese, _, _ = _periodo()
        mesi = [mese] if mese else range(1, 13)
        n = sum(b.genera_ricorrenti(db(), anno, m) for m in mesi)
        flash(f"Spese fisse create: {n}." if n else "Le spese fisse di questo periodo ci sono gia'.",
              "ok")
        return _torna()

    @app.route("/bilancio/esempi", methods=["POST"])
    def bilancio_esempi():
        c = db()
        if request.form.get("azione") == "elimina":
            n = b.elimina_esempi(c)
            flash(f"Dati di esempio eliminati ({n} voci).", "ok")
        else:
            n = b.carica_esempi(c)
            flash(f"Caricate {n} voci di esempio (descrizione che inizia con [ESEMPIO]). "
                  "Si tolgono con il pulsante 'Elimina dati di esempio'.", "ok")
        return redirect(url_for("bilancio", anno=date.today().year, mese=0))

    @app.route("/bilancio/gruppi")
    def bilancio_gruppi():
        c = db()
        anno, mese, dal, al = _periodo()
        return render_template("bilancio_gruppi.html", anno=anno, mese=mese, MESI=MESI,
                               m=ge.margini_per_gruppo(c, dal, al))

    @app.route("/bilancio/da-assegnare", methods=["GET", "POST"])
    def bilancio_da_assegnare():
        c = db()
        anno, mese, dal, al = _periodo()
        tutto = bool(request.values.get("tutto"))
        if tutto:
            dal = al = None
        f = request.form
        torna = url_for("bilancio_da_assegnare", anno=anno, mese=mese, tutto=1 if tutto else None)
        if request.method == "POST":
            scelte = {k: int(f.get("g_" + k) or 0) for k in f.getlist("sel")}
            scelte = {k: v for k, v in scelte.items() if v and k[:1] in "fm" and k[1:].isdigit()}
            if not scelte:
                flash("Seleziona almeno una voce e scegli il gruppo.", "errore")
                return redirect(torna)
            if f.get("azione") == "conferma":
                n = ge.assegna_gruppo_multiplo(c, scelte)
                flash(f"Gruppo assegnato a {n} voci.", "ok")
                return redirect(torna)
            voci = {v["chiave"]: v for v in ge.da_assegnare(c)}
            nomi = {g["id"]: g["nome"] for g in ge.gruppi(c, solo_attivi=False)}
            modifiche = [dict(voci[k], gruppo=gid, gruppo_nome=nomi.get(gid, "?"))
                         for k, gid in scelte.items() if k in voci]
            return render_template("bilancio_da_assegnare_conferma.html", modifiche=modifiche, torna=torna,
                                   anno=anno, mese=mese, tutto=tutto)
        voci = ge.da_assegnare(c, dal, al)
        return render_template("bilancio_da_assegnare.html", voci=voci, anno=anno, mese=mese, MESI=MESI,
                               tutto=tutto, n_tutte=len(ge.da_assegnare(c)) if not tutto else len(voci))

    @app.route("/bilancio/excel-gruppi")
    def bilancio_gruppi_excel():
        anno, mese, dal, al = _periodo()
        m = ge.margini_per_gruppo(db(), dal, al)
        righe = [{"gruppo": g["nome"], "ricavi": g["ricavi"], "costi_diretti": g["diretti"],
                  "margine_contribuzione": g["margine"], "costi_indiretti": g["indiretti"],
                  "importo": g["margine"] - g["indiretti"]} for g in m["gruppi"]]
        return _excel(righe, f"margini_gruppi_{anno}{'-%02d' % mese if mese else ''}.xlsx", "Margini per gruppo")

    @app.route("/bilancio/scadenze")
    def bilancio_scadenze():
        c = db()
        oggi = date.today()
        mesi = int(request.args.get("mesi") or 12)
        a, m = oggi.year + (oggi.month - 1 + mesi) // 12, (oggi.month - 1 + mesi) % 12 + 1
        fino = date(a, m, 1).isoformat()
        righe = b.scadenze(c, fino)
        per_mese: dict[str, list] = {}
        for r in righe:
            chiave = "Scadute" if r["data"] < oggi.isoformat() else f"{MESI[int(r['data'][5:7])]} {r['data'][:4]}"
            per_mese.setdefault(chiave, []).append(r)
        gruppi = [{"titolo": k, "righe": v,
                   "uscite": sum(x["importo"] for x in v if x["tipo"] == "uscita"),
                   "entrate": sum(x["importo"] for x in v if x["tipo"] == "entrata")}
                  for k, v in per_mese.items()]
        return render_template("bilancio_scadenze.html", gruppi=gruppi, mesi=mesi,
                               categorie=b.categorie(c), n_ricorrenti=len([r for r in b.ricorrenti(c) if r["attiva"]]),
                               commesse=c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall(),
                               tot_uscite=sum(g["uscite"] for g in gruppi),
                               tot_entrate=sum(g["entrate"] for g in gruppi))

    @app.route("/bilancio/genera-prossimi", methods=["POST"])
    def bilancio_genera_prossimi():
        mesi = int(request.form.get("mesi") or 12)
        n = b.genera_prossimi_mesi(db(), mesi)
        flash(f"Create {n} spese fisse nei prossimi {mesi} mesi." if n else
              "Le spese fisse dei prossimi mesi ci sono gia'.", "ok")
        return _torna()

    @app.route("/bilancio/excel")
    def bilancio_excel():
        anno, mese, dal, al = _periodo()
        righe = b.righe_excel(b.movimenti(db(), dal, al))
        nome = (f"bilancio_{dal}_{al}" if request.args.get("dal") else
                f"bilancio_{anno}" + (f"-{mese:02d}" if mese else "")) + ".xlsx"
        return _excel(righe, nome, "Bilancio")

    @app.route("/bilancio/fisse", methods=["GET", "POST"])
    def bilancio_fisse():
        c = db()
        if request.method == "POST":
            f = request.form
            try:
                if f.get("azione") == "attiva":
                    b.imposta_ricorrente_attiva(c, int(f["id"]), f.get("valore") == "1")
                else:
                    b.aggiungi_ricorrente(
                        c, descrizione=f["descrizione"].strip(), categoria_id=int(f["categoria_id"]),
                        importo=_float(f["importo"]), frequenza=int(f["frequenza"]),
                        giorno=int(f.get("giorno") or 1), dal=f["dal"], al=f.get("al") or None,
                        controparte=f.get("controparte") or None,
                        variabile=f.get("variabile") == "1",
                        gruppo_lavoro_id=int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None)
                    flash("Spesa ricorrente aggiunta. Usa 'Crea spese fisse future' in Scadenze "
                          "per metterla nei prossimi mesi.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("bilancio_fisse"))
        voci = b.ricorrenti(c)
        mensile = sum(v["importo"] / v["frequenza"] * (1 if v["tipo"] == "uscita" else -1)
                      for v in voci if v["attiva"] and not v["variabile"])
        mensile_var = sum(v["importo"] / v["frequenza"] for v in voci
                          if v["attiva"] and v["variabile"] and v["tipo"] == "uscita")
        return render_template("bilancio_fisse.html", voci=voci, categorie=b.categorie(c),
                               FREQUENZE=b.FREQUENZE, mensile=mensile, mensile_var=mensile_var)

    @app.route("/bilancio/categorie", methods=["GET", "POST"])
    def bilancio_categorie():
        c = db()
        if request.method == "POST":
            f = request.form
            try:
                if f.get("id"):
                    b.modifica_categoria(c, int(f["id"]), f["nome"], f.get("gruppo", ""),
                                         bool(f.get("attiva")))
                    if f.get("natura") in ge.NATURE:
                        c.execute("UPDATE categorie_bilancio SET natura = ? WHERE id = ?", (f["natura"], int(f["id"])))
                        c.commit()
                    flash("Categoria aggiornata.", "ok")
                else:
                    nid = b.aggiungi_categoria(c, f["nome"], f["tipo"], f.get("gruppo", ""))
                    if f.get("natura") in ge.NATURE:
                        c.execute("UPDATE categorie_bilancio SET natura = ? WHERE id = ?", (f["natura"], nid))
                        c.commit()
                    flash("Categoria aggiunta.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("bilancio_categorie"))
        cats = b.categorie(c, solo_attive=False)
        gruppi = sorted({x["gruppo"] for x in cats})
        uso = dict(c.execute("SELECT categoria_id, COUNT(*) FROM movimenti_bilancio "
                             "GROUP BY categoria_id").fetchall())
        return render_template("bilancio_categorie.html", cats=cats, gruppi=gruppi, uso=uso)

    # ------------------------------------------------------------ dipendenti
    def _form_dipendente(f) -> dict:
        dati = {k: (f.get(k) or None) for k in ("nome", "mansione", "tipo_contratto", "data_assunzione",
                                                 "data_cessazione", "note")}
        for k in ("ore_settimanali", "lordo_mensile", "netto_mensile", "inps_dip_pct",
                  "inps_ditta_pct", "inail_pct"):
            if f.get(k):
                dati[k] = _float(f[k])
        for k in ("mensilita", "giorno_pagamento"):
            if f.get(k):
                dati[k] = int(f[k])
        dati["attivo"] = 1 if f.get("attivo", "1") == "1" else 0
        return dati

    @app.route("/dipendenti", methods=["GET", "POST"])
    def dipendenti():
        c = db()
        if request.method == "POST":
            try:
                did = dp.salva_dipendente(c, _form_dipendente(request.form))
                flash("Dipendente aggiunto.", "ok")
                return redirect(url_for("dipendente", did=did))
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("dipendenti"))
        oggi = date.today()
        anno = int(request.args.get("anno") or oggi.year)
        mese = int(request.args.get("mese") or oggi.month)
        lista = []
        for d in dp.dipendenti(c):
            lista.append({"d": d, "tfr": dp.tfr_maturato(c, d["id"]),
                          "costo_orario": dp.costo_orario(c, d["id"]),
                          "busta": dp.busta(c, d["id"], anno, mese)})
        buste_mese = dp.buste(c, anno=anno, mese=mese)
        n_esempi = c.execute("SELECT COUNT(*) FROM dipendenti WHERE nome LIKE ?",
                             (b.ESEMPIO + "%",)).fetchone()[0]
        return render_template("dipendenti.html", lista=lista, anno=anno, mese=mese, MESI=MESI,
                               buste_mese=buste_mese, costo_az=dp.costo_azienda, n_esempi=n_esempi,
                               tfr_tot=sum(x["tfr"] for x in lista),
                               costo_mese=sum(dp.costo_azienda(x) for x in buste_mese))

    @app.route("/dipendenti/prepara", methods=["POST"])
    def dipendenti_prepara():
        anno, mese = int(request.form["anno"]), int(request.form["mese"])
        n = dp.prepara_mese(db(), anno, mese)
        flash(f"Preparate {n} buste di {MESI[mese]} {anno}, con le uscite da pagare nel Bilancio. "
              "Controlla i valori con i cedolini del consulente." if n else
              "Le buste di questo mese ci sono gia'.", "ok")
        return redirect(url_for("dipendenti", anno=anno, mese=mese))

    @app.route("/dipendenti/esempi", methods=["POST"])
    def dipendenti_esempi():
        c = db()
        if request.form.get("azione") == "elimina":
            dp.elimina_esempi(c)
            flash("Dipendenti di esempio eliminati, con buste, ore e uscite collegate.", "ok")
        else:
            n = dp.carica_esempi(c)
            flash(f"Caricati 2 dipendenti di esempio con {n} buste paga.", "ok")
        return redirect(url_for("dipendenti"))

    @app.route("/dipendenti/<int:did>", methods=["GET", "POST"])
    def dipendente(did):
        c = db()
        try:
            d = dp.dipendente(c, did)
        except KeyError:
            return redirect(url_for("dipendenti"))
        if request.method == "POST":
            f = request.form
            try:
                if f.get("azione") == "ore":
                    dp.registra_ore(c, did, int(f["commessa_id"]), f["data"], _float(f["ore"]),
                                    f.get("descrizione", ""))
                    flash("Ore registrate.", "ok")
                elif f.get("azione") == "elimina_ore":
                    dp.elimina_ore(c, int(f["id"]))
                else:
                    dp.salva_dipendente(c, _form_dipendente(f), did)
                    flash("Dati salvati.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("dipendente", did=did))
        lista = dp.buste(c, did=did)
        return render_template(
            "dipendente.html", d=d, buste=lista, costo_az=dp.costo_azienda, MESI=MESI,
            costo_tot=sum(dp.costo_azienda(x) for x in lista),
            tfr=dp.tfr_maturato(c, did), costo_orario=dp.costo_orario(c, did),
            ore=dp.ore(c, did=did),
            commesse=c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall())

    @app.route("/dipendenti/<int:did>/busta/<int:anno>/<int:mese>", methods=["GET", "POST"])
    def busta(did, anno, mese):
        c = db()
        d = dp.dipendente(c, did)
        if request.method == "POST":
            f = request.form
            if f.get("azione") == "elimina":
                bp = dp.busta(c, did, anno, mese)
                if bp:
                    dp.elimina_busta(c, bp["id"])
                flash("Busta eliminata (le uscite gia' pagate restano nel Bilancio).", "ok")
                return redirect(url_for("dipendente", did=did))
            try:
                valori = {k: _float(f[k]) for k in ("lordo", "netto", "inps_dip", "inps_ditta", "irpef",
                                                     "inail", "tfr", "ore_lavorate") if f.get(k)}
                dp.registra_busta(c, did, anno, mese, valori)
                flash("Busta salvata. Le uscite nel Bilancio sono aggiornate.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("dipendente", did=did))
        bp = dp.busta(c, did, anno, mese)
        valori = dict(bp) if bp else dp.proposta_busta(c, did, anno, mese)
        return render_template("busta.html", d=d, anno=anno, mese=mese, MESI=MESI, v=valori,
                               esiste=bp is not None)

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

    @app.template_filter("campo")
    def f_campo(v):
        """Numero per un campo da modificare: 1234,5 (senza separatore delle migliaia)."""
        from jinja2 import Undefined
        if v is None or v == "" or isinstance(v, Undefined):
            return ""
        testo = f"{float(v):.8f}".rstrip("0").rstrip(".")
        return testo.replace(".", ",")

    def _num_form(v):
        v = (v or "").strip()
        return _float(v) if v else None

    def _fattura_da_form(f, originale: dict) -> dict:
        dati = fa._vuota()
        dati.update({k: originale.get(k) for k in ("formato", "file_nome", "file_sha256", "ddt", "cita")
                     if originale.get(k) is not None})
        dati["tipo_documento"] = f.get("tipo_documento") or "TD01"
        dati["numero"] = f.get("numero", "").strip()
        dati["data"] = f.get("data", "").strip()
        for parte in ("cedente", "cessionario"):
            dati[parte] = {k: f.get(f"{parte}_{k}", "").strip() for k in ("nome", "piva", "cf", "indirizzo")}
            dati[parte].update({k: (originale.get(parte) or {}).get(k) or "" for k in ("sdi", "pec")})
        for k in ("imponibile", "imposta", "totale"):
            dati[k] = _num_form(f.get(k))
        righe = []
        for i in range(int(f.get("n_righe") or 0)):
            g = lambda k: f.get(f"r{i}_{k}", "")
            r = {"nr": g("nr"), "codice": g("codice").strip(), "descrizione": g("descrizione").strip(),
                 "quantita": _num_form(g("quantita")), "um": g("um").strip(), "prezzo": _num_form(g("prezzo")),
                 "importo": _num_form(g("importo")), "iva_pct": _num_form(g("iva_pct")),
                 "prezzo_listino": _num_form(g("prezzo_listino")), "sconto": _num_form(g("sconto")),
                 "aggiorna": None}
            r["aggiorna"] = bool(r["codice"] and r["quantita"] and r["prezzo"] is not None)
            if r["importo"] is None and r["quantita"] is not None and r["prezzo"] is not None:
                r["importo"] = round(r["quantita"] * r["prezzo"], 2)
            if r["descrizione"] or r["codice"] or r["importo"]:
                righe.append(r)
        dati["righe"] = righe
        scad = []
        for i in range(int(f.get("n_scadenze") or 0)):
            d, imp = f.get(f"s{i}_data", "").strip(), _num_form(f.get(f"s{i}_importo"))
            if d and imp is not None:
                scad.append({"data": d, "importo": imp, "modalita": f.get(f"s{i}_modalita", "").strip(),
                             "iban": f.get(f"s{i}_iban", "").strip()})
        dati["scadenze"] = scad
        if dati["imponibile"] is None and righe:
            dati["imponibile"] = round(sum(r["importo"] or 0 for r in righe), 2)
        if dati["totale"] is None and dati["imponibile"] is not None:
            dati["totale"] = round(dati["imponibile"] + (dati["imposta"] or 0), 2)
        if not scad and dati["totale"] is not None and dati["data"]:
            dati["scadenze"] = [{"data": dati["data"], "importo": dati["totale"], "modalita": "", "iban": ""}]
        return dati

    @app.route("/fatture")
    def fatture():
        c = db()
        a = request.args
        anno = int(a["anno"]) if a.get("anno") else None
        righe = fa.elenco(c, tipo=a.get("tipo", ""), anno=anno, q=a.get("q", "").strip(),
                          stato=a.get("stato", ""), categoria=_cat_filtro(a.get("categoria")))
        anni = [int(r[0]) for r in c.execute("SELECT DISTINCT substr(data,1,4) FROM fatture ORDER BY 1 DESC")]
        return render_template("fatture.html", righe=righe, tot=fa.totali(righe), a=a, anni=anni,
                               categorie=b.categorie(c), cat_sel=_cat_filtro(a.get("categoria")) or 0,
                               TIPI_DOC=fa.TIPI_DOCUMENTO, ditta_piva=fa.impostazione(c, "ditta_piva"),
                               ditta_nome=fa.impostazione(c, "ditta_nome"), segno=fa.segno)

    @app.route("/fatture/ditta", methods=["POST"])
    def fatture_ditta():
        c = db()
        for k, _ in fa.CAMPI_DITTA:
            if k in request.form:
                fa.imposta(c, k, request.form.get(k, "").strip())
        msg = "Dati della ditta salvati."
        f = request.files.get("logo")
        if request.form.get("logo_predefinito") and _logo_file() and _logo_file().exists():
            _logo_file().unlink()
            msg += " Logo predefinito ripristinato."
        elif f and f.filename:
            from . import logo as lg
            try:
                dati = lg.prepara(f.read())
            except Exception:
                flash("Il logo non è un'immagine leggibile (usa PNG o JPG).", "errore")
                return redirect(request.form.get("torna") or url_for("fatture"))
            _logo_file().parent.mkdir(parents=True, exist_ok=True)
            _logo_file().write_bytes(dati)
            msg += " Logo aggiornato."
        flash(msg, "ok")
        return redirect(request.form.get("torna") or url_for("fatture"))

    def _logo_file() -> Path | None:
        return (archivio.parent / "logo.png") if archivio is not None else None

    @app.route("/logo")
    def logo():
        """Logo della barra in alto: quello caricato in Impostazioni, altrimenti quello predefinito."""
        p = _logo_file()
        if p is not None and p.exists():
            return send_file(p.resolve(), mimetype="image/png", max_age=0)
        return send_file(Path(app.root_path) / "static" / "logo_bci_pmi.png", mimetype="image/png", max_age=0)

    @app.route("/fatture/importa", methods=["POST"])
    def fatture_importa():
        files = [f for f in request.files.getlist("file") if f and f.filename]
        if not files:
            flash("Scegli almeno un file.", "errore")
            return redirect(url_for("fatture"))
        coda = []
        for f in files:
            percorso = salva_upload(f)
            try:
                for dati in fa.leggi_file(f.filename, percorso.read_bytes()):
                    dati["file_percorso"] = _relativo(percorso)
                    coda.append({"fattura": dati, "stato": "da confermare"})
            except Exception as e:
                flash(f"{f.filename}: non riesco a leggerlo ({e}).", "errore")
        if not coda:
            return redirect(url_for("fatture"))
        token = _nuovo_token()
        _attesa_scrivi(token, {"coda": coda})
        if len(coda) > 1:
            flash(f"Trovate {len(coda)} fatture: controllale e confermale una alla volta.", "ok")
        return redirect(url_for("fattura_anteprima", token=token, i=0))

    @app.route("/fatture/nuova")
    def fattura_nuova():
        dati = fa.fattura_vuota()
        dati["righe"] = [{"nr": str(i + 1), "codice": "", "descrizione": "", "quantita": None, "um": "",
                          "prezzo": None, "importo": None, "iva_pct": 22, "sconto": None} for i in range(6)]
        tipo = request.args.get("tipo", "acquisto")
        mia = {"nome": fa.impostazione(db(), "ditta_nome"), "piva": fa.impostazione(db(), "ditta_piva"),
               "cf": "", "indirizzo": ""}
        dati["cessionario" if tipo == "acquisto" else "cedente"] = mia
        token = _nuovo_token()
        _attesa_scrivi(token, {"coda": [{"fattura": dati, "stato": "da confermare", "tipo": tipo}]})
        return redirect(url_for("fattura_anteprima", token=token, i=0))

    @app.route("/fatture/anteprima/<token>/<int:i>", methods=["GET", "POST"])
    def fattura_anteprima(token, i):
        c = db()
        attesa = _attesa_leggi(token)
        if attesa is None or i >= len(attesa["coda"]):
            flash("Anteprima scaduta: ricarica il file.", "avviso")
            return redirect(url_for("fatture"))
        voce = attesa["coda"][i]
        originale = voce["fattura"]
        verifica = None
        if request.method == "POST":
            f = request.form
            dati = _fattura_da_form(f, originale)
            tipo = f.get("tipo") or "acquisto"
            cat_scelta = f.get("categoria_id") or ""
            nuova_cat = {"nome": (f.get("nuova_cat_nome") or "").strip(),
                         "gruppo": (f.get("nuova_cat_gruppo") or "").strip() or "Altro"} if cat_scelta == "nuova" else None
            opzioni = dict(tipo=tipo, categoria_id=int(cat_scelta) if cat_scelta.isdigit() else None,
                           commessa=f.get("commessa") or None, registra_bilancio=bool(f.get("registra_bilancio")),
                           aggiorna_prezzi=bool(f.get("aggiorna_prezzi")), crea_articoli=bool(f.get("crea_articoli")),
                           carico_magazzino=f.get("carico_magazzino") or None,
                           soggetto_id=int(f["soggetto_id"]) if f.get("soggetto_id") else None,
                           gruppo_lavoro_id=int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None,
                           tipo_spesa=(f.get("tipo_spesa") or "materiale") if tipo == "acquisto" else None,
                           ricorrente=_ricorrente_da_form(f),
                           dati_ditta={k[len("salva_ditta_"):]: v for k, v in f.items() if k.startswith("salva_ditta_")})
            if f.get("azione") == "salva":
                if nuova_cat is not None:
                    if not nuova_cat["nome"]:
                        flash("Scrivi il nome della nuova categoria.", "errore")
                        return redirect(url_for("fattura_anteprima", token=token, i=i))
                    tipo_mov = "uscita" if (tipo == "acquisto") != (dati.get("tipo_documento") == "TD04") else "entrata"
                    opzioni["categoria_id"] = b.aggiungi_categoria(c, nuova_cat["nome"], tipo_mov, nuova_cat["gruppo"])
                contro_f = dati["cedente"] if tipo == "acquisto" else dati["cessionario"]
                abituali = {r["id"] for r in fa.categorie_abituali(c, tipo, contro_f, opzioni["soggetto_id"])}
                if abituali and opzioni["categoria_id"] and opzioni["categoria_id"] not in abituali \
                        and not f.get("conferma_categoria"):
                    flash("Conferma che la categoria nuova vale anche per questo fornitore.", "errore")
                    return redirect(url_for("fattura_anteprima", token=token, i=i))
                # scelte del popup sui prezzi: aggiorna / non aggiornare / valore a mano
                for idx, r in enumerate(dati["righe"]):
                    scelta = f.get(f"pz{idx}_scelta")
                    if scelta == "no":
                        r["prezzo_db"] = None
                    elif scelta == "mano":
                        r["prezzo_db"] = _num_form(f.get(f"pz{idx}_valore"))
                        if r["prezzo_db"] is None:
                            flash(f"Riga {r.get('codice')}: scrivi il prezzo a mano o scegli un'altra opzione.",
                                  "errore")
                            return redirect(url_for("fattura_anteprima", token=token, i=i))
                try:
                    dup = fa.duplicata(c, dati, tipo)
                    collega = {"collegata_id": int(f["collega_id"]), "tipo": f.get("collega_tipo") or "integrazione"} \
                        if f.get("collega_id") else None
                    esito = fa.salva(c, dati, aggiorna_anagrafica=bool(f.get("aggiorna_anagrafica")), collega=collega,
                                     sostituisci_id=dup["id"] if dup is not None and f.get("aggiorna_esistente") else None,
                                     sostituisci_movimenti=[int(x) for x in f.getlist("collega_movimento")],
                                     file_percorso=originale.get("file_percorso"), **opzioni)
                except fa.FatturaDuplicata as e:
                    flash(str(e), "avviso")
                    return redirect(url_for("fattura_anteprima", token=token, i=i))
                except Exception as e:
                    flash(f"Errore: {e}", "errore")
                    voce["fattura"] = dati | {"file_percorso": originale.get("file_percorso")}
                    _attesa_scrivi(token, attesa)
                    return redirect(url_for("fattura_anteprima", token=token, i=i))
                riattivati = [cod for cod in f.getlist("riattiva") if cod]
                for cod in riattivati:
                    c.execute("UPDATE articoli SET attivo = 1 WHERE codice = ?", (cod,))
                if riattivati:
                    c.commit()
                voce["stato"], voce["id"] = "salvata", esito["id"]
                _attesa_scrivi(token, attesa)
                parti = [f"Fattura {dati['numero']} " + ("aggiornata" if f.get("aggiorna_esistente") and dup is not None
                                                          else "salvata")]
                if esito["scadenze"] and opzioni["registra_bilancio"]:
                    parti.append(f"{esito['scadenze']} scadenze nel Bilancio")
                if esito["prezzi"]:
                    parti.append(f"{esito['prezzi']} prezzi fornitore aggiornati")
                if esito["articoli_creati"]:
                    parti.append(f"{esito['articoli_creati']} articoli nuovi")
                if esito["carichi"]:
                    parti.append(f"{esito['carichi']} carichi in magazzino")
                if esito.get("collegata"):
                    parti.append("collegata alla fattura che cita")
                if esito.get("ricorrente"):
                    parti.append("spesa ricorrente " + ("creata" if esito.get("ricorrente_nuova") else "aggiornata"))
                if riattivati:
                    parti.append("riattivat" + ("o " if len(riattivati) == 1 else "i ") + ", ".join(riattivati))
                flash(", ".join(parti) + ".", "ok")
                for avv in esito["avvisi"]:
                    flash(avv, "avviso")
                prossima = next((j for j, v in enumerate(attesa["coda"]) if v["stato"] == "da confermare"), None)
                if prossima is not None:
                    return redirect(url_for("fattura_anteprima", token=token, i=prossima))
                return redirect(url_for("fattura", fid=esito["id"]))
            if f.get("azione") == "salta":
                voce["stato"] = "saltata"
                _attesa_scrivi(token, attesa)
                prossima = next((j for j, v in enumerate(attesa["coda"]) if v["stato"] == "da confermare"), None)
                return redirect(url_for("fattura_anteprima", token=token, i=prossima) if prossima is not None
                                else url_for("fatture"))
            # azione "verifica": ricalcola e mostra il popup con le differenze
            voce["fattura"] = dati | {"file_percorso": originale.get("file_percorso")}
            voce["tipo"] = tipo
            if voce.get("tipo") and voce["tipo"] != tipo:
                opzioni["soggetto_id"] = None      # cambiato il tipo: fornitore e cliente si scambiano
            voce["opzioni"] = {k: v for k, v in opzioni.items() if k != "tipo"}
            voce["aggiorna_esistente"] = bool(f.get("aggiorna_esistente"))
            voce["riattiva"] = [x for x in f.getlist("riattiva") if x]
            voce["collega"] = {"id": f.get("collega_id") or "", "tipo": f.get("collega_tipo") or ""}
            voce["nuova_cat"] = nuova_cat
            _attesa_scrivi(token, attesa)
            originale = voce["fattura"]
            verifica = f.get("azione") == "verifica"
        an = fa.analizza(c, originale, voce.get("tipo"), (voce.get("opzioni") or {}).get("soggetto_id"))
        if voce.get("opzioni") and voce["opzioni"].get("categoria_id"):
            an["categoria_id"] = voce["opzioni"]["categoria_id"]
        if verifica:
            if not voce["opzioni"]["aggiorna_prezzi"]:
                an["prezzi"] = []
            if not voce["opzioni"]["crea_articoli"]:
                an["prezzi"] = [p for p in an["prezzi"] if not p["articolo_nuovo"]]
        commesse_elenco = c.execute("SELECT numero FROM commesse ORDER BY id DESC").fetchall()
        return render_template("fattura_anteprima.html", f=originale, an=an, token=token, i=i,
                               coda=attesa["coda"], verifica=verifica, op=voce.get("opzioni") or {},
                               aggiorna_esistente=voce.get("aggiorna_esistente", False),
                               riattiva_scelti=voce.get("riattiva", []), collega_scelta=voce.get("collega"),
                               TIPI_COLLEGAMENTO=fa.TIPI_COLLEGAMENTO, TIPI_SPESA=fa.TIPI_SPESA, FREQUENZE=b.FREQUENZE,
                               nuova_cat=voce.get("nuova_cat"), MACRO_USCITE=b.MACRO_USCITE,
                               MACRO_DIRETTE=b.MACRO_DIRETTE,
                               categorie=b.categorie(c), commesse=commesse_elenco,
                               TIPI_DOC=fa.TIPI_DOCUMENTO, unita=fa.unita)

    def _ricorrente_da_form(f) -> dict | None:
        """Spesa generale: 'id:N' conferma la ricorrente N, 'nuova' la crea ogni ric_frequenza mesi."""
        v = f.get("ricorrente") or ""
        if v.startswith("id:"):
            return {"id": int(v[3:])}
        if v == "nuova":
            return {"nuova": True, "frequenza": int(f.get("ric_frequenza") or 1)}
        return None

    @app.route("/fatture/<int:fid>/tipo-spesa", methods=["POST"])
    def fattura_tipo_spesa(fid):
        c = db()
        f = request.form
        try:
            e = fa.cambia_tipo_spesa(c, fid, f.get("tipo_spesa") or "materiale",
                                     categoria_id=int(f["categoria_id"]) if f.get("categoria_id") else None,
                                     ricorrente=_ricorrente_da_form(f))
        except ValueError as err:
            flash(str(err), "errore")
            return redirect(url_for("fattura", fid=fid))
        parti = [f"Ora è: {fa.TIPI_SPESA[f.get('tipo_spesa') or 'materiale'].lower()}"]
        if e["prezzi"] or e["carichi"]:
            parti.append(f"tolti {e['prezzi']} prezzi e {e['carichi']} carichi di magazzino")
        if e["ricorrente"]:
            parti.append("spesa ricorrente " + ("aggiornata" if (f.get("ricorrente") or "").startswith("id:") else "creata"))
        if e["stime"]:
            parti.append(f"{e['stime']} stime sostituite dall'importo vero")
        flash(", ".join(parti) + ".", "ok")
        return redirect(url_for("fattura", fid=fid))

    @app.route("/fatture/anteprima/<token>/annulla", methods=["POST"])
    def fattura_annulla(token):
        if _attesa_leggi(token) is not None:
            (_attesa_dir() / f"{token}.json").unlink(missing_ok=True)
        flash("Importazione annullata: non è stato salvato nulla.", "ok")
        return redirect(url_for("fatture"))

    @app.route("/fatture/<int:fid>", methods=["GET", "POST"])
    def fattura(fid):
        c = db()
        if request.method == "POST" and request.form.get("azione") == "elimina":
            tieni = bool(request.form.get("tieni_pagati"))
            fa.elimina(c, fid, tieni_pagati=tieni)
            flash("Fattura eliminata, con i suoi prezzi, carichi e voci del Bilancio" +
                  (" (i pagamenti già fatti restano come voci a mano)." if tieni else "."), "ok")
            return redirect(url_for("fatture"))
        testa, righe, scad = fa.dettaglio(c, fid)
        if testa is None:
            return redirect(url_for("fatture"))
        catena = fa.catena(c, fid)
        stessa = fa.stessa_controparte({"piva": testa["controparte_piva"], "cf": testa["controparte_cf"],
                                        "nome": testa["controparte"]})
        spesa = ric = None
        if testa["tipo"] == "acquisto":
            spesa = fa.riconosci_spesa({"cedente": {"nome": testa["controparte"]}, "righe": [dict(r) for r in righe]})
            ric = fa.ricorrente_per(c, testa["controparte"], testa["categoria_id"])
            legata = c.execute("SELECT v.* FROM movimenti_bilancio m JOIN voci_ricorrenti v ON v.id = m.ricorrente_id "
                               "WHERE m.fattura_id = ? LIMIT 1", (fid,)).fetchone()
            spesa["legata"] = legata
            car = testa["caricamento_id"] or 0
            spesa["prezzi"] = c.execute("SELECT COUNT(*) FROM prezzi WHERE caricamento_id = ?", (car,)).fetchone()[0]
            spesa["carichi"] = c.execute("SELECT COUNT(*) FROM movimenti WHERE caricamento_id = ?", (car,)).fetchone()[0]
        return render_template("fattura.html", avvisi_date=fa.controlla_date(testa["data"], [x["data"] for x in scad if not x["pagato"]]),
                               spesa=spesa, ricorrente=ric, TIPI_SPESA=fa.TIPI_SPESA,
                               FREQUENZE=b.FREQUENZE, categorie=b.categorie(c), fa=testa, righe=righe, scad=scad, TIPI_DOC=fa.TIPI_DOCUMENTO,
                               file_ok=_file_archiviato(testa["file_percorso"]) is not None,
                               coll=fa.collegamenti(c, fid), catena=catena, TIPI_COLLEGAMENTO=fa.TIPI_COLLEGAMENTO,
                               totale_lavoro=sum(fa.segno(x) * (x["imponibile"] or 0) for x in catena),
                               candidate=c.execute(
                                   "SELECT id, numero, data, tipo_documento, totale FROM fatture WHERE id != ? AND tipo = ? "
                                   f"AND {stessa[0]} ORDER BY data DESC", (fid, testa["tipo"], *stessa[1])).fetchall())

    @app.route("/fatture/<int:fid>/collega", methods=["POST"])
    def fattura_collega(fid):
        c = db()
        f = request.form
        try:
            if f.get("azione") == "togli":
                fa.scollega_fattura(c, int(f["link_id"]))
                flash("Collegamento tolto.", "ok")
            else:
                altra = int(f["altra_id"])
                # "precedente": questa fattura si riferisce all'altra; "successiva": il contrario
                nuova, vecchia = (fid, altra) if f.get("verso", "precedente") == "precedente" else (altra, fid)
                fa.collega_fattura(c, nuova, vecchia, f.get("tipo") or "integrazione",
                                   stessa_commessa=bool(f.get("stessa_commessa")))
                flash("Fatture collegate.", "ok")
        except (ValueError, KeyError) as e:
            flash(f"Non collegate: {e}", "errore")
        return redirect(url_for("fattura", fid=fid) + "#collegate")

    def _file_archiviato(percorso: str | None) -> Path | None:
        """Il file originale: i percorsi relativi partono dalla cartella del programma; se il database
        arriva da un altro PC (percorso vecchio o assoluto) lo cerca nell'archivio locale."""
        if not percorso:
            return None
        p = Path(percorso.replace("\\", "/"))
        if not p.is_absolute() and base is not None:
            p = base / p
        if p.exists():
            return p.resolve()
        parti = p.parts
        if archivio is not None and "archivio_file" in parti:
            locale = archivio.joinpath(*parti[parti.index("archivio_file") + 1:])
            if locale.exists():
                return locale.resolve()
        return None

    @app.route("/fatture/<int:fid>/vista")
    def fattura_vista(fid):
        c = db()
        testa, righe, scad = fa.dettaglio(c, fid)
        if testa is None:
            return redirect(url_for("fatture"))
        ditta = {k: fa.impostazione(c, k) for k, _ in fa.CAMPI_DITTA}
        return render_template("fattura_vista.html", fa=testa, righe=righe, scad=scad, TIPI_DOC=fa.TIPI_DOCUMENTO,
                               DITTA=ditta)

    @app.route("/fatture/<int:fid>/file")
    def fattura_file(fid):
        r = db().execute("SELECT file_percorso, file_nome FROM fatture WHERE id = ?", (fid,)).fetchone()
        percorso = _file_archiviato(r["file_percorso"]) if r else None
        if not percorso:
            flash("File originale non disponibile.", "avviso")
            return redirect(url_for("fattura", fid=fid))
        return send_file(percorso, as_attachment=bool(request.args.get("scarica")), download_name=r["file_nome"])

    @app.route("/fatture/excel")
    def fatture_excel():
        a = request.args
        righe = fa.elenco(db(), tipo=a.get("tipo", ""), anno=int(a["anno"]) if a.get("anno") else None,
                          q=a.get("q", "").strip(), stato=a.get("stato", ""), categoria=_cat_filtro(a.get("categoria")))
        return _excel(fa.righe_excel(righe), "fatture.xlsx", "Fatture")

    @app.route("/clienti")
    def clienti():
        righe = db().execute(
            "SELECT cl.*, COUNT(f.id) AS n, SUM(CASE WHEN f.tipo_documento='TD04' THEN -f.totale ELSE f.totale END) "
            "AS totale, MAX(f.data) AS ultima, "
            "(SELECT COUNT(*) FROM preventivi p WHERE p.cliente_id = cl.id OR LOWER(TRIM(p.cliente)) = LOWER(TRIM(cl.nome))) AS n_prev, "
            "(SELECT COUNT(*) FROM commesse co WHERE co.cliente_id = cl.id OR LOWER(TRIM(co.cliente)) = LOWER(TRIM(cl.nome))) AS n_comm "
            "FROM clienti cl LEFT JOIN fatture f ON f.cliente_id = cl.id "
            "GROUP BY cl.id ORDER BY cl.nome").fetchall()
        return render_template("clienti.html", righe=righe)

    def _stessa_ditta(c, tabella, sog):
        """La stessa ditta nell'altra anagrafica (fornitore che e' anche cliente), riconosciuta dalla P.IVA o dal C.F."""
        return fa.trova_soggetto(c, tabella, {"piva": sog["piva"], "cf": sog["cf"], "nome": None}) \
            if (sog["piva"] or sog["cf"]) else None

    def _risultati_ricerca(c, q, per_gruppo):
        gruppi = rc.cerca(c, q, per_gruppo)
        for g_ in gruppi:
            for r in g_["risultati"]:
                r["url"] = url_for(r["endpoint"], **{r["param"]: r["id"]})
        return gruppi

    @app.route("/cerca")
    def cerca():
        q = (request.args.get("q") or "").strip()
        return render_template("cerca.html", q=q, gruppi=_risultati_ricerca(db(), q, 50) if q else [])

    @app.route("/cerca.json")
    def cerca_json():
        q = (request.args.get("q") or "").strip()[:80]
        return {"q": q, "gruppi": _risultati_ricerca(db(), q, 5)}

    @app.route("/clienti/<int:cid>")
    def cliente(cid):
        c = db()
        cl = c.execute("SELECT * FROM clienti WHERE id = ?", (cid,)).fetchone()
        if cl is None:
            return redirect(url_for("clienti"))
        stesso = "(x.cliente_id = ? OR LOWER(TRIM(x.cliente)) = LOWER(TRIM(?)))"
        prev = [dict(r) | pv.totali(c, r["id"]) for r in c.execute(
            f"SELECT x.*, co.numero AS commessa FROM preventivi x LEFT JOIN commesse co ON co.id = x.commessa_id "
            f"WHERE {stesso} ORDER BY x.data DESC, x.id DESC", (cid, cl["nome"])).fetchall()]
        comm = c.execute(f"SELECT x.* FROM commesse x WHERE {stesso} ORDER BY x.id DESC", (cid, cl["nome"])).fetchall()
        fatt = c.execute("SELECT * FROM fatture WHERE cliente_id = ? ORDER BY data DESC", (cid,)).fetchall()
        return render_template("cliente.html", cl=cl, prev=prev, comm=comm, fatt=fatt,
                               anche=_stessa_ditta(c, "fornitori", cl),
                               fatturato=sum(fa.segno(f) * (f["totale"] or 0) for f in fatt),
                               accettati=sum(p["imponibile"] for p in prev if p["stato"] == "accettato"),
                               NOMI_STATI=pv.NOMI_STATI, TIPI_DOC=fa.TIPI_DOCUMENTO)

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

    @app.route("/accesso", methods=["GET", "POST"])
    def accesso():
        c = db()
        errore = ""
        dopo = request.values.get("dopo") or "/"
        if not dopo.startswith("/") or dopo.startswith("//"):
            dopo = "/"
        if request.method == "POST":
            ip = request.remote_addr or ""
            if rete.troppi_tentativi(ip):
                errore = "Troppi tentativi: riprova tra qualche minuto."
            elif request.form.get("pin", "").strip() == fa.impostazione(c, "rete_pin") and fa.impostazione(c, "rete_pin"):
                session.permanent = True
                session["rete"] = _pin_versione(c)
                return redirect(dopo)
            else:
                rete.tentativo_sbagliato(ip)
                errore = "PIN sbagliato."
        return render_template("accesso.html", errore=errore, dopo=dopo)

    def _cartella_dati() -> Path:
        if app.config["DB"] == ":memory:":
            if "tmp" not in condivisa:
                import tempfile
                condivisa["tmp"] = Path(tempfile.mkdtemp())
            return condivisa["tmp"]
        return Path(app.config["DB"]).parent

    @app.route("/impostazioni")
    @app.route("/impostazioni/<sezione>")
    def strumenti(sezione="ditta"):
        c = db()
        cart = _cartella_dati()
        if request.args.get("errore"):
            flash(request.args["errore"], "errore")
        if sezione == "categorie":
            return redirect(url_for("bilancio_categorie"))
        if sezione not in SEZIONI_IMPOSTAZIONI:
            sezione = "ditta"       # si apre sempre sulla prima voce del menu
        extra = {}
        if sezione == "storico":
            a = request.args
            fs = {k: a.get(k, "") for k in ("tabella", "azione", "q", "dal", "al", "chi")}
            riga = int(a["riga"]) if a.get("riga", "").isdigit() else None
            extra = {"eventi": st.elenco(c, riga_id=riga if fs["tabella"] else None, **fs), "fs": fs, "riga": riga,
                     "TABELLE_STORICO": st.TABELLE, "AZIONI_STORICO": st.AZIONI, "n_storico": st.conteggio(c),
                     "dispositivi": st.dispositivi(c)}
        return render_template("strumenti.html", sezione=sezione, rie=adb.riepilogo(c), **extra,
                               ditta=[(k, e, fa.impostazione(c, k)) for k, e in fa.CAMPI_DITTA],
                               tutti_gruppi=ge.gruppi(c, solo_attivi=False), uso_gruppi=ge.uso_gruppi(c),
                               aliquote_iva=pv.aliquote(c, tutte=True),
                               n_copie=fa.impostazione(c, "copie_automatiche", "14"),
                               RETE=_info_rete(c) if sezione == "rete" else None,
                               SEZIONI=SEZIONI_IMPOSTAZIONI,
                               logo_personale=bool(_logo_file() and _logo_file().exists()),
                               cartelle=_cartelle_sistema(),
                               uso_aliquote={r[0]: r[1] for r in c.execute(
                                   "SELECT aliquota_id, COUNT(*) FROM preventivi GROUP BY aliquota_id")},
                               copie=adb.copie_sicurezza(cart / "copie_sicurezza"),
                               percorso_db=str(Path(app.config["DB"]).resolve()) if app.config["DB"] != ":memory:" else "")

    @app.route("/impostazioni/esporta")
    def strumenti_esporta():
        import tempfile
        con_file = request.args.get("con_file") == "1" and archivio is not None
        f = adb.esporta(db(), Path(tempfile.mkdtemp()), con_file=archivio if con_file else None)
        return send_file(io.BytesIO(f.read_bytes()), as_attachment=True, download_name=f.name,
                         mimetype="application/zip" if f.suffix == ".zip" else "application/octet-stream")

    @app.route("/impostazioni/gruppi", methods=["POST"])
    def impostazioni_gruppi():
        f = request.form
        try:
            ge.salva_gruppo(db(), f.get("nome", ""), int(f["padre_id"]) if f.get("padre_id") else None,
                            int(f["id"]) if f.get("id") else None, attivo=f.get("attivo", "1") == "1")
            flash("Gruppo salvato.", "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return redirect(url_for("strumenti", sezione="gruppi"))

    @app.route("/impostazioni/condividi", methods=["POST"])
    def strumenti_condividi():
        """Salva il file da condividere in una cartella e la apre in Esplora file:
        da li' si trascina in WhatsApp o in una email (il browser non puo' condividere file .db/.zip)."""
        import os
        import subprocess
        import sys
        con_file = request.form.get("con_file") == "1" and archivio is not None
        cartella = _cartella_dati().resolve().parent / "output" / "da_condividere" \
            if app.config["DB"] != ":memory:" else _cartella_dati() / "da_condividere"
        f = adb.esporta(db(), cartella, con_file=archivio if con_file else None)
        if sys.platform.startswith("win") and not app.config.get("TESTING"):
            try:
                subprocess.Popen(["explorer", "/select,", str(f)])
            except OSError:
                os.startfile(str(cartella))  # type: ignore[attr-defined]
        flash(f"File pronto: {f.name}. Si è aperta la cartella {cartella}: trascina il file nella chat di "
              "WhatsApp (WhatsApp Web o l'app) oppure allegalo alla email.", "ok")
        return redirect(url_for("strumenti", sezione="backup"))

    @app.route("/impostazioni/copie/<nome>")
    def strumenti_copia(nome):
        cart = _cartella_dati() / "copie_sicurezza"
        f = cart / Path(nome).name
        if not f.exists() or f.suffix != ".db":
            return redirect(url_for("strumenti"))
        return send_file(io.BytesIO(f.read_bytes()), as_attachment=True, download_name=f.name)

    @app.route("/impostazioni/importa", methods=["POST"])
    def strumenti_importa():
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Scegli il file del database da importare.", "errore")
            return redirect(url_for("strumenti"))
        cart = _cartella_dati() / "import_in_attesa"
        try:
            percorso, _ = adb.prepara_import(f.filename, f.read(), cart)
        except Exception as e:
            flash(f"{f.filename}: {e}", "errore")
            return redirect(url_for("strumenti"))
        return _anteprima_import(percorso, f.filename)

    @app.route("/impostazioni/copie/<nome>/ripristina", methods=["POST"])
    def strumenti_copia_ripristina(nome):
        f = _cartella_dati() / "copie_sicurezza" / Path(nome).name
        if not f.exists() or f.suffix != ".db":
            return redirect(url_for("strumenti", sezione="backup"))
        try:
            percorso, _ = adb.prepara_import(f.name, f.read_bytes(), _cartella_dati() / "import_in_attesa")
        except Exception as e:
            flash(f"{f.name}: {e}", "errore")
            return redirect(url_for("strumenti", sezione="backup"))
        return _anteprima_import(percorso, f.name)

    def _anteprima_import(percorso: Path, nome: str):
        nuovo = __import__("sqlite3").connect(str(percorso))
        try:
            rie_nuovo = adb.riepilogo(nuovo)
        finally:
            nuovo.close()
        try:
            gruppi = delta.confronta(db(), percorso)
        except Exception:          # file di una versione molto vecchia: si sostituisce e basta
            gruppi = []
        return render_template("strumenti_importa.html", attuale=adb.riepilogo(db()), nuovo=rie_nuovo,
                               token=percorso.parent.name, nome=nome, gruppi=gruppi,
                               n_diff=sum(len(g["voci"]) for g in gruppi))

    def _attesa_import(token: str):
        import re as _re
        if not _re.fullmatch(r"tmp[\w]+", token or ""):
            return None
        cartella = _cartella_dati() / "import_in_attesa" / token
        return cartella if cartella.is_dir() else None

    @app.route("/impostazioni/importa/<token>", methods=["POST"])
    def strumenti_importa_conferma(token):
        import shutil
        cartella = _attesa_import(token)
        if cartella is None:
            flash("Importazione scaduta: carica di nuovo il file.", "avviso")
            return redirect(url_for("strumenti"))
        if request.form.get("azione") != "conferma":
            shutil.rmtree(cartella, ignore_errors=True)
            flash("Importazione annullata: il database non è cambiato.", "ok")
            return redirect(url_for("strumenti"))
        db_file = next(iter(sorted(cartella.rglob("*.db")) + sorted(cartella.rglob("*.sqlite"))), None)
        n_file = sum(1 for x in (cartella / "archivio_file").rglob("*") if x.is_file()) \
            if (cartella / "archivio_file").exists() else 0
        esito_delta = None
        if request.form.get("con_delta"):
            tieni = set(request.form.getlist("tieni"))
            if tieni:
                try:
                    unito = cartella / "unito.db.tmp"
                    esito_delta = delta.unisci(db(), db_file, tieni, unito)
                    db_file = unito
                except Exception as e:
                    flash(f"Non sono riuscito a tenere le modifiche: {e}. Il database non è cambiato.", "errore")
                    shutil.rmtree(cartella, ignore_errors=True)
                    return redirect(url_for("strumenti", sezione="backup"))
        try:
            backup = adb.ripristina(db(), db_file, _cartella_dati() / "copie_sicurezza",
                                    file_archivio=(cartella / "archivio_file") if (cartella / "archivio_file").exists() else None,
                                    archivio=archivio)
        except Exception as e:
            flash(f"Errore durante l'importazione: {e}", "errore")
            return redirect(url_for("strumenti"))
        finally:
            shutil.rmtree(cartella, ignore_errors=True)
        # aggiorna la struttura se il database arriva da una versione precedente
        g.pop("db", None)
        if app.config["DB"] == ":memory:":
            pass
        else:
            connetti(app.config["DB"]).close()
        normalizza_percorsi()
        msg = f"Database importato. Quello di prima è salvato come copia di sicurezza: {backup.name}."
        if esito_delta:
            msg += f" Tenute {esito_delta['tenute']} modifiche fatte dopo"
            if esito_delta["aggiunte_per_dipendenza"]:
                msg += f" (di cui {esito_delta['aggiunte_per_dipendenza']} perché servono a quelle scelte)"
            msg += "."
            if esito_delta["saltate"]:
                msg += " Non tenute perché già presenti nel file: " + ", ".join(esito_delta["saltate"][:5]) + "."
        if n_file:
            msg += f" Ripristinati anche {n_file} file originali (PDF, XML)."
        flash(msg, "ok")
        return redirect(url_for("strumenti"))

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
