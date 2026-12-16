"""Bilancio: entrate e uscite, scadenze, spese fisse, gruppi e categorie."""
from __future__ import annotations

from datetime import date
from flask import flash, redirect, render_template, request, url_for
from .. import bilancio as b
from .. import gestione as ge
from ..web import MESI, _cat_filtro


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _excel = h._excel; _float = h._float; _preset_periodi = h._preset_periodi; db = h.db

    # -------------------------------------------------------------- bilancio
    def _periodo():
        """Periodo del Bilancio: mese/anno, oppure dal-al (trimestre, piu' anni... dai pulsanti rapidi);
        con dal-al il mese e' 0."""
        oggi = date.today()
        d1, d2 = request.values.get("dal") or "", request.values.get("al") or ""
        if len(d1) == 10 and len(d2) == 10:
            d1, d2 = min(d1, d2), max(d1, d2)
            return int(d1[:4]), 0, d1, d2
        anno = int(request.values.get("anno") or oggi.year)
        m = request.values.get("mese")
        mese = int(m) if m not in (None, "") else oggi.month
        if mese:
            import calendar
            dal = date(anno, mese, 1).isoformat()
            al = date(anno, mese, calendar.monthrange(anno, mese)[1]).isoformat()
        else:
            dal, al = f"{anno}-01-01", f"{anno}-12-31"
        return anno, mese, dal, al

    @app.route("/bilancio")
    def bilancio():
        c = db()
        anno, mese, dal, al = _periodo()
        tipo = request.args.get("tipo") or None
        cat = _cat_filtro(request.args.get("categoria"))
        da_pagare = bool(request.args.get("da_pagare"))
        gruppo = int(request.args.get("gruppo") or 0) or None
        natura = request.args.get("natura") or None
        origine = request.args.get("origine") or None
        tutte = b.movimenti(c, dal, al)
        righe = b.movimenti(c, dal, al, tipo=tipo, categoria_id=cat, solo_da_pagare=da_pagare,
                            gruppo_id=gruppo, natura=natura, origine=origine)
        scadute = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(importo),0) FROM movimenti_bilancio "
            "WHERE pagato = 0 AND tipo = 'uscita' AND data < ?", (date.today().isoformat(),)).fetchone()
        from datetime import timedelta
        prossime = b.scadenze(c, (date.today() + timedelta(days=30)).isoformat(),
                              dal=date.today().isoformat())
        su_misura = bool(request.args.get("dal") and request.args.get("al"))
        d1, d2 = date.fromisoformat(dal), date.fromisoformat(al)
        if not su_misura:
            periodo_txt = f"{MESI[mese]} {anno}" if mese else f"anno {anno}"
        elif (d1.month, d1.day, d2.month, d2.day) == (1, 1, 12, 31) and d1.year == d2.year:
            periodo_txt = f"anno {d1.year}"
        elif d1.day == 1 and d1.year == d2.year and (d2 + timedelta(days=1)).day == 1:
            periodo_txt = (MESI[d1.month] if d1.month == d2.month else f"{MESI[d1.month]} – {MESI[d2.month]}") + f" {d1.year}"
        else:
            periodo_txt = f"dal {d1:%d/%m/%Y} al {d2:%d/%m/%Y}"
        return render_template(
            "bilancio.html", prossime=prossime, anno=anno, mese=mese, MESI=MESI, righe=righe, tot=b.totali(tutte),
            preset=_preset_periodi(c), dal=dal, al=al, su_misura=su_misura, periodo_txt=periodo_txt,
            gruppi=b.per_gruppo(righe), filtrato=any([tipo, cat, da_pagare, gruppo, natura, origine]),
            andamento=b.andamento_annuale(c, anno),
            categorie=b.categorie(c), tipo=tipo or "", cat=cat or 0, da_pagare=da_pagare,
            gruppo=gruppo or 0, natura=natura or "", origine=origine or "",
            scadute=scadute,
            da_confermare=c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE da_confermare = 1 "
                                    "AND data <= ?", (date.today().isoformat(),)).fetchone()[0],
            n_esempi=c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE descrizione LIKE ?",
                               (b.ESEMPIO + "%",)).fetchone()[0],
            n_ricorrenti=len([r for r in b.ricorrenti(c) if r["attiva"]]),
            commesse=c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall())

    def _torna():
        return redirect(request.form.get("torna") or url_for("bilancio"))

    @app.route("/bilancio/movimento", methods=["POST"])
    def bilancio_movimento():
        c = db()
        f = request.form
        try:
            if not f.get("conferma_doppione"):
                cat = c.execute("SELECT tipo FROM categorie_bilancio WHERE id = ?", (int(f["categoria_id"]),)).fetchone()
                simili = ge.simili_manuale(c, cat["tipo"], _float(f["importo"]), f["data"], f.get("controparte"))
                if simili:
                    return render_template("bilancio_doppione.html", simili=simili, campi=f)
            b.registra(c, data=f["data"], categoria_id=int(f["categoria_id"]),
                       gruppo_lavoro_id=int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None,
                       importo=_float(f["importo"]), descrizione=f.get("descrizione", "").strip(),
                       controparte=f.get("controparte") or None, pagato=bool(f.get("pagato")),
                       iva_pct=_float(f["iva_pct"]) if f.get("iva_pct") else None,
                       metodo=f.get("metodo") or None,
                       commessa_id=int(f["commessa_id"]) if f.get("commessa_id") else None,
                       note=f.get("note") or None)
            msg = "Registrato."
            if f.get("mese") is not None:
                _, mese_v, dal, al = _periodo()
                if not dal <= f["data"] <= al:
                    d = date.fromisoformat(f["data"])
                    msg += (f" È del {d:%d/%m/%Y}, fuori dal periodo che stai guardando: "
                            f"lo vedi scegliendo {MESI[d.month]} {d.year}.")
            flash(msg, "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return _torna()

    @app.route("/bilancio/<int:mid>/pagato", methods=["POST"])
    def bilancio_pagato(mid):
        d = (request.form.get("data_pagamento") or "").strip()
        try:
            d = min(date.fromisoformat(d), date.today()).isoformat() if d else None   # niente date future
        except ValueError:
            d = None
        b.segna_pagato(db(), mid, request.form.get("valore") == "1", d)
        return _torna()

    @app.route("/bilancio/<int:mid>/gruppo", methods=["POST"])
    def bilancio_gruppo(mid):
        g_id = request.form.get("gruppo_lavoro_id")
        ge.assegna_gruppo(db(), mid, int(g_id) if g_id else None)
        return _torna()

    @app.route("/fatture/<int:fid>/gruppo", methods=["POST"])
    def fattura_gruppo(fid):
        c = db()
        g_id = request.form.get("gruppo_lavoro_id")
        c.execute("UPDATE fatture SET gruppo_lavoro_id = ? WHERE id = ?", (int(g_id) if g_id else None, fid))
        c.commit()
        flash("Gruppo di lavoro aggiornato.", "ok")
        return redirect(url_for("fattura", fid=fid))

    @app.route("/bilancio/<int:mid>/conferma", methods=["POST"])
    def bilancio_conferma(mid):
        try:
            b.conferma_importo(db(), mid, _float(request.form["importo"]))
            flash("Importo della bolletta confermato.", "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return _torna()

    @app.route("/bilancio/<int:mid>/elimina", methods=["POST"])
    def bilancio_elimina(mid):
        b.elimina(db(), mid)
        flash("Voce eliminata.", "ok")
        return _torna()

    @app.route("/bilancio/genera", methods=["POST"])
    def bilancio_genera():
        anno, mese, _, _ = _periodo()
        mesi = [mese] if mese else range(1, 13)
        n = sum(b.genera_ricorrenti(db(), anno, m) for m in mesi)
        flash(f"Spese fisse create: {n}." if n else "Le spese fisse di questo periodo ci sono gia'.",
              "ok")
        return _torna()

    @app.route("/bilancio/esempi", methods=["POST"])
    def bilancio_esempi():
        c = db()
        if request.form.get("azione") == "elimina":
            n = b.elimina_esempi(c)
            flash(f"Dati di esempio eliminati ({n} voci).", "ok")
        else:
            n = b.carica_esempi(c)
            flash(f"Caricate {n} voci di esempio (descrizione che inizia con [ESEMPIO]). "
                  "Si tolgono con il pulsante 'Elimina dati di esempio'.", "ok")
        return redirect(url_for("bilancio", anno=date.today().year, mese=0))

    @app.route("/bilancio/gruppi")
    def bilancio_gruppi():
        c = db()
        anno, mese, dal, al = _periodo()
        return render_template("bilancio_gruppi.html", anno=anno, mese=mese, MESI=MESI,
                               m=ge.margini_per_gruppo(c, dal, al))

    @app.route("/bilancio/da-assegnare", methods=["GET", "POST"])
    def bilancio_da_assegnare():
        c = db()
        anno, mese, dal, al = _periodo()
        tutto = bool(request.values.get("tutto"))
        if tutto:
            dal = al = None
        f = request.form
        torna = url_for("bilancio_da_assegnare", anno=anno, mese=mese, tutto=1 if tutto else None)
        if request.method == "POST":
            scelte = {k: int(f.get("g_" + k) or 0) for k in f.getlist("sel")}
            scelte = {k: v for k, v in scelte.items() if v and k[:1] in "fm" and k[1:].isdigit()}
            if not scelte:
                flash("Seleziona almeno una voce e scegli il gruppo.", "errore")
                return redirect(torna)
            if f.get("azione") == "conferma":
                n = ge.assegna_gruppo_multiplo(c, scelte)
                flash(f"Gruppo assegnato a {n} voci.", "ok")
                return redirect(torna)
            voci = {v["chiave"]: v for v in ge.da_assegnare(c)}
            nomi = {g["id"]: g["nome"] for g in ge.gruppi(c, solo_attivi=False)}
            modifiche = [dict(voci[k], gruppo=gid, gruppo_nome=nomi.get(gid, "?"))
                         for k, gid in scelte.items() if k in voci]
            return render_template("bilancio_da_assegnare_conferma.html", modifiche=modifiche, torna=torna,
                                   anno=anno, mese=mese, tutto=tutto)
        voci = ge.da_assegnare(c, dal, al)
        return render_template("bilancio_da_assegnare.html", voci=voci, anno=anno, mese=mese, MESI=MESI,
                               tutto=tutto, n_tutte=len(ge.da_assegnare(c)) if not tutto else len(voci))

    @app.route("/bilancio/excel-gruppi")
    def bilancio_gruppi_excel():
        anno, mese, dal, al = _periodo()
        m = ge.margini_per_gruppo(db(), dal, al)
        righe = [{"gruppo": g["nome"], "ricavi": g["ricavi"], "costi_diretti": g["diretti"],
                  "margine_contribuzione": g["margine"], "costi_indiretti": g["indiretti"],
                  "importo": g["margine"] - g["indiretti"]} for g in m["gruppi"]]
        return _excel(righe, f"margini_gruppi_{anno}{'-%02d' % mese if mese else ''}.xlsx", "Margini per gruppo")

    @app.route("/bilancio/scadenze")
    def bilancio_scadenze():
        c = db()
        oggi = date.today()
        mesi = int(request.args.get("mesi") or 12)
        a, m = oggi.year + (oggi.month - 1 + mesi) // 12, (oggi.month - 1 + mesi) % 12 + 1
        fino = date(a, m, 1).isoformat()
        righe = b.scadenze(c, fino)
        per_mese: dict[str, list] = {}
        for r in righe:
            chiave = "Scadute" if r["data"] < oggi.isoformat() else f"{MESI[int(r['data'][5:7])]} {r['data'][:4]}"
            per_mese.setdefault(chiave, []).append(r)
        gruppi = [{"titolo": k, "righe": v,
                   "uscite": sum(x["importo"] for x in v if x["tipo"] == "uscita"),
                   "entrate": sum(x["importo"] for x in v if x["tipo"] == "entrata")}
                  for k, v in per_mese.items()]
        return render_template("bilancio_scadenze.html", gruppi=gruppi, mesi=mesi,
                               categorie=b.categorie(c), n_ricorrenti=len([r for r in b.ricorrenti(c) if r["attiva"]]),
                               commesse=c.execute("SELECT id, numero FROM commesse ORDER BY id DESC").fetchall(),
                               tot_uscite=sum(g["uscite"] for g in gruppi),
                               tot_entrate=sum(g["entrate"] for g in gruppi))

    @app.route("/bilancio/genera-prossimi", methods=["POST"])
    def bilancio_genera_prossimi():
        mesi = int(request.form.get("mesi") or 12)
        n = b.genera_prossimi_mesi(db(), mesi)
        flash(f"Create {n} spese fisse nei prossimi {mesi} mesi." if n else
              "Le spese fisse dei prossimi mesi ci sono gia'.", "ok")
        return _torna()

    @app.route("/bilancio/excel")
    def bilancio_excel():
        anno, mese, dal, al = _periodo()
        righe = b.righe_excel(b.movimenti(db(), dal, al))
        nome = (f"bilancio_{dal}_{al}" if request.args.get("dal") else
                f"bilancio_{anno}" + (f"-{mese:02d}" if mese else "")) + ".xlsx"
        return _excel(righe, nome, "Bilancio")

    @app.route("/bilancio/fisse", methods=["GET", "POST"])
    def bilancio_fisse():
        c = db()
        if request.method == "POST":
            f = request.form
            try:
                if f.get("azione") == "attiva":
                    b.imposta_ricorrente_attiva(c, int(f["id"]), f.get("valore") == "1")
                else:
                    b.aggiungi_ricorrente(
                        c, descrizione=f["descrizione"].strip(), categoria_id=int(f["categoria_id"]),
                        importo=_float(f["importo"]), frequenza=int(f["frequenza"]),
                        giorno=int(f.get("giorno") or 1), dal=f["dal"], al=f.get("al") or None,
                        controparte=f.get("controparte") or None,
                        variabile=f.get("variabile") == "1",
                        gruppo_lavoro_id=int(f["gruppo_lavoro_id"]) if f.get("gruppo_lavoro_id") else None)
                    flash("Spesa ricorrente aggiunta. Usa 'Crea spese fisse future' in Scadenze "
                          "per metterla nei prossimi mesi.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("bilancio_fisse"))
        voci = b.ricorrenti(c)
        mensile = sum(v["importo"] / v["frequenza"] * (1 if v["tipo"] == "uscita" else -1)
                      for v in voci if v["attiva"] and not v["variabile"])
        mensile_var = sum(v["importo"] / v["frequenza"] for v in voci
                          if v["attiva"] and v["variabile"] and v["tipo"] == "uscita")
        return render_template("bilancio_fisse.html", voci=voci, categorie=b.categorie(c),
                               FREQUENZE=b.FREQUENZE, mensile=mensile, mensile_var=mensile_var)

    @app.route("/bilancio/categorie", methods=["GET", "POST"])
    def bilancio_categorie():
        c = db()
        if request.method == "POST":
            f = request.form
            try:
                if f.get("id"):
                    b.modifica_categoria(c, int(f["id"]), f["nome"], f.get("gruppo", ""),
                                         bool(f.get("attiva")))
                    if f.get("natura") in ge.NATURE:
                        c.execute("UPDATE categorie_bilancio SET natura = ? WHERE id = ?", (f["natura"], int(f["id"])))
                        c.commit()
                    flash("Categoria aggiornata.", "ok")
                else:
                    nid = b.aggiungi_categoria(c, f["nome"], f["tipo"], f.get("gruppo", ""))
                    if f.get("natura") in ge.NATURE:
                        c.execute("UPDATE categorie_bilancio SET natura = ? WHERE id = ?", (f["natura"], nid))
                        c.commit()
                    flash("Categoria aggiunta.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            return redirect(url_for("bilancio_categorie"))
        cats = b.categorie(c, solo_attive=False)
        gruppi = sorted({x["gruppo"] for x in cats})
        uso = dict(c.execute("SELECT categoria_id, COUNT(*) FROM movimenti_bilancio "
                             "GROUP BY categoria_id").fetchall())
        return render_template("bilancio_categorie.html", cats=cats, gruppi=gruppi, uso=uso)
