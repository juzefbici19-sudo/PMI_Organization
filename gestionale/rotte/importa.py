"""Importa: distinta PDF, listini e inventari da Excel."""
from __future__ import annotations

from flask import flash, redirect, render_template, request, url_for
from .. import materiali as m
from .. import servizi as s


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    db = h.db; salva_upload = h.salva_upload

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
