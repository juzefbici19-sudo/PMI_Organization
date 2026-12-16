"""Fatture: elenco, import con anteprima, dettaglio, collegamenti, file originali; dati della ditta e logo."""
from __future__ import annotations

from pathlib import Path
from flask import flash, redirect, render_template, request, send_file, url_for
from .. import bilancio as b
from .. import fatture as fa
from ..web import _cat_filtro


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _attesa_dir = h._attesa_dir; _attesa_leggi = h._attesa_leggi; _attesa_scrivi = h._attesa_scrivi
    _excel = h._excel; _float = h._float; _logo_file = h._logo_file; _nuovo_token = h._nuovo_token
    _relativo = h._relativo; archivio = h.archivio; base = h.base; db = h.db; salva_upload = h.salva_upload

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
            from .. import logo as lg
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
