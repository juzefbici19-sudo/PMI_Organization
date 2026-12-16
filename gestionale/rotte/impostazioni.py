"""Impostazioni: dati e sistema, IVA, gruppi, copie del database, condivisione, ripristino con differenze, assistenza, accesso dalla rete."""
from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from flask import flash, g, redirect, render_template, request, send_file, session, url_for
from .. import archivio_db as adb
from .. import delta
from .. import rete
from .. import preventivi as pv
from .. import configuratore as cf
from .. import cataloghi as ct
from .. import fatture as fa
from .. import gestione as ge
from .. import storico as st
from .. import VERSIONE
from ..db import connetti
from ..web import SEZIONI_IMPOSTAZIONI


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _info_rete = h._info_rete; _logo_file = h._logo_file; _num = h._num; _pin_versione = h._pin_versione
    archivio = h.archivio; base = h.base; condivisa = h.condivisa; db = h.db
    normalizza_percorsi = h.normalizza_percorsi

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
        elif sezione == "configuratore":
            schemi = [(se["nome"], ct.schemi_di(c, se["id"], solo_attivi=True)) for se in ct.serie_attive(c)]
            extra = {"PRED": cf.predefiniti(c), "PRED_SCHEMI": schemi, "PRED_VETRI": ct.vetri_attivi(c),
                     "PRED_COLORI": ct.colori(c), "MISURE": cf.MISURE,
                     "PRED_SISTEMI": [(k[len("sistema_"):], nome, ct.sistemi_ferramenta(c, k[len("sistema_"):]))
                                      for k, nome, _ in cf.PREDEFINITI if k.startswith("sistema_")]}
        return render_template("strumenti.html", sezione=sezione, rie=adb.riepilogo(c), **extra,
                               ditta=[(k, e, fa.impostazione(c, k)) for k, e in fa.CAMPI_DITTA],
                               tutti_gruppi=ge.gruppi(c, solo_attivi=False), uso_gruppi=ge.uso_gruppi(c),
                               aliquote_iva=pv.aliquote(c, tutte=True),
                               n_copie=fa.impostazione(c, "copie_automatiche", "14"),
                               RETE=_info_rete(c) if sezione == "rete" else None,
                               SEZIONI=SEZIONI_IMPOSTAZIONI,
                               CONFIGURATORE=[(k, e, fa.impostazione(c, k, d), a) for k, e, d, a in cf.IMPOSTAZIONI],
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
