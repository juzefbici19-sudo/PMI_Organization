"""Dipendenti: elenco, scheda, buste paga collegate al Bilancio."""
from __future__ import annotations

from datetime import date
from flask import flash, redirect, render_template, request, url_for
from .. import bilancio as b
from .. import dipendenti as dp
from ..web import MESI


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _float = h._float; db = h.db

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
