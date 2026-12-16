"""Preventivi: elenco, caricamento da file, voci, accettazione e stampa."""
from __future__ import annotations

import io
from datetime import datetime

from flask import flash, jsonify, redirect, render_template, request, send_file, url_for
from .. import preventivi_import as pimp
from .. import preventivi as pv
from .. import fatture as fa
from .. import magazzino as mg
from .. import cataloghi as ct
from .. import configuratore as cf
from .. import storico as st


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _num = h._num; db = h.db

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
            da = st.ultimo_evento(c)
            try:
                if azione in ("salva", "aggiungi", "ricarico", "distinta"):
                    _salva_testata(c, p, f)
                    st.registra_operazione(c, pid, "Modificato il preventivo", da, chiave="testata")
                    da = st.ultimo_evento(c)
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
                if azione in ("aggiungi", "ricarico", "distinta", "inviato", "rifiutato", "scaduto", "bozza"):
                    st.registra_operazione(c, pid, {"aggiungi": "Aggiunta una riga", "ricarico": "Applicato il ricarico",
                                                    "distinta": "Aggiunti i materiali della distinta"}.get(
                                                        azione, f"Stato: {pv.NOMI_STATI.get(azione, azione)}"), da)
                elif azione in ("duplica", "copia_nuovo"):
                    prima = pv.totali(c, pid)["imponibile"]
                    errori: list[str] = []
                    nid = pv.duplica(c, pid, nuovo=azione == "copia_nuovo", errori=errori)
                    dopo = pv.totali(c, nid)["imponibile"]
                    euro = app.jinja_env.filters["euro"]
                    cosa = "Nuova revisione" if azione == "duplica" else "Nuovo preventivo"
                    flash(f"{cosa} {pv.preventivo(c, nid)['numero']} con i prezzi di oggi: imponibile da "
                          f"{euro(prima)} a {euro(dopo)}. Il preventivo di prima resta com'era.", "ok")
                    for e in errori:
                        flash(f"Da controllare: {e}", "errore")
                    return redirect(url_for("preventivo", pid=nid))
                elif azione == "elimina":
                    pv.elimina(c, pid)
                    flash(f"Preventivo {p['numero']} eliminato.", "ok")
                    return redirect(url_for("preventivi"))
            except (ValueError, KeyError) as e:
                flash(f"Non salvato: {e}", "errore")
            return redirect(url_for("preventivo", pid=pid) + ("#righe" if azione in ("aggiungi", "ricarico", "distinta") else ""))
        posizioni = [(r, cf.calcolo_salvato(r)) for r in cf.posizioni(c, pid)]
        return render_template("preventivo.html", p=p, righe=pv.righe(c, pid), t=pv.totali(c, pid),
                               annullabile=st.da_annullare(c, pid), CAMPI_MASSA=cf.CAMPI_MASSA,
                               tel_cliente=(c.execute("SELECT telefono FROM clienti WHERE id = ?", (p["cliente_id"],))
                                            .fetchone() or {"telefono": None})["telefono"] if p["cliente_id"] else None,
                               ditta_nome=fa.impostazione(c, "ditta_nome") or "",
                               VETRI=ct.vetri_attivi(c), COLORI=ct.colori(c),
                               SISTEMI=[(k, nome, ct.sistemi_ferramenta(c, k)) for k, nome in ct.FERRAMENTE.items()],
                               posizioni=posizioni, tpos=cf.totali_posizioni(c, pid), ZONE=cf.ZONE_UW,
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

    def _salva_testata(c, p, f, *, elimina_righe: bool = True):
        """Testata e righe del preventivo dal form (anche per il salvataggio automatico, che non toglie righe)."""
        pid = p["id"]
        pv.aggiorna_testata(c, pid, {
            "cliente": f.get("cliente", "").strip() or None, "oggetto": f.get("oggetto", "").strip() or None,
            "indirizzo": f.get("indirizzo", "").strip() or None, "data": f.get("data") or p["data"],
            "validita_giorni": int(f.get("validita_giorni") or 30), "sconto_pct": _num(f.get("sconto_pct"), 0),
            "iva_pct": p["iva_pct"], "condizioni": f.get("condizioni") or None,
            "note": f.get("note") or None, "zona_climatica": f.get("zona_climatica") or None})
        if f.get("aliquota_id"):
            pv.imposta_aliquota(c, pid, int(f["aliquota_id"]))
        if "impegna_presente" in f:
            c.execute("UPDATE preventivi SET impegna_magazzino = ? WHERE id = ?",
                      (1 if f.get("impegna_magazzino") else 0, pid))
            c.commit()
        ids = f.getlist("r_id")
        pv.salva_righe(c, pid, [{
            "id": int(rid), "ordine": i, "tipo": f.get(f"r_tipo_{rid}", "materiale"),
            "descrizione": f.get(f"r_desc_{rid}", ""), "quantita": _num(f.get(f"r_q_{rid}"), 0),
            "um": f.get(f"r_um_{rid}") or None, "costo": _num(f.get(f"r_costo_{rid}")),
            "prezzo": _num(f.get(f"r_prezzo_{rid}")), "elimina": elimina_righe and f.get(f"r_del_{rid}")}
            for i, rid in enumerate(ids)])

    @app.route("/preventivi/<int:pid>/autosalva", methods=["POST"])
    def preventivo_autosalva(pid):
        """Salvataggio automatico di testata e righe (le righe da togliere aspettano il pulsante Salva)."""
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            return jsonify({"errore": "Preventivo non trovato."}), 404
        try:
            with st.operazione(c, pid, "Modificato il preventivo", chiave="testata"):
                _salva_testata(c, p, request.form, elimina_righe=False)
        except (ValueError, KeyError) as e:
            return jsonify({"errore": str(e)})
        op = st.da_annullare(c, pid)
        return jsonify({"ok": True, "ora": datetime.now().strftime("%H:%M:%S"),
                        "annulla": op["descrizione"] if op else None})

    @app.route("/preventivi/<int:pid>/annulla", methods=["POST"])
    def preventivo_annulla(pid):
        c = db()
        if pv.preventivo(c, pid) is None:
            return redirect(url_for("preventivi"))
        try:
            flash(f"Annullato: {pv.annulla(c, pid)}.", "ok")
        except ValueError as e:
            flash(str(e), "errore")
        pos_id = request.form.get("pos_id", "")
        if pos_id.isdigit() and (r := cf.posizione(c, int(pos_id))) is not None and r["preventivo_id"] == pid:
            return redirect(url_for("posizione", pid=pid, pos_id=int(pos_id)))
        return redirect(url_for("preventivo", pid=pid))

    def _aliquote_per(c, p):
        """Aliquote valide alla data del preventivo, piu' quella gia' scelta anche se ora scaduta o disattivata."""
        elenco = list(pv.aliquote(c, p["data"]))
        if p["aliquota_id"] and all(a["id"] != p["aliquota_id"] for a in elenco):
            vecchia = c.execute("SELECT * FROM aliquote_iva WHERE id = ?", (p["aliquota_id"],)).fetchone()
            if vecchia:
                elenco.insert(0, vecchia)
        return elenco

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
        return _pagina_stampa(c, p)

    def _pagina_stampa(c, p, pdf: bool = False):
        pid = p["id"]
        ditta = {k: fa.impostazione(c, k) for k, _ in fa.CAMPI_DITTA}
        rr = pv.righe(c, pid)
        gruppi = [(k, [r for r in rr if r["tipo"] == k]) for k, _ in pv.TIPI]
        posizioni = [(r, cf.calcolo_salvato(r)) for r in cf.posizioni(c, pid)]
        return render_template("preventivo_stampa.html", p=p, gruppi=[x for x in gruppi if x[1]], t=pv.totali(c, pid),
                               posizioni=posizioni, ZONE=cf.ZONE_UW, APERTURE=cf.APERTURE_ANTA,
                               PRODOTTI=ct.PRODOTTI, MATERIALI=ct.MATERIALI, pdf=pdf,
                               DITTA=ditta, NOMI_TIPI=pv.NOMI_TIPI, dettaglio=request.args.get("dettaglio", "1") == "1")

    def _nome_pdf(p) -> str:
        nome = f"Preventivo {p['numero']}" + (f" {p['cliente']}" if p["cliente"] else "")
        return "".join(ch if ch.isalnum() or ch in " -_." else "-" for ch in nome).strip() + ".pdf"

    @app.route("/preventivi/<int:pid>/pdf")
    def preventivo_pdf(pid):
        """Il PDF del preventivo, fatto dal browser del PC (Edge): da scaricare e allegare su WhatsApp."""
        from .. import stampa_pdf as sp
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            return redirect(url_for("preventivi"))
        try:
            dati = sp.html_in_pdf(_pagina_stampa(c, p, pdf=True))
        except sp.ErrorePdf as e:
            return render_template("errore.html", titolo="PDF non creato",
                                   testo=f"Non sono riuscito a creare il PDF: {e} Apri \"Anteprima e stampa\" "
                                         "e scegli \"Salva come PDF\" come stampante."), 503
        return send_file(io.BytesIO(dati), mimetype="application/pdf", as_attachment=True,
                         download_name=_nome_pdf(p), max_age=0)

    @app.route("/preventivi/<int:pid>/whatsapp", methods=["POST"])
    def preventivo_whatsapp(pid):
        """Chiamata quando si apre WhatsApp per mandare il preventivo: lo segna come inviato."""
        c = db()
        f = request.form
        try:
            da = st.ultimo_evento(c)
            esito = pv.segna_inviato_whatsapp(c, pid, f.get("telefono"), bool(f.get("salva_telefono")))
            st.registra_operazione(c, pid, "Inviato su WhatsApp", da)
        except ValueError as e:
            return jsonify({"errore": str(e)}), 400
        return jsonify({"ok": True, **esito})
