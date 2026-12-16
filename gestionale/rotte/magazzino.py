"""Magazzino: disponibilità, movimenti, prelievo per commessa, da ordinare, Excel."""
from __future__ import annotations

from datetime import date
from flask import flash, redirect, render_template, request, url_for
from .. import materiali as m
from .. import magazzino as mg
from .. import panoramica as pn
from .. import report as rp
from .. import servizi as s
from ..web import FAMIGLIE


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _ditta = h._ditta; _excel = h._excel; _float = h._float; _impagina = h._impagina; _scarica = h._scarica; db = h.db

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

    @app.route("/magazzino/ordini")
    def magazzino_ordini():
        c = db()
        return render_template("magazzino_ordini.html", bozze=mg.bozze_ordine(c), DITTA=_ditta(c), oggi=date.today())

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
