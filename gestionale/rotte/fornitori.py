"""Fornitori: elenco, scheda con prodotti e prezzi, aumento di listino, elimina con i prodotti."""
from __future__ import annotations

from flask import flash, redirect, render_template, request, url_for
from .. import cataloghi as ct
from .. import materiali as m


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _float = h._float; _stessa_ditta = h._stessa_ditta; db = h.db

    # -------------------------------------------------------------- fornitori
    def _form_fornitore(f):
        return {k: f.get(k, "").strip() for k in
                ("nome", "piva", "referente", "telefono", "email", "indirizzo", "note")}

    @app.route("/fornitori", methods=["GET", "POST"])
    def fornitori():
        c = db()
        if request.method == "POST":
            try:
                dati = _form_fornitore(request.form)
                gia = m.fornitore_con_piva(c, dati.get("piva"))
                if gia is not None:
                    flash(f"Con questa partita IVA c'è già {gia['nome']}: ti porto alla sua scheda.", "avviso")
                    return redirect(url_for("fornitore", fid=gia["id"]))
                omonimo = m.fornitori_omonimi(c, dati.get("nome"))
                fid = m.salva_fornitore(c, dati)
                flash("Fornitore aggiunto.", "ok")
                if omonimo:
                    flash(f"Esiste già un fornitore che si chiama {dati.get('nome')}: controlla che non sia lo stesso.", "avviso")
                return redirect(url_for("fornitore", fid=fid))
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("fornitori"))
        return render_template("fornitori.html", righe=m.riepilogo_fornitori(c))

    @app.route("/fornitori/<int:fid>", methods=["GET", "POST"])
    def fornitore(fid):
        c = db()
        fo = c.execute("SELECT * FROM fornitori WHERE id = ?", (fid,)).fetchone()
        if fo is None:
            return redirect(url_for("fornitori"))
        f = request.values
        vista = "cataloghi" if f.get("vista") == "cataloghi" else "prodotti"
        gruppo = f.get("gruppo") or ""
        prodotti = m.articoli_fornitore(c, fid, gruppo or None)
        anteprima = None
        if request.method == "POST":
            azione = f.get("azione")
            try:
                if azione in ("catalogo_collega", "catalogo_scollega"):
                    if azione == "catalogo_collega":
                        ct.collega_fornitore(c, int(f["catalogo_id"]), fid)
                        flash("Catalogo collegato: lo vende anche questo fornitore.", "ok")
                    else:
                        ct.scollega_fornitore(c, int(f["catalogo_id"]), fid)
                        flash("Catalogo scollegato da questo fornitore: i prezzi restano nello storico.", "ok")
                    return redirect(url_for("fornitore", fid=fid, vista="cataloghi"))
                if azione == "elimina":
                    an = m.elimina_fornitore(c, fid)
                    parti = [f"Fornitore {fo['nome']} eliminato"]
                    if an["n_prezzi"]:
                        parti.append(f"{an['n_prezzi']} " + ("prezzo tolto" if an["n_prezzi"] == 1 else "prezzi tolti"))
                    if an["eliminati"]:
                        parti.append(f"{len(an['eliminati'])} " + ("articolo eliminato" if len(an["eliminati"]) == 1 else "articoli eliminati"))
                    if an["disattivati"]:
                        parti.append(f"{len(an['disattivati'])} " + ("articolo disattivato" if len(an["disattivati"]) == 1 else "articoli disattivati"))
                    flash(", ".join(parti) + ".", "ok")
                    return redirect(url_for("fornitori"))
                if azione in ("disattiva", "riattiva"):
                    m.imposta_fornitore_attivo(c, fid, azione == "riattiva")
                    flash("Fornitore riattivato." if azione == "riattiva" else
                          "Fornitore disattivato: non compare piu' nelle scelte, prezzi e storico restano.",
                          "ok")
                    return redirect(url_for("fornitore", fid=fid))
                if azione == "anagrafica":
                    m.salva_fornitore(c, _form_fornitore(f), fid)
                    flash("Dati del fornitore salvati.", "ok")
                    if m.fornitori_omonimi(c, f.get("nome"), fid):
                        flash(f"Esiste già un altro fornitore che si chiama {f.get('nome')}: controlla che non sia lo stesso.", "avviso")
                    return redirect(url_for("fornitore", fid=fid))
                tipo, val, dal = f["tipo"], _float(f["valore"]), f["valido_dal"]
                ids = [p["a"]["id"] for p in prodotti]
                kw = {"pct": val if tipo == "pct" else None, "euro": val if tipo == "euro" else None,
                      "valido_dal": dal, "fornitore_id": fid}
                if azione == "conferma":
                    n = m.aumenta_listino(c, ids, **kw)
                    flash(f"Listino aggiornato: {n} prodotti con il nuovo prezzo dal {dal}. "
                          "I prezzi precedenti restano nello storico.", "ok")
                    return redirect(url_for("fornitore", fid=fid, gruppo=gruppo))
                anteprima = {"righe": m.anteprima_aumento(c, ids, **kw), "tipo": tipo, "valore": val,
                             "dal": dal}
            except Exception as e:
                flash(f"Errore: {e}", "errore")
        aumenti = c.execute("SELECT * FROM caricamenti WHERE tipo = 'listino' AND note LIKE ? "
                            "ORDER BY id DESC LIMIT 20", (f"%listino {fo['nome']}",)).fetchall()
        gruppi_f = sorted({p["a"]["gruppo"] for p in m.articoli_fornitore(c, fid) if p["a"]["gruppo"]})
        cataloghi = ct.elenco(c, fornitore_id=fid)
        miei = {k["id"] for k in cataloghi}
        caricati = {(r["nome"], r["versione"] or "") for r in c.execute("SELECT nome, versione FROM cataloghi")}
        return render_template("fornitore.html", fo=fo, prodotti=prodotti, gruppo=gruppo, gruppi=gruppi_f, vista=vista,
                               cataloghi=cataloghi, TIPI=ct.TIPI_CATALOGO, fornitore_fisso=fo, fornitori=m.fornitori(c),
                               altri_cataloghi=[k for k in ct.elenco(c, anche_disattivi=False) if k["id"] not in miei],
                               inclusi=[x for x in ct.dati_inclusi() if (x["nome"], x["versione"] or "") not in caricati],
                               ritorno=url_for("fornitore", fid=fid, vista="cataloghi"),
                               anche=_stessa_ditta(c, "clienti", fo), omonimi=m.fornitori_omonimi(c, fo["nome"], fid),
                               anteprima=anteprima, aumenti=aumenti,
                               da_eliminare=m.anteprima_elimina_fornitore(c, fid))
