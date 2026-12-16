"""Riepilogo: indicatori del periodo, report e dettaglio delle voci."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from flask import render_template, request
from .. import bilancio as b
from .. import commesse as cm
from .. import avvisi as av
from .. import gestione as ge
from .. import report as rp
from .. import servizi as s
from ..web import MESI, _cat_filtro


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _ditta = h._ditta; _excel = h._excel; _preset_periodi = h._preset_periodi; _scarica = h._scarica
    db = h.db

    # ------------------------------------------------------------- riepilogo
    VOCI_RIEPILOGO = {
        "ricavi": ("Ricavi", {"tipo": "entrata"}),
        "costi": ("Costi", {"natura": "costo"}),
        "diretti": ("Costi diretti", {"natura": "diretto"}),
        "indiretti": ("Costi indiretti", {"natura": "indiretto"}),
        "margine": ("Ricavi e costi del margine", {"natura": "economico"}),
        "crediti": ("Crediti verso clienti (da incassare)", {"tipo": "entrata", "stato": "aperto"}),
        "debiti": ("Debiti verso fornitori e altri (da pagare)", {"tipo": "uscita", "stato": "aperto"}),
        "tutte": ("Tutte le voci", {}),
    }

    def _filtri_globali():
        """Periodo e filtri comuni a Riepilogo e dettaglio (dalla barra dei filtri)."""
        a = request.args
        anno = date.today().year
        dal = a.get("dal") or f"{anno}-01-01"
        al = a.get("al") or f"{anno}-12-31"
        if al < dal:
            dal, al = al, dal
        filtri = {
            "tipo": a.get("tipo") or None,
            "categoria_id": _cat_filtro(a.get("categoria")),
            "gruppo_id": int(a.get("gruppo") or 0) or None,
            "controparte": a.get("controparte", "").strip() or None,
            "commessa_id": int(a.get("commessa") or 0) or None,
            "stato": a.get("stato") or None,
            "articolo": a.get("articolo", "").strip() or None,
        }
        return dal, al, filtri

    def _contesto_filtri(c, dal, al, filtri):
        preset = _preset_periodi(c)
        soggetti = [r[0] for r in c.execute(
            "SELECT nome FROM fornitori UNION SELECT nome FROM clienti UNION "
            "SELECT DISTINCT controparte FROM movimenti_bilancio WHERE controparte IS NOT NULL ORDER BY 1")]
        attivi = sum(1 for v in filtri.values() if v)
        return {"dal": dal, "al": al, "flt": filtri, "preset": preset, "soggetti": soggetti,
                "n_filtri": attivi, "categorie": b.categorie(c),
                "commesse": c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall(),
                "args_filtri": {k: v for k, v in request.args.items() if k != "voce" and v}}

    @app.route("/")
    def riepilogo():
        c = db()
        dal, al, filtri = _filtri_globali()
        rie = ge.riepilogo(c, dal, al, **filtri)
        inv = s.inventario_valorizzato(c, min(al, date.today().isoformat()))
        margini = ge.margini_per_gruppo(c, dal, al, **filtri)
        oggi_s = date.today().isoformat()
        scadenze = b.scadenze(c, (date.today() + timedelta(days=30)).isoformat())
        conteggi = {
            "articoli": c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0],
            "commesse": c.execute("SELECT COUNT(*) FROM commesse").fetchone()[0],
            "commesse_periodo": c.execute(
                "SELECT COUNT(DISTINCT commessa_id) FROM movimenti_bilancio WHERE commessa_id IS NOT NULL "
                "AND data BETWEEN ? AND ?", (dal, al)).fetchone()[0],
            "senza_prezzo": c.execute(
                "SELECT COUNT(*) FROM articoli a WHERE NOT EXISTS "
                "(SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id)").fetchone()[0],
            "fatture_da_registrare": 0,
        }
        caricamenti = c.execute("SELECT * FROM caricamenti ORDER BY id DESC LIMIT 8").fetchall()
        mx = max([max(m["ricavi"], m["costi"]) for m in rie["mesi"]] + [1])
        return render_template("riepilogo.html", conteggi=conteggi, caricamenti=caricamenti, rie=rie, k=rie["kpi"],
                               valore=sum(r["valore"] or 0 for r in inv), margini=margini, max_mese=mx,
                               scadenze=scadenze, oggi_s=oggi_s, MESI=MESI, passi=av.primi_passi(c),
                               **_contesto_filtri(c, dal, al, filtri))

    @app.route("/riepilogo/report")
    def riepilogo_report():
        c = db()
        dal, al, filtri = _filtri_globali()
        dati = rp.periodo(c, dal, al, **filtri)
        if request.args.get("excel"):
            return _scarica(rp.periodo_excel(dati), f"report_{dal}_{al}.xlsx")
        ctx = _contesto_filtri(c, dal, al, filtri)
        descr = []
        if filtri["gruppo_id"]:
            descr.append("gruppo " + next((g["nome"] for g in ge.gruppi(c, solo_attivi=False) if g["id"] == filtri["gruppo_id"]), ""))
        if filtri["commessa_id"]:
            descr.append("commessa " + next((x["numero"] for x in ctx["commesse"] if x["id"] == filtri["commessa_id"]), ""))
        if filtri["controparte"]:
            descr.append(filtri["controparte"])
        if filtri["tipo"]:
            descr.append("solo entrate" if filtri["tipo"] == "entrata" else "solo uscite")
        return render_template("report_periodo.html", d=dati, k=dati["kpi"], DITTA=_ditta(c),
                               filtri_testo=", ".join(x for x in descr if x), MESI=MESI, NOMI_STATI=cm.NOMI_STATI,
                               args=ctx["args_filtri"], generato=datetime.now())

    @app.route("/riepilogo/voci")
    def riepilogo_voci():
        c = db()
        dal, al, filtri = _filtri_globali()
        voce = request.args.get("voce", "tutte")
        titolo, extra = VOCI_RIEPILOGO.get(voce, VOCI_RIEPILOGO["tutte"])
        f2 = dict(filtri)
        for k, v in extra.items():
            f2[k] = v if not f2.get(k) or k == "natura" else f2[k]
        righe = ge.movimenti(c, dal, al, **f2)
        if request.args.get("excel"):
            return _excel(b.righe_excel(righe), f"voci_{voce}_{dal}_{al}.xlsx", titolo)
        tot = {"imponibile": sum((r["imponibile"] or 0) * (1 if r["tipo"] == "entrata" else -1) for r in righe),
               "iva": sum((r["iva"] or 0) * (1 if r["tipo"] == "entrata" else -1) for r in righe),
               "totale": sum(r["importo"] * (1 if r["tipo"] == "entrata" else -1) for r in righe)}
        return render_template("riepilogo_voci.html", righe=righe, titolo=titolo, voce=voce, tot=tot,
                               VOCI=VOCI_RIEPILOGO, **_contesto_filtri(c, dal, al, filtri))
