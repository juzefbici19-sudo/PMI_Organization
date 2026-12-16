"""Commesse: elenco, scheda con conto economico, report, costo materiali in Excel."""
from __future__ import annotations

from datetime import date, datetime
from flask import flash, redirect, render_template, request, url_for
from .. import commesse as cm
from .. import preventivi as pv
from .. import magazzino as mg
from .. import report as rp
from .. import servizi as s


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _ditta = h._ditta; _excel = h._excel; _float = h._float; _scarica = h._scarica; db = h.db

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

    @app.route("/commesse/<int:cid>/excel")
    def commessa_excel(cid):
        c = db()
        co = c.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
        data = request.args.get("data") or date.today().isoformat()
        righe = s.distinta_valorizzata(c, co["numero"], data)
        return _excel(righe, f"costo_commessa_{co['numero'].replace('/', '-')}.xlsx",
                      "Costo materiali")
