"""Cataloghi dei fornitori: elenco, caricamento (Excel o dati inclusi), serie, tipologie, vetri e colori."""
from __future__ import annotations

import json

from flask import flash, redirect, render_template, request, url_for

from .. import cataloghi as ct
from .. import configuratore as cf
from .. import materiali as m
from .. import servizi as s


def registra(app, h):
    db = h.db

    def _fornitore(c, f) -> int | None:
        """Fornitore scelto dall'elenco o scritto (se non c'e' si crea)."""
        if f.get("fornitore_id"):
            return int(f["fornitore_id"])
        nome = (f.get("fornitore_nome") or "").strip()
        return s.assicura_fornitore(c, nome) if nome else None

    @app.route("/cataloghi", methods=["GET", "POST"])
    def cataloghi():
        c = db()
        f = request.form
        if request.method == "POST":
            azione = f.get("azione")
            try:
                if azione == "nuovo":
                    cid = ct.salva_catalogo(c, {"nome": f.get("nome"), "anno": f.get("anno") or None,
                                                "versione": f.get("versione"), "tipo": f.get("tipo"),
                                                "fornitore_id": _fornitore(c, f)})
                    flash("Catalogo creato: aggiungi serie e tipologie con il modello Excel.", "ok")
                    return redirect(url_for("catalogo", cid=cid))
                if azione == "incluso":
                    fid = _fornitore(c, f)
                    if not fid:
                        raise ValueError("Scegli o scrivi il fornitore del catalogo.")
                    esito = ct.carica_incluso(c, f["file"], fid)
                    flash(f"Catalogo {'aggiornato' if esito['aggiornato'] else 'caricato'}: {esito['schemi']} tipologie, "
                          f"{esito['articoli_nuovi']} articoli nuovi, {esito['articoli_collegati']} già presenti.", "ok")
                    return redirect(url_for("catalogo", cid=esito["catalogo_id"]))
                if azione == "anteprima":
                    file = request.files.get("file")
                    if not file or not file.filename:
                        raise ValueError("Scegli il file Excel del catalogo.")
                    if not file.filename.lower().endswith(".xlsx"):
                        raise ValueError("Serve un file .xlsx (il modello scaricato da qui).")
                    dati = ct.leggi_excel(file.stream)
                    fid = _fornitore(c, f)
                    prova = ct.anteprima_dati(c, {**dati, "fornitore_id": fid})
                    return render_template("cataloghi_anteprima.html", dati=dati, prova=prova, fornitore_id=fid,
                                           file_nome=file.filename,
                                           fornitore=c.execute("SELECT nome FROM fornitori WHERE id = ?",
                                                               (fid,)).fetchone() if fid else None,
                                           dati_json=json.dumps(dati, ensure_ascii=False))
                if azione == "importa":
                    dati = json.loads(f["dati"])
                    esito = ct.importa_dati(c, dati, fornitore_id=int(f["fornitore_id"]) if f.get("fornitore_id")
                                            else None, file_nome=f.get("file_nome"))
                    flash(f"Catalogo {'aggiornato' if esito['aggiornato'] else 'caricato'}: {esito['schemi']} tipologie, "
                          f"{esito['righe']} righe di distinta, {esito['articoli_nuovi']} articoli nuovi, "
                          f"{esito['prezzi']} prezzi.", "ok")
                    return redirect(url_for("catalogo", cid=esito["catalogo_id"]))
            except (ValueError, KeyError) as e:
                flash(f"Non caricato: {e}", "errore")
            return redirect(url_for("cataloghi"))
        fid = int(request.args["fornitore"]) if request.args.get("fornitore", "").isdigit() else None
        return render_template("cataloghi.html", cataloghi=ct.elenco(c, fornitore_id=fid), fornitore_sel=fid,
                               fornitori=m.fornitori(c), inclusi=ct.dati_inclusi(), TIPI=ct.TIPI_CATALOGO)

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
                    ct.salva_catalogo(c, {"nome": f.get("nome"), "anno": f.get("anno") or None,
                                          "versione": f.get("versione"), "tipo": f.get("tipo"),
                                          "fornitore_id": _fornitore(c, f), "note": f.get("note")}, cid)
                    flash("Dati del catalogo salvati.", "ok")
                elif azione in ("disattiva", "riattiva"):
                    ct.imposta_attivo(c, "cataloghi", cid, azione == "riattiva")
                    flash("Catalogo " + ("riattivato." if azione == "riattiva" else
                                         "disattivato: non si usa nei preventivi nuovi, quelli fatti restano."), "ok")
                elif azione == "serie":
                    sid = int(f["serie_id"])
                    valori = {k: h._num(f.get(k)) for k, _, _ in ct.PARAMETRI_SERIE}
                    valori.update({"angoli_stampati": 1 if f.get("angoli_stampati") else 0,
                                   "materiale": f.get("materiale") or "alluminio", "note": f.get("note") or None})
                    for k in ("aletta_mm", "tolleranza_anta_h", "tolleranza_anta_l_mono", "tolleranza_anta_l_multi",
                              "extra_fermavetro_45", "sfrido_guarnizioni_pct", "vetro_coperto_mm"):
                        valori[k] = valori[k] or 0       # colonne obbligatorie
                    ct.salva_parametri_serie(c, sid, valori)
                    flash("Parametri della serie salvati.", "ok")
                elif azione in ("serie_disattiva", "serie_riattiva"):
                    ct.imposta_attivo(c, "serie", int(f["serie_id"]), azione == "serie_riattiva")
                elif azione == "prezzo_kg":
                    n = ct.imposta_prezzo_serie(c, int(f["serie_id"]), h._num(f.get("prezzo_kg")), f.get("valido_dal"))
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
                                   {"fornitore_id": cat["fornitore_id"]}, cid)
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
            except (ValueError, KeyError, TypeError) as e:
                flash(f"Non salvato: {e}", "errore")
            return redirect(url_for("catalogo", cid=cid) + (f"#{f.get('ancora')}" if f.get("ancora") else ""))
        serie = []
        for se in ct.serie_di(c, cid):
            serie.append({"s": se, "schemi": ct.schemi_di(c, se["id"]), "varianti": ct.varianti(c, se["id"])})
        return render_template("catalogo.html", cat=cat, serie=serie, vetri=ct.vetri_di(c, cid),
                               colori=ct.colori_di(c, cid), kit=[(k, ct.righe_kit(c, k["id"])) for k in ct.kit_di(c, cid)],
                               fornitori=m.fornitori(c), TIPI=ct.TIPI_CATALOGO, PARAMETRI=ct.PARAMETRI_SERIE,
                               MATERIALI=ct.MATERIALI, VARIANTI=ct.VARIANTI, SOVRAPPREZZI=ct.SOVRAPPREZZI,
                               FERRAMENTE=ct.FERRAMENTE, APERTURE=ct.APERTURE, PRODOTTI=ct.PRODOTTI,
                               profili=c.execute("SELECT codice, descrizione FROM articoli WHERE attivo = 1 AND "
                                                 "famiglia IN ('profilo', 'guarnizione') ORDER BY codice").fetchall())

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
