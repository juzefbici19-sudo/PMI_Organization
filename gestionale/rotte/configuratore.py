"""Serramenti nel preventivo: editor della posizione con anteprima, lista di taglio, ordini e spezzoni."""
from __future__ import annotations

from datetime import datetime

from flask import flash, jsonify, redirect, render_template, request, url_for

from .. import catalogo_pdf as cp
from .. import cataloghi as ct
from .. import configuratore as cf
from .. import storico as st
from .. import disegno as dg
from .. import formule as fo
from .. import materiali as m
from .. import preventivi as pv

SCHEDA = [("materiale", "Materiale"), ("marca", "Marca e serie"), ("vetro", "Vetro"), ("colore_int", "Colore interno"),
          ("colore_est", "Colore esterno"), ("ug", "Ug (W/m²K)"), ("uw", "Uw (W/m²K)"), ("rw", "Rw (dB)"),
          ("peso", "Peso (kg)"), ("note", "Altre caratteristiche")]


def _int(v):
    v = (v or "").strip() if isinstance(v, str) else v
    return int(v) if v not in (None, "") and str(v).isdigit() else None


def dati_dal_form(f) -> dict:
    """I campi della posizione dal form dell'editor (anche per l'anteprima)."""
    num = lambda k: fo.numero(f.get(k)) if (f.get(k) or "").strip() else None   # noqa: E731
    dati = {"nome": (f.get("nome") or "").strip() or None, "quantita": _int(f.get("quantita")) or 1,
            "modalita": f.get("modalita") or "produzione", "schema_id": _int(f.get("schema_id")),
            "larghezza_mm": num("larghezza_mm"), "altezza_mm": num("altezza_mm"),
            "tipo_misura": f.get("tipo_misura") or "luce", "vetro_id": _int(f.get("vetro_id")),
            "sistema_ferramenta": (f.get("sistema_ferramenta") or "").strip() or None,
            "fermavetro_id": _int(f.get("fermavetro_id")), "colore_int_id": _int(f.get("colore_int_id")),
            "colore_est_id": _int(f.get("colore_est_id")), "posa": 1 if f.get("posa") else 0,
            "ricarico_pct": num("ricarico_pct"), "prezzo_manuale": num("prezzo_manuale"),
            "ore_produzione": num("ore_produzione"), "ore_posa": num("ore_posa"),
            "fornitore_id": _int(f.get("fornitore_id")), "codice_fornitore": (f.get("codice_fornitore") or "").strip() or None,
            "descrizione": (f.get("descrizione") or "").strip() or None, "prezzo_acquisto": num("prezzo_acquisto"),
            "note": (f.get("note") or "").strip() or None}
    dati["variabili"] = {k[4:]: fo.numero(v) for k, v in f.items() if k.startswith("var_") and (v or "").strip()}
    n = _int(f.get("n_ante")) or 0
    dati["ante"] = [{"apertura": f.get(f"ap_{i}") or "anta", "cerniere": f.get(f"ce_{i}") or "sx"} for i in range(n)]
    dati["scheda"] = {k: (f.get(f"sch_{k}") or "").strip() for k, _ in SCHEDA if (f.get(f"sch_{k}") or "").strip()}
    extra = []
    for i in range(_int(f.get("n_acc")) or 0):
        d = (f.get(f"acc_desc_{i}") or "").strip()
        if d and not f.get(f"acc_del_{i}"):
            extra.append({"descrizione": d, "quantita": fo.numero(f.get(f"acc_q_{i}")) or 1,
                          "costo": fo.numero(f.get(f"acc_costo_{i}")) or 0})
    dati["accessori"] = extra
    # correzioni a mano della distinta: solo i valori cambiati rispetto al calcolo
    modifiche = {}
    for rid in f.getlist("d_id"):
        voce = {}
        if f.get(f"d_reset_{rid}"):
            continue
        for campo in ("pezzi", "misura", "misura2"):
            nuovo, prima = (f.get(f"d_{campo}_{rid}") or "").strip(), (f.get(f"d_{campo}_orig_{rid}") or "").strip()
            if nuovo and fo.numero(nuovo) != fo.numero(prima):
                voce[campo] = fo.numero(nuovo)
            elif f.get(f"d_{campo}_mano_{rid}") and nuovo:
                voce[campo] = fo.numero(nuovo)          # gia' corretto prima: resta
        if voce:
            modifiche[rid] = voce
    prezzi = {}
    for aid in f.getlist("prz_id"):
        v = (f.get(f"prz_{aid}") or "").strip()
        if v:
            prezzi[aid] = fo.numero(v)
    if prezzi:
        modifiche["prezzi"] = prezzi
    dati["modifiche"] = modifiche
    return dati


