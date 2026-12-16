"""Clienti e ricerca globale (Ctrl+K)."""
from __future__ import annotations

from flask import redirect, render_template, request, url_for
from .. import preventivi as pv
from .. import fatture as fa
from .. import ricerca as rc


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _stessa_ditta = h._stessa_ditta; db = h.db

    @app.route("/clienti")
    def clienti():
        righe = db().execute(
            "SELECT cl.*, COUNT(f.id) AS n, SUM(CASE WHEN f.tipo_documento='TD04' THEN -f.totale ELSE f.totale END) "
            "AS totale, MAX(f.data) AS ultima, "
            "(SELECT COUNT(*) FROM preventivi p WHERE p.cliente_id = cl.id OR LOWER(TRIM(p.cliente)) = LOWER(TRIM(cl.nome))) AS n_prev, "
            "(SELECT COUNT(*) FROM commesse co WHERE co.cliente_id = cl.id OR LOWER(TRIM(co.cliente)) = LOWER(TRIM(cl.nome))) AS n_comm "
            "FROM clienti cl LEFT JOIN fatture f ON f.cliente_id = cl.id "
            "GROUP BY cl.id ORDER BY cl.nome").fetchall()
        return render_template("clienti.html", righe=righe)

    def _risultati_ricerca(c, q, per_gruppo):
        gruppi = rc.cerca(c, q, per_gruppo)
        for g_ in gruppi:
            for r in g_["risultati"]:
                r["url"] = url_for(r["endpoint"], **{r["param"]: r["id"]})
        return gruppi

    @app.route("/cerca")
    def cerca():
        q = (request.args.get("q") or "").strip()
        return render_template("cerca.html", q=q, gruppi=_risultati_ricerca(db(), q, 50) if q else [])

    @app.route("/cerca.json")
    def cerca_json():
        q = (request.args.get("q") or "").strip()[:80]
        return {"q": q, "gruppi": _risultati_ricerca(db(), q, 5)}

    @app.route("/clienti/<int:cid>")
    def cliente(cid):
        c = db()
        cl = c.execute("SELECT * FROM clienti WHERE id = ?", (cid,)).fetchone()
        if cl is None:
            return redirect(url_for("clienti"))
        stesso = "(x.cliente_id = ? OR LOWER(TRIM(x.cliente)) = LOWER(TRIM(?)))"
        prev = [dict(r) | pv.totali(c, r["id"]) for r in c.execute(
            f"SELECT x.*, co.numero AS commessa FROM preventivi x LEFT JOIN commesse co ON co.id = x.commessa_id "
            f"WHERE {stesso} ORDER BY x.data DESC, x.id DESC", (cid, cl["nome"])).fetchall()]
        comm = c.execute(f"SELECT x.* FROM commesse x WHERE {stesso} ORDER BY x.id DESC", (cid, cl["nome"])).fetchall()
        fatt = c.execute("SELECT * FROM fatture WHERE cliente_id = ? ORDER BY data DESC", (cid,)).fetchall()
        return render_template("cliente.html", cl=cl, prev=prev, comm=comm, fatt=fatt,
                               anche=_stessa_ditta(c, "fornitori", cl),
                               fatturato=sum(fa.segno(f) * (f["totale"] or 0) for f in fatt),
                               accettati=sum(p["imponibile"] for p in prev if p["stato"] == "accettato"),
                               NOMI_STATI=pv.NOMI_STATI, TIPI_DOC=fa.TIPI_DOCUMENTO)
