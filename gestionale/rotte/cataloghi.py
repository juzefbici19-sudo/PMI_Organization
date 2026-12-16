"""Cataloghi dei fornitori: elenco, caricamento (Excel o dati inclusi), serie, tipologie, vetri e colori."""
from __future__ import annotations

import json

from flask import abort, flash, redirect, render_template, request, send_file, url_for

from .. import catalogo_pdf as cp
from .. import catalogo_riconosci as cr
from .. import cataloghi as ct
from .. import configuratore as cf
from .. import materiali as m
from .. import servizi as s


def registra(app, h):
    db = h.db

    def _fornitore(c, f) -> int | None:
        """Fornitore scritto (se non c'e' si crea) o scelto dall'elenco; nessuno = si collega dopo."""
        nome = (f.get("fornitore_nome") or "").strip()
        if nome:
            return s.assicura_fornitore(c, nome)
        v = (f.get("fornitore_id") or "").strip()
        return int(v) if v.isdigit() else None

    def _anteprima(c, *, dati, file_nome, ritorno, f, origine, esame=None, incluso=None, dati_json=None):
        """Pagina di controllo prima dell'import: cosa ho riconosciuto (con il fornitore proposto) e cosa carico."""
        fisso = int(f["fornitore_id"]) if (f.get("fornitore_id") or "").isdigit() else None
        prova = esame["prova"] if esame else ct.anteprima_dati(c, dati)
        ric = cr.riconoscimento(c, dati=dati, prova=prova, esame=esame, origine=origine, fornitore_fisso=fisso)
        return render_template("cataloghi_anteprima.html", dati=dati, prova=prova, esame=esame, ric=ric,
                               incluso=incluso, dati_json=dati_json, file_nome=file_nome, ritorno=ritorno,
                               fornitori=m.fornitori(c), TIPI=ct.TIPI_CATALOGO)

    def _ritorno(f) -> str:
        """Dove tornare dopo l'aggiunta (pagina dei cataloghi o scheda del fornitore): solo indirizzi interni."""
        r = f.get("ritorno") or ""
        return r if r.startswith("/") and not r.startswith("//") else url_for("cataloghi")

    def _contesto_aggiungi(c, fornitore_fisso=None) -> dict:
        """Per il riquadro "Aggiungi un catalogo" (pagina dei cataloghi e scheda del fornitore)."""
        caricati = {(r["nome"], r["versione"] or "") for r in c.execute("SELECT nome, versione FROM cataloghi")}
        return {"inclusi": [x for x in ct.dati_inclusi() if (x["nome"], x["versione"] or "") not in caricati],
                "fornitori": m.fornitori(c), "fornitore_fisso": fornitore_fisso}

    @app.route("/cataloghi", methods=["GET", "POST"])
    def cataloghi():
        c = db()
        f = request.form
        if request.method == "POST":
            azione = f.get("azione")
            ritorno = _ritorno(f)
            try:
                if azione == "aggiungi":         # si carica solo il file: chi e' lo riconosce il programma
                    file = request.files.get("file")
                    nome_file = (file.filename or "") if file else ""
                    if not nome_file and f.get("incluso"):
                        return _anteprima(c, dati=ct.dati_incluso(f["incluso"]), file_nome=f["incluso"],
                                          ritorno=ritorno, f=f, origine="incluso", incluso=f["incluso"])
                    if not nome_file:
                        raise ValueError("Scegli il file del catalogo (PDF o Excel).")
                    est = nome_file.lower().rsplit(".", 1)[-1]
                    if est == "xlsx":
                        dati = ct.leggi_excel(file.stream)
                        return _anteprima(c, dati=dati, file_nome=nome_file, ritorno=ritorno, f=f, origine="excel",
                                          dati_json=json.dumps(dati, ensure_ascii=False))
                    if est != "pdf":
                        raise ValueError("Il catalogo va caricato in PDF o nel modello Excel (.xlsx).")
                    impronta = cp.metti_in_arrivo(h.archivio, file.read())
                    esame = cp.esamina(c, h.archivio, impronta)
                    if esame["dati"]:
                        return _anteprima(c, dati=esame["dati"], file_nome=nome_file, ritorno=ritorno, f=f,
                                          origine="pdf", esame=esame)
                    fisso = int(f["fornitore_id"]) if (f.get("fornitore_id") or "").isdigit() else None
                    ric = cr.riconoscimento(c, esame=esame, origine="pdf", fornitore_fisso=fisso)
                    return render_template("cataloghi_pdf.html", esame=esame, ric=ric, file_nome=nome_file,
                                           ritorno=ritorno, TIPI=ct.TIPI_CATALOGO, fornitori=m.fornitori(c),
                                           scelta_catalogo={"candidato": ric["catalogo_esistente"], "cataloghi": c.execute(
                                               "SELECT id, nome, versione, marca FROM cataloghi "
                                               "ORDER BY attivo DESC, nome").fetchall()})
                if azione == "importa":          # conferma dell'anteprima (PDF riconosciuto, Excel o convertito)
                    fid = _fornitore(c, f)
                    marca = (f.get("marca") or "").strip() or None
                    if f.get("incluso"):
                        esito = ct.carica_incluso(c, f["incluso"], fid, marca=marca)
                    elif f.get("impronta"):
                        pdf = cp.file_in_arrivo(h.archivio, f["impronta"])
                        from .. import lettori_cataloghi as lc
                        testi = cp.testi(pdf)
                        info = lc.riconosci(testi)
                        dati = lc.leggi(info, testi)
                        if not dati:
                            raise ValueError("il PDF non è più riconosciuto: ricaricalo.")
                        esito = ct.importa_dati(c, dati, fornitore_id=fid, file_nome=f.get("file_nome"), marca=marca)
                        _allega(c, esito["catalogo_id"], pdf, f.get("file_nome"), info)
                    else:
                        esito = ct.importa_dati(c, json.loads(f["dati"]), fornitore_id=fid,
                                                file_nome=f.get("file_nome"), marca=marca)
                    flash(f"Catalogo {'aggiornato' if esito['aggiornato'] else 'caricato'}: {esito['schemi']} tipologie, "
                          f"{esito['righe']} righe di distinta, {esito['kit']} kit, {esito['articoli_nuovi']} articoli "
                          f"nuovi, {esito['prezzi']} prezzi."
                          + ("" if ct.fornitori_di(c, esito["catalogo_id"]) else
                             " Nessun fornitore collegato: aggiungilo con + fornitore, sotto il nome."), "ok")
                    return redirect(url_for("catalogo", cid=esito["catalogo_id"]))
                if azione == "allega":           # PDF non riconosciuto (o edizione nuova): prosegui
                    pdf = cp.file_in_arrivo(h.archivio, f["impronta"])
                    fid = _fornitore(c, f)
                    if f.get("catalogo_id"):
                        cid = int(f["catalogo_id"])
                        if fid:
                            ct.collega_fornitore(c, cid, fid)
                    else:
                        cid = ct.salva_catalogo(c, {"nome": f.get("nome"), "marca": f.get("marca"),
                                                    "anno": f.get("anno") or None, "versione": f.get("versione"),
                                                    "tipo": f.get("tipo"), "fornitore_id": fid})
                    from .. import lettori_cataloghi as lc
                    _allega(c, cid, pdf, f.get("file_nome"), lc.riconosci(cp.testi(pdf)))
                    return redirect(url_for("catalogo", cid=cid, scheda="articoli"))
                if azione == "unisci":           # stesso catalogo caricato piu' volte
                    copie = [int(x) for x in f.getlist("copia")]
                    tieni = int(f["tieni"])
                    if tieni not in copie or len(copie) < 2:
                        raise ValueError("scegli la copia da tenere.")
                    for x in copie:
                        if x != tieni:
                            ct.unisci_cataloghi(c, h.archivio, tieni, x)
                    cat = ct.catalogo(c, tieni)
                    n = len(ct.fornitori_di(c, tieni))
                    flash(f"{cat['nome']} ora è un catalogo solo, con {n} "
                          + ("fornitore." if n == 1 else "fornitori."), "ok")
                    return redirect(ritorno)
                if azione == "fermati":
                    cp.togli_da_arrivo(h.archivio, f.get("impronta", ""))
                    flash("Non ho salvato niente. Manda il PDF a Claude: prepara il lettore per questo formato "
                          "e poi lo ricarichi.", "ok")
                    return redirect(ritorno)
            except (ValueError, KeyError, cp.ErrorePdf) as e:
                flash(f"Non caricato: {e}", "errore")
            return redirect(ritorno)
        fid = int(request.args["fornitore"]) if request.args.get("fornitore", "").isdigit() else None
        return render_template("cataloghi.html", cataloghi=ct.elenco(c, fornitore_id=fid), fornitore_sel=fid,
                               doppioni=ct.doppioni(c), TIPI=ct.TIPI_CATALOGO, **_contesto_aggiungi(c))

    def _allega(c, cid, pdf, nome_file, info) -> None:
        """Allega il PDF confermato al catalogo e lo toglie da quelli in arrivo."""
        try:
            r = cp.carica(c, cid, pdf.read_bytes(), nome_file or pdf.name, h.archivio,
                          edizione=(info or {}).get("edizione"))
            flash(f"PDF allegato: {r['pagine']} pagine, {r['codici_noti'] + r['codici_nuovi']} codici trovati "
                  f"({r['codici_nuovi']} non ancora in Articoli).", "ok")
        except cp.ErrorePdf as e:
            flash(f"PDF non allegato: {e}", "avviso")
        cp.togli_da_arrivo(h.archivio, pdf.stem)

    @app.route("/cataloghi/modello.xlsx")
    def cataloghi_modello():
        import tempfile
        from pathlib import Path
        f = ct.scrivi_excel(None, Path(tempfile.mkdtemp()) / "modello_catalogo.xlsx")
        return h._scarica(f.read_bytes(), "modello_catalogo.xlsx")

    @app.route("/cataloghi/<int:cid>/excel")
    def catalogo_excel(cid):
        import tempfile
        from pathlib import Path
        c = db()
        cat = ct.catalogo(c, cid)
        if cat is None:
            abort(404)
        nome = "".join(ch if ch.isalnum() else "_" for ch in f"{cat['nome']}_{cat['versione'] or ''}").strip("_")
        f = ct.scrivi_excel(ct.esporta_dati(c, cid), Path(tempfile.mkdtemp()) / f"{nome}.xlsx")
        return h._scarica(f.read_bytes(), f.name)

    @app.route("/cataloghi/<int:cid>", methods=["GET", "POST"])
    def catalogo(cid):
        c = db()
        cat = ct.catalogo(c, cid)
        if cat is None:
            flash("Catalogo non trovato.", "errore")
            return redirect(url_for("cataloghi"))
        f = request.form
        if request.method == "POST":
            azione = f.get("azione", "")
            try:
                if azione == "dati":
                    ct.salva_catalogo(c, {"nome": f.get("nome"), "marca": f.get("marca"), "anno": f.get("anno") or None,
                                          "versione": f.get("versione"), "tipo": f.get("tipo"),
                                          "note": f.get("note")}, cid)
                    flash("Dati del catalogo salvati.", "ok")
                elif azione == "pdf":
                    file = request.files.get("file")
                    if not file or not (file.filename or "").lower().endswith(".pdf"):
                        raise ValueError("Scegli il file PDF.")
                    from .. import lettori_cataloghi as lc
                    impronta = cp.metti_in_arrivo(h.archivio, file.read())
                    pdf = cp.file_in_arrivo(h.archivio, impronta)
                    _allega(c, cid, pdf, file.filename, lc.riconosci(cp.testi(pdf)))
                elif azione == "pdf_togli":
                    cp.elimina_documento(c, h.archivio, int(f["documento_id"]))
                    flash("PDF tolto dal catalogo, con le immagini collegate.", "ok")
                elif azione == "fornitore_collega":
                    fid = _fornitore(c, f)
                    if not fid:
                        raise ValueError("Scegli o scrivi il fornitore.")
                    ct.collega_fornitore(c, cid, fid)
                    flash("Fornitore collegato al catalogo.", "ok")
                elif azione == "fornitore_scollega":
                    ct.scollega_fornitore(c, cid, int(f["fornitore_id"]))
                    flash("Fornitore scollegato: i suoi prezzi restano nello storico degli articoli.", "ok")
                elif azione == "codici":
                    scelti = [{"codice": k, "descrizione": f.get(f"descr_{k}"), "famiglia": f.get("famiglia")}
                              for k in f.getlist("codice")]
                    if not scelti:
                        raise ValueError("Spunta i codici da aggiungere.")
                    n = ct.importa_codici(c, cid, scelti)
                    flash(f"Aggiunti ad Articoli: {n['nuovi']} codici nuovi"
                          + (f", {n['gia_presenti']} c'erano già" if n["gia_presenti"] else "") + ".", "ok")
                elif azione in ("disattiva", "riattiva"):
                    ct.imposta_attivo(c, "cataloghi", cid, azione == "riattiva")
                    flash("Catalogo " + ("riattivato." if azione == "riattiva" else
                                         "disattivato: non si usa nei preventivi nuovi, quelli fatti restano. "
                                         "Ora lo puoi anche eliminare."), "ok")
                elif azione == "elimina":
                    an = ct.elimina_catalogo(c, h.archivio, cid, anche_articoli=f.get("anche_articoli") == "1")
                    parti = [f"Catalogo {an['nome']} eliminato"]
                    if an["fornitori"]:
                        parti.append("scollegato da " + ", ".join(fo["nome"] for fo in an["fornitori"]))
                    if f.get("anche_articoli") == "1":
                        for chiave, uno, tanti in (("eliminati", "articolo eliminato", "articoli eliminati"),
                                                   ("disattivati", "articolo disattivato", "articoli disattivati"),
                                                   ("restano", "articolo resta per altri cataloghi",
                                                    "articoli restano per altri cataloghi")):
                            if an[chiave]:
                                parti.append(f"{len(an[chiave])} {uno if len(an[chiave]) == 1 else tanti}")
                    else:
                        parti.append("gli articoli restano in Articoli")
                    flash(", ".join(parti) + ".", "ok")
                    return redirect(url_for("cataloghi"))
                elif azione == "serie":
                    sid = int(f["serie_id"])
                    valori = {k: h._num(f.get(k)) for k, _, _ in ct.PARAMETRI_SERIE}
                    valori.update({"angoli_stampati": 1 if f.get("angoli_stampati") else 0,
                                   "materiale": f.get("materiale") or "alluminio", "note": f.get("note") or None})
                    for k in ("aletta_mm", "tolleranza_anta_h", "tolleranza_anta_l_mono", "tolleranza_anta_l_multi",
                              "extra_fermavetro_45", "sfrido_guarnizioni_pct", "vetro_coperto_mm"):
                        valori[k] = valori[k] or 0       # colonne obbligatorie
                    ct.salva_parametri_serie(c, sid, valori)
                    if "asta_codice" in f:
                        ct.imposta_asta(c, sid, f.get("asta_codice"))
                    flash("Parametri della serie salvati.", "ok")
                elif azione in ("serie_disattiva", "serie_riattiva"):
                    ct.imposta_attivo(c, "serie", int(f["serie_id"]), azione == "serie_riattiva")
                elif azione == "prezzo_kg":
                    n = ct.imposta_prezzo_serie(c, int(f["serie_id"]), h._num(f.get("prezzo_kg")), f.get("valido_dal"),
                                                fornitore_id=int(f["fornitore_id"]) if f.get("fornitore_id") else None)
                    flash(f"Prezzo al kg registrato per {n} profili (fonte: listino).", "ok")
                elif azione == "varianti":
                    sid = int(f["serie_id"])
                    ids = f.getlist("v_id")
                    righe = [{"id": int(i), "tipo": f.get(f"v_tipo_{i}"), "codice": f.get(f"v_codice_{i}"),
                              "sp_min": f.get(f"v_min_{i}"), "sp_max": f.get(f"v_max_{i}"),
                              "nota": f.get(f"v_nota_{i}"), "elimina": f.get(f"v_del_{i}")} for i in ids]
                    righe.append({"tipo": f.get("vn_tipo"), "codice": f.get("vn_codice"), "sp_min": f.get("vn_min"),
                                  "sp_max": f.get("vn_max"), "nota": f.get("vn_nota")})
                    ct.salva_varianti(c, sid, righe)
                    flash("Fermavetri e guarnizioni salvati.", "ok")
                elif azione == "vetro":
                    ct.salva_vetro(c, {k: f.get(k) for k in ("codice", "composizione", "spessore_mm", "ug", "rw",
                                                             "kg_m2", "psi", "minimo_m2")} |
                                   {"fornitore_id": (ct.fornitori_di(c, cid) or [{"id": None}])[0]["id"]}, cid)
                    flash("Vetro salvato.", "ok")
                elif azione == "colore":
                    ct.salva_colore(c, {k: f.get(k) for k in ("codice", "nome", "sovrapprezzo_tipo", "valore")}, cid,
                                    int(f["colore_id"]) if f.get("colore_id") else None)
                    flash("Colore salvato.", "ok")
                elif azione in ("colore_disattiva", "colore_riattiva", "vetro_disattiva", "vetro_riattiva",
                                "kit_disattiva", "kit_riattiva", "tipologia_disattiva", "tipologia_riattiva"):
                    cosa, verbo = azione.split("_")
                    tab = {"colore": "colori", "vetro": "vetri", "kit": "kit", "tipologia": "schemi"}[cosa]
                    ct.imposta_attivo(c, tab, int(f["id"]), verbo == "riattiva")
            except (ValueError, KeyError, TypeError, cp.ErrorePdf) as e:
                flash(f"Non salvato: {e}", "errore")
            if f.get("ritorno"):         # azioni fatte dall'elenco dei cataloghi
                return redirect(_ritorno(f))
            return redirect(url_for("catalogo", cid=cid, scheda=f.get("scheda") or None)
                            + (f"#{f.get('ancora')}" if f.get("ancora") else ""))
        serie = []
        for se in ct.serie_di(c, cid):
            vv = ct.varianti(c, se["id"])
            serie.append({"s": se, "schemi": ct.schemi_di(c, se["id"]), "asta": ct.asta_serie(c, se["id"]),
                          "fermavetri": [v for v in vv if v["tipo"] == "fermavetro"],
                          "guarnizioni": [v for v in vv if v["tipo"] == "guarnizione_vetro"],
                          "immagini": cp.immagini(c, serie_id=se["id"])})
        vetri, kit = ct.vetri_di(c, cid), ct.kit_di(c, cid)
        documenti = cp.documenti(c, cid)
        # schede: si vedono solo quelle che servono a questo tipo di catalogo (o che hanno gia' qualcosa)
        schede = {"documento": "PDF del catalogo"}
        if serie or cat["tipo"] == "sistema":
            schede["serie"] = "Serie e tipologie"
        if kit or cat["tipo"] == "accessori":
            schede["kit"] = "Kit di ferramenta"
        if vetri or cat["tipo"] == "vetri":
            schede["vetri"] = "Vetri"
        schede.update({"articoli": "Articoli", "fornitori": "Prezzi dei fornitori", "dati": "Dati del catalogo"})
        scheda = request.args.get("scheda")
        if scheda not in schede:
            scheda = "serie" if serie else "kit" if kit else "vetri" if vetri else "documento"
        ctx = {}
        if scheda == "articoli":
            ctx["codici"] = cp.codici_trovati(c, cid) if documenti else {"noti": [], "nuovi": []}
            ctx["usati"] = ct.articoli_usati(c, cid)
            ctx["FAMIGLIE"] = ct.FAMIGLIE_CODICI
        if scheda == "documento":
            ctx["trovate"] = cp.cerca(c, cid, request.args.get("q", ""))
            ctx["immagini_cat"] = cp.immagini(c, catalogo_id=cid)
        return render_template("catalogo.html", cat=cat, serie=serie, vetri=vetri, scheda=scheda, schede=schede,
                               colori=ct.colori_di(c, cid),
                               kit=[(k, ct.righe_kit(c, k["id"]), cp.immagini(c, kit_id=k["id"])) for k in kit],
                               documenti=documenti, forn_cat=ct.fornitori_di(c, cid),
                               prezzi_forn=ct.prezzi_dei_fornitori(c, cid) if scheda == "fornitori" else {},
                               n_articoli=len(ct.articoli_del_catalogo(c, cid)) if scheda == "fornitori" else 0,
                               da_eliminare=None if cat["attivo"] else ct.anteprima_elimina_catalogo(c, cid),
                               fornitori=m.fornitori(c), TIPI=ct.TIPI_CATALOGO, PARAMETRI=ct.PARAMETRI_SERIE,
                               MATERIALI=ct.MATERIALI, VARIANTI=ct.VARIANTI, SOVRAPPREZZI=ct.SOVRAPPREZZI,
                               FERRAMENTE=ct.FERRAMENTE, APERTURE=ct.APERTURE, PRODOTTI=ct.PRODOTTI, **ctx,
                               profili=c.execute("SELECT codice, descrizione FROM articoli WHERE attivo = 1 AND "
                                                 "famiglia IN ('profilo', 'guarnizione') ORDER BY codice").fetchall())

    # ------------------------------------------------------------ PDF del catalogo
    def _doc(c, did):
        doc = cp.documento(c, did)
        if doc is None:
            abort(404)
        return doc

    @app.route("/cataloghi/pdf/<int:did>", methods=["GET", "POST"])
    def catalogo_pdf(did):
        """Sfoglia il PDF del catalogo e collega pagine o riquadri a serie, tipologie, kit e articoli."""
        c = db()
        doc = _doc(c, did)
        cid = doc["catalogo_id"]
        try:
            n = min(max(1, int(request.values.get("p") or 1)), doc["pagine"])
        except ValueError:
            n = 1
        f = request.form
        if request.method == "POST":
            try:
                if f.get("azione") == "scollega":
                    cp.scollega(c, h.archivio, int(f["immagine_id"]))
                    flash("Immagine tolta.", "ok")
                else:
                    tipo, _, rid = (f.get("voce") or "").partition(":")
                    if f.get("codice_articolo", "").strip():
                        tipo, rid = "articolo", str(ct._id_articolo(c, f["codice_articolo"]))
                    if tipo not in ("serie", "schema", "kit", "articolo") or not rid.isdigit():
                        raise ValueError("scegli a cosa collegare la pagina.")
                    box = None
                    if f.get("x0") and f.get("x1"):
                        box = tuple(float(f[k]) for k in ("x0", "y0", "x1", "y1"))
                    cp.collega(c, h.archivio, did, n, riquadro=box, descrizione=f.get("descrizione"),
                               **{f"{tipo}_id": int(rid)})
                    flash("Collegata: la trovi anche nella voce scelta.", "ok")
            except (ValueError, KeyError, cp.ErrorePdf) as e:
                flash(f"Non collegata: {e}", "errore")
            return redirect(url_for("catalogo_pdf", did=did, p=n))
        pag = cp.pagina(c, did, n)
        codici = json.loads(pag["codici"] or "[]") if pag else []
        noti = {r["codice"]: r for r in c.execute(
            f"SELECT id, codice, descrizione FROM articoli WHERE codice IN ({','.join('?' * len(codici))})",
            codici)} if codici else {}
        voci = {"serie": [], "schema": [], "kit": []}
        for se in ct.serie_di(c, cid):
            voci["serie"].append((f"serie:{se['id']}", f"Serie {se['nome']}"))
            for sc in ct.schemi_di(c, se["id"]):
                voci["schema"].append((f"schema:{sc['id']}", f"{se['nome']} · {sc['nome']}"))
        for k in ct.kit_di(c, cid):
            voci["kit"].append((f"kit:{k['id']}", k["nome"]))
        return render_template("catalogo_pdf.html", doc=doc, cat=ct.catalogo(c, cid), n=n, pag=pag,
                               codici=codici, noti=noti, voci=voci, immagini=cp.immagini(c, documento_id=did, pagina_n=n),
                               trovate=cp.cerca(c, cid, request.args.get("q", "")), q=request.args.get("q", ""),
                               altri=cp.documenti(c, cid))

    @app.route("/cataloghi/pdf/<int:did>/pagina/<int:n>.png")
    def catalogo_pdf_pagina(did, n):
        c = db()
        try:
            f = cp.immagine_pagina(h.archivio, _doc(c, did), n, int(request.args.get("dpi") or cp.DPI_PAGINA))
        except (cp.ErrorePdf, ValueError):
            abort(404)
        return send_file(f, mimetype="image/png", max_age=86400)

    @app.route("/cataloghi/pdf/<int:did>/file")
    def catalogo_pdf_file(did):
        c = db()
        doc = _doc(c, did)
        try:
            f = cp._file_pdf(h.archivio, doc)
        except cp.ErrorePdf as e:
            flash(f"PDF non disponibile: {e}", "avviso")
            return redirect(url_for("catalogo", cid=doc["catalogo_id"], scheda="documento"))
        return send_file(f, mimetype="application/pdf", download_name=doc["nome_file"],
                         as_attachment=bool(request.args.get("scarica")))

    @app.route("/cataloghi/immagine/<int:iid>.png")
    def catalogo_immagine(iid):
        c = db()
        r = c.execute("SELECT i.*, d.id AS did FROM immagini_catalogo i JOIN documenti_catalogo d "
                      "ON d.id = i.documento_id WHERE i.id = ?", (iid,)).fetchone()
        if r is None:
            abort(404)
        if r["file"] and (h.archivio / r["file"]).exists():
            return send_file(h.archivio / r["file"], mimetype="image/png", max_age=86400)
        return redirect(url_for("catalogo_pdf_pagina", did=r["did"], n=r["pagina"]))

    @app.route("/cataloghi/tipologia/<int:sid>", methods=["GET", "POST"])
    def catalogo_tipologia(sid):
        c = db()
        sc = ct.schema(c, sid)
        if sc is None:
            flash("Tipologia non trovata.", "errore")
            return redirect(url_for("cataloghi"))
        se = ct.serie(c, sc["serie_id"])
        f = request.form
        if request.method == "POST":
            azione = f.get("azione", "salva")
            try:
                if azione in ("salva", "aggiungi", "conferma"):
                    righe = []
                    for i in f.getlist("r_id"):
                        righe.append({
                            "id": int(i), "ordine": len(righe), "tipo": f.get(f"r_tipo_{i}"),
                            "gruppo": f.get(f"r_gruppo_{i}"), "direzione": f.get(f"r_dir_{i}"),
                            "descrizione": f.get(f"r_desc_{i}"),
                            "articolo_id": ct._id_articolo(c, f.get(f"r_codice_{i}"), obbligatorio=False),
                            "variante": f.get(f"r_var_{i}"), "pezzi": f.get(f"r_pezzi_{i}"),
                            "misura": f.get(f"r_misura_{i}"), "misura2": f.get(f"r_misura2_{i}"),
                            "angolo": int(f[f"r_angolo_{i}"]) if f.get(f"r_angolo_{i}", "").isdigit() else None,
                            "parte": f.get(f"r_parte_{i}"), "condizione": f.get(f"r_cond_{i}"),
                            "da_verificare": f.get(f"r_ver_{i}"), "nota": f.get(f"r_nota_{i}"),
                            "elimina": f.get(f"r_del_{i}")})
                    if azione == "aggiungi":
                        righe.append({"tipo": f.get("n_tipo") or "profilo", "gruppo": f.get("n_gruppo") or "altro",
                                      "descrizione": f.get("n_desc") or "Nuova riga", "pezzi": f.get("n_pezzi") or "1",
                                      "misura": f.get("n_misura") or None, "ordine": len(righe),
                                      "articolo_id": ct._id_articolo(c, f.get("n_codice"), obbligatorio=False)})
                    ct.salva_righe_schema(c, sid, righe)
                    errori = ct.controlla_schema(c, sid)
                    if azione == "conferma":
                        if [e for e in errori if "manca la misura" not in e]:
                            raise ValueError("prima correggi: " + "; ".join(errori[:3]))
                        ct.conferma_schema(c, sid)
                        flash("Tipologia confermata sul catalogo: i ⚠ sono tolti.", "ok")
                    else:
                        flash("Distinta salvata." + (f" Da sistemare: {'; '.join(errori[:3])}" if errori else ""),
                              "avviso" if errori else "ok")
                elif azione in ("disattiva", "riattiva"):
                    ct.imposta_attivo(c, "schemi", sid, azione == "riattiva")
            except (ValueError, KeyError) as e:
                flash(f"Non salvato: {e}", "errore")
            return redirect(url_for("catalogo_tipologia", sid=sid))
        # prova del calcolo con misure d'esempio
        prova, errore_prova = None, None
        L = h._num(request.args.get("L"), 1000)
        H = h._num(request.args.get("H"), 1400 if sc["prodotto"] != "portafinestra" else 2200)
        try:
            prova = cf.calcola(c, {"schema_id": sid, "larghezza_mm": L, "altezza_mm": H})
        except ValueError as e:
            errore_prova = str(e)
        return render_template("catalogo_tipologia.html", sc=sc, se=se, righe=ct.righe(c, sid),
                               immagini=cp.immagini(c, schema_id=sid) + cp.immagini(c, serie_id=se["id"]),
                               errori=ct.controlla_schema(c, sid), variabili=ct.variabili_schema(sc),
                               prova=prova, errore_prova=errore_prova, L=L, H=H,
                               TIPI_RIGA=ct.TIPI_RIGA, GRUPPI_RIGA=ct.GRUPPI_RIGA, VARIANTI=ct.VARIANTI,
                               CONDIZIONI=ct.CONDIZIONI, APERTURE=ct.APERTURE, FERRAMENTE=ct.FERRAMENTE,
                               VARIABILI_BASE=ct.VARIABILI_BASE,
                               articoli=c.execute("SELECT codice, descrizione FROM articoli WHERE attivo = 1 "
                                                  "ORDER BY codice").fetchall())

    @app.route("/impostazioni/configuratore", methods=["POST"])
    def impostazioni_configuratore():
        try:
            cf.salva_impostazioni(db(), {k: request.form.get(k) for k, *_ in cf.IMPOSTAZIONI})
            flash("Impostazioni del configuratore salvate. I preventivi già fatti cambiano solo se li ricalcoli.", "ok")
        except ValueError as e:
            flash(f"Non salvato: {e}", "errore")
        return redirect(url_for("strumenti", sezione="configuratore"))

    @app.route("/impostazioni/configuratore/predefiniti", methods=["POST"])
    def impostazioni_predefiniti():
        dati = {k: request.form.get(k) for k, *_ in cf.PREDEFINITI}
        dati["posa"] = "1" if request.form.get("posa") else "0"
        try:
            cf.salva_predefiniti(db(), dati)
            flash("Valori predefiniti salvati: valgono per i serramenti nuovi, in ognuno puoi cambiarli.", "ok")
        except ValueError as e:
            flash(f"Non salvato: {e}", "errore")
        return redirect(url_for("strumenti", sezione="configuratore"))