def registra(app, h):
    db = h.db

    def _contesto(c, p, pos=None, calc=None, dati=None):
        schemi = []
        for se in ct.serie_attive(c):
            for sc in ct.schemi_di(c, se["id"], solo_attivi=True):
                schemi.append({"id": sc["id"], "nome": sc["nome"], "serie_id": se["id"], "serie": se["nome"],
                               "ferramenta": sc["ferramenta"] or "", "n_ante": sc["n_ante"], "prodotto": sc["prodotto"],
                               "verificato": sc["verificato"], "variabili": ct.variabili_schema(sc),
                               "immagini": [url_for("catalogo_immagine", iid=i["id"])
                                            for i in cp.immagini(c, schema_id=sc["id"])][:4]})
        fermavetri = {}
        for se in ct.serie_attive(c):
            fermavetri[se["id"]] = [{"id": v["articolo_id"], "codice": v["codice"],
                                     "sp": f"{v['sp_min']:g}–{v['sp_max']:g} mm" if v["sp_min"] is not None else ""}
                                    for v in ct.varianti(c, se["id"]) if v["tipo"] == "fermavetro"]
        return dict(p=p, pos=pos, calc=calc, dati=dati or {}, SCHEMI=schemi, SERIE=ct.serie_attive(c),
                    annullabile=st.da_annullare(c, p["id"]),
                    FERMAVETRI=fermavetri, VETRI=ct.vetri_attivi(c), COLORI=ct.colori(c), FERRAMENTE=ct.FERRAMENTE,
                    APERTURE=cf.APERTURE_ANTA, CERNIERE=cf.CERNIERE, MISURE=cf.MISURE, MODALITA=cf.MODALITA,
                    SCHEDA=SCHEDA, FONTI=cf.FONTI, fornitori=m.fornitori(c), imp=cf.impostazioni(c),
                    SISTEMI={k: ct.sistemi_ferramenta(c, k) for k in ct.FERRAMENTE},
                    SISTEMA_PRED={k: cf.sistema_predefinito(c, k) for k in ct.FERRAMENTE},
                    svg=dg.svg(calc) if calc else "")

    def _dati_riga(r) -> dict:
        d = dict(r)
        for k in ("variabili", "ante", "scheda", "accessori", "modifiche"):
            d[k] = cf._json(d.get(k), [] if k in ("ante", "accessori") else {})
        return d

    @app.route("/preventivi/<int:pid>/serramento/nuovo", methods=["GET", "POST"])
    def posizione_nuova(pid):
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            return redirect(url_for("preventivi"))
        if request.method == "POST":
            dati = dati_dal_form(request.form)
            try:
                da = st.ultimo_evento(c)
                pos_id = cf.salva(c, pid, dati)
                st.registra_operazione(c, pid, f"Aggiunto {cf.posizione(c, pos_id)['nome']}", da)
            except ValueError as e:
                flash(f"Non salvato: {e}", "errore")
                return render_template("posizione.html", **_contesto(c, p, dati=dati))
            flash("Serramento aggiunto al preventivo.", "ok")
            return redirect(url_for("posizione", pid=pid, pos_id=pos_id))
        modalita = request.args.get("modalita", "produzione")
        dati = cf.posizione_nuova(c)            # i valori predefiniti (Impostazioni > Configuratore)
        dati["modalita"] = modalita if modalita in cf.MODALITA else "produzione"
        return render_template("posizione.html", **_contesto(c, p, dati=dati))

    @app.route("/preventivi/<int:pid>/serramento/<int:pos_id>", methods=["GET", "POST"])
    def posizione(pid, pos_id):
        c = db()
        p = pv.preventivo(c, pid)
        r = cf.posizione(c, pos_id)
        if p is None or r is None or r["preventivo_id"] != pid:
            flash("Serramento non trovato.", "errore")
            return redirect(url_for("preventivo", pid=pid) if p else url_for("preventivi"))
        if request.method == "POST":
            azione = request.form.get("azione", "salva")
            nome = r["nome"] or "serramento"
            try:
                if azione == "salva":
                    with st.operazione(c, pid, f"Modificato {nome}", chiave=f"pos:{pos_id}"):
                        cf.salva(c, pid, dati_dal_form(request.form), pos_id)
                    flash("Serramento salvato e ricalcolato.", "ok")
                elif azione == "ricalcola":
                    with st.operazione(c, pid, f"Ricalcolato {nome}"):
                        cf.ricalcola(c, pos_id)
                    flash("Ricalcolato con i prezzi e il catalogo di oggi.", "ok")
                elif azione == "duplica":
                    with st.operazione(c, pid, f"Copiato {nome}"):
                        nid = cf.duplica_posizione(c, pid, pos_id)
                    flash("Serramento copiato.", "ok")
                    return redirect(url_for("posizione", pid=pid, pos_id=nid))
                elif azione == "elimina":
                    with st.operazione(c, pid, f"Tolto {nome}"):
                        cf.elimina(c, pid, pos_id)
                    flash(f"{nome} tolto dal preventivo. Se è stato un errore, premi Annulla.", "ok")
                    return redirect(url_for("preventivo", pid=pid) + "#serramenti")
            except ValueError as e:
                flash(f"Non salvato: {e}", "errore")
                return render_template("posizione.html", **_contesto(c, p, r, cf.calcolo_salvato(r),
                                                                      dati_dal_form(request.form)))
            return redirect(url_for("posizione", pid=pid, pos_id=pos_id))
        return render_template("posizione.html", **_contesto(c, p, r, cf.calcolo_salvato(r), _dati_riga(r)))

    @app.route("/preventivi/<int:pid>/serramento/<int:pos_id>/autosalva", methods=["POST"])
    def posizione_autosalva(pid, pos_id):
        """Salvataggio automatico mentre si compila un serramento gia' nel preventivo: se il calcolo
        non va (es. misure a meta') non salva e lo dice. Le modifiche ravvicinate sono un solo passo di annulla."""
        c = db()
        r = cf.posizione(c, pos_id)
        if r is None or r["preventivo_id"] != pid:
            return jsonify({"errore": "Serramento non trovato."}), 404
        try:
            with st.operazione(c, pid, f"Modificato {r['nome'] or 'serramento'}", chiave=f"pos:{pos_id}"):
                cf.salva(c, pid, dati_dal_form(request.form), pos_id)
        except ValueError as e:
            return jsonify({"errore": str(e)})
        p = pv.preventivo(c, pid)
        r = cf.posizione(c, pos_id)
        ctx = _contesto(c, p, r, cf.calcolo_salvato(r), _dati_riga(r))
        op = ctx["annullabile"]
        return jsonify({"ok": True, "ora": datetime.now().strftime("%H:%M:%S"),
                        "sotto": render_template("_posizione_sotto.html", **ctx),
                        "annulla": op["descrizione"] if op else None})

    @app.route("/preventivi/<int:pid>/serramento/anteprima", methods=["POST"])
    def posizione_anteprima(pid):
        """Calcolo al volo mentre si compila: disegno, prezzo e avvisi (non salva)."""
        c = db()
        p = pv.preventivo(c, pid)
        if p is None:
            return jsonify({"errore": "Preventivo non trovato."}), 404
        try:
            calc = cf.calcola(c, dati_dal_form(request.form), zona=p["zona_climatica"])
        except ValueError as e:
            return jsonify({"errore": str(e)})
        return jsonify({"svg": dg.svg(calc), "prezzo": calc["prezzo"], "costo": calc["costo"],
                        "uw": calc.get("uw"), "peso": calc.get("peso"), "peso_anta": calc.get("peso_anta"),
                        "superficie": calc.get("superficie_m2"), "avvisi": calc["avvisi"],
                        "controlli": calc["controlli"], "L": calc.get("L"), "H": calc.get("H")})

    @app.route("/preventivi/<int:pid>/serramenti", methods=["POST"])
    def posizioni_azioni(pid):
        c = db()
        f = request.form
        azione = f.get("azione", "")
        if azione == "ricalcola":
            with st.operazione(c, pid, "Ricalcolati tutti i serramenti"):
                errori = cf.ricalcola_preventivo(c, pid)
            flash("Serramenti ricalcolati con i prezzi e il catalogo di oggi." if not errori else
                  "Non ricalcolati: " + "; ".join(errori), "ok" if not errori else "errore")
        elif azione in ("su", "giu"):
            with st.operazione(c, pid, "Cambiato l'ordine dei serramenti", chiave="ordine"):
                cf.sposta(c, pid, int(request.values["pos_id"]), -1 if azione == "su" else 1)
        elif azione == "massa":
            ids = [int(x) for x in f.getlist("sel") if x.isdigit()]
            cambi = {}
            for k in ("vetro_id", "colore_int_id", "colore_est_id"):
                if f.get(f"m_{k}"):
                    cambi[k] = _int(f[f"m_{k}"])
            if f.get("m_sistema_ferramenta"):
                cambi["sistema_ferramenta"] = None if f["m_sistema_ferramenta"] == "-" else f["m_sistema_ferramenta"]
            if f.get("m_posa") in ("0", "1"):
                cambi["posa"] = int(f["m_posa"])
            if (f.get("m_ricarico_pct") or "").strip():
                cambi["ricarico_pct"] = fo.numero(f["m_ricarico_pct"])
            try:
                with st.operazione(c, pid, f"Modificati {len(ids)} serramenti insieme"):
                    esito = cf.modifica_massa(c, pid, ids, cambi)
                msg = f"Cambiati {esito['cambiati']} serramenti e ricalcolati."
                if esito["invariati"]:
                    msg += f" Già così o non adatti: {', '.join(esito['invariati'])}."
                flash(msg, "ok")
            except ValueError as e:
                flash(f"Non salvato: {e}", "errore")
        return redirect(url_for("preventivo", pid=pid) + "#serramenti")

    def _preventivi_da(pid):
        """La lista di taglio e gli ordini si fanno sul preventivo o, se ha una commessa, su tutti i suoi
        preventivi accettati (piu' questo)."""
        c = db()
        p = pv.preventivo(c, pid)
        ids = [pid]
        if p["commessa_id"] and request.args.get("commessa") == "1":
            ids = [r[0] for r in c.execute("SELECT id FROM preventivi WHERE commessa_id = ? AND "
                                           "(stato = 'accettato' OR id = ?)", (p["commessa_id"], pid))]
        return c, p, ids

    @app.route("/preventivi/<int:pid>/taglio", methods=["GET", "POST"])
    def preventivo_taglio(pid):
        c, p, ids = _preventivi_da(pid)
        if request.method == "POST":
            mag = c.execute("SELECT id FROM magazzini ORDER BY id LIMIT 1").fetchone()
            esito = cf.registra_taglio(c, ids, commessa_id=p["commessa_id"], magazzino_id=mag["id"] if mag else None)
            flash(f"Taglio registrato: {esito['spezzoni_usati']} spezzoni usati, {esito['spezzoni_nuovi']} avanzi "
                  "messi in magazzino.", "ok")
            return redirect(url_for("magazzino_spezzoni"))
        return render_template("preventivo_taglio.html", p=p, lista=cf.lista_taglio(c, ids), DITTA=h._ditta(c),
                               n_preventivi=len(ids))

    @app.route("/preventivi/<int:pid>/vetri")
    def preventivo_vetri(pid):
        c, p, ids = _preventivi_da(pid)
        return render_template("preventivo_ordini.html", p=p, vetri=cf.ordine_vetri(c, ids), rivendita=None,
                               DITTA=h._ditta(c))

    @app.route("/preventivi/<int:pid>/rivendita")
    def preventivo_rivendita(pid):
        c, p, ids = _preventivi_da(pid)
        return render_template("preventivo_ordini.html", p=p, vetri=None, rivendita=cf.ordini_rivendita(c, ids),
                               DITTA=h._ditta(c))

    @app.route("/magazzino/spezzoni", methods=["GET", "POST"])
    def magazzino_spezzoni():
        c = db()
        if request.method == "POST" and request.form.get("scarta"):
            cf.scarta_spezzone(c, int(request.form["scarta"]))
            flash("Spezzone tolto (scartato).", "ok")
            return redirect(url_for("magazzino_spezzoni"))
        return render_template("spezzoni.html", spezzoni=cf.spezzoni_disponibili(c),
                               minimo=cf.impostazione(c, "conf_sfrido_min_mm"))

    app.jinja_env.globals.setdefault("disegno_serramento", lambda calc, w=260, hh=300: dg.svg(calc, w, hh) if calc else "")
    app.jinja_env.globals.setdefault("ZONE_UW", cf.ZONE_UW)
