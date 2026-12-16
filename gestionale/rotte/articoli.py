"""Articoli e prezzi: elenco, scheda, pannello laterale, modifica di gruppo, ricarichi."""
from __future__ import annotations

from datetime import date
from flask import flash, redirect, render_template, request, url_for
from .. import catalogo_pdf as cp
from .. import materiali as m
from .. import magazzino as mg
from .. import panoramica as pn
from .. import servizi as s


def registra(app, h):
    """Rotte registrate direttamente sull'app: i nomi delle pagine (url_for) restano quelli di sempre."""
    _float = h._float; _impagina = h._impagina; db = h.db

    # -------------------------------------------------------------- articoli
    @app.route("/articoli")
    def articoli():
        c = db()
        f = request.args
        forn = int(f.get("fornitore") or 0) or None
        righe = m.elenco(c, q=f.get("q", "").strip(), famiglia=f.get("famiglia", ""),
                         gruppo=f.get("gruppo", ""), fornitore_id=forn, disattivati=bool(f.get("disattivati")),
                         senza_prezzo=f.get("prezzo") == "manca", prezzo_vecchio=f.get("prezzo") == "vecchio",
                         senza_ricarico=f.get("ricarico") == "manca")
        righe, pag = _impagina(righe, 100, chiave=lambda r: r["a"]["id"])
        n_esempi = c.execute("SELECT COUNT(*) FROM articoli WHERE descrizione LIKE ?",
                             (m.ESEMPIO + "%",)).fetchone()[0]
        return render_template("articoli.html", righe=righe, q=f.get("q", ""), famiglia=f.get("famiglia", ""),
                               gruppo=f.get("gruppo", ""), fornitore=forn or 0, gruppi=m.gruppi(c),
                               fornitori=m.fornitori(c), TIPI=m.TIPI_RICARICO, n_esempi=n_esempi,
                               disattivati=bool(f.get("disattivati")), solo_senza_prezzo=f.get("prezzo") == "manca",
                               f_prezzo=f.get("prezzo", ""), f_ricarico=f.get("ricarico", ""),
                               pan=pn.articoli(c), pag=pag,
                               n_senza_prezzo=c.execute(
                                   "SELECT COUNT(*) FROM articoli a WHERE a.attivo = 1 AND NOT EXISTS "
                                   "(SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id)").fetchone()[0],
                               n_disattivati=c.execute("SELECT COUNT(*) FROM articoli WHERE attivo = 0").fetchone()[0],
                               filtri=request.query_string.decode())

    @app.route("/articoli/<int:aid>/scorta", methods=["POST"])
    def articolo_scorta(aid):
        c = db()
        v = request.form.get("scorta_minima", "").strip()
        try:
            q = _float(v) if v else None
            if q is not None and q < 0:
                raise ValueError
        except ValueError:
            return {"ok": False, "errore": "Scrivi un numero, per esempio 10 o 2,5."}
        c.execute("UPDATE articoli SET scorta_minima = ? WHERE id = ?", (q or None, aid))
        c.commit()
        return {"ok": True, "valore": (f"{q:g}".replace(".", ",") if q else "")}

    @app.route("/articoli/nuovo", methods=["POST"])
    def articolo_nuovo():
        c = db()
        f = request.form
        try:
            aid = m.nuovo_articolo(
                c, codice=f["codice"], descrizione=f.get("descrizione", "").strip(),
                famiglia=f["famiglia"], um=f["um"], gruppo=f.get("gruppo", "").strip() or None,
                fornitore=f.get("fornitore", "").strip() or None,
                prezzo=_float(f["prezzo"]) if f.get("prezzo") else None, valido_dal=f.get("valido_dal"),
                ricarico_tipo=f.get("ricarico_tipo") or None,
                ricarico_valore=_float(f["ricarico_valore"]) if f.get("ricarico_valore") else None,
                iva_pct=_float(f["iva_pct"]) if f.get("iva_pct") else None)
            flash("Articolo creato.", "ok")
            return redirect(url_for("articolo", aid=aid))
        except Exception as e:
            flash(f"Errore: {e}", "errore")
            return redirect(url_for("articoli"))

    @app.route("/articoli/massa", methods=["POST"])
    def articoli_massa():
        c = db()
        f = request.form
        ids = [int(x) for x in f.getlist("ids")]
        torna = url_for("articoli") + ("?" + f["filtri"] if f.get("filtri") else "")
        if not ids:
            flash("Seleziona almeno un articolo.", "errore")
            return redirect(torna)
        try:
            if f["azione"] == "ricarico":
                tipo = f.get("ricarico_tipo") or None
                n = m.imposta_ricarico(c, ids, tipo, _float(f["valore"]) if f.get("valore") else None,
                                       _float(f["iva_pct"]) if f.get("iva_pct") else None)
                flash(f"Ricarico applicato a {n} articoli.", "ok")
            else:
                if not f.get("valore_aumento"):
                    raise ValueError("Indica di quanto aumentare il prezzo.")
                val = _float(f["valore_aumento"])
                forn = int(f.get("fornitore_id") or 0) or None
                kw = {"pct": val if f["azione"] == "aumento_pct" else None,
                      "euro": val if f["azione"] == "aumento_euro" else None,
                      "valido_dal": f.get("valido_dal") or date.today().isoformat(), "fornitore_id": forn}
                if not f.get("conferma"):
                    return render_template("aumento_anteprima.html", righe=m.anteprima_aumento(c, ids, **kw),
                                           ids=ids, f=f, kw=kw, torna=torna)
                n = m.aumenta_listino(c, ids, **kw)
                flash(f"Creati {n} nuovi prezzi d'acquisto validi dal {kw['valido_dal']}. "
                      "I prezzi precedenti restano nello storico.", "ok")
        except Exception as e:
            flash(f"Errore: {e}", "errore")
        return redirect(torna)

    @app.route("/articoli/esempi", methods=["POST"])
    def articoli_esempi():
        c = db()
        if request.form.get("azione") == "elimina":
            m.elimina_esempi(c)
            flash("Articoli e fornitori di esempio eliminati.", "ok")
        else:
            n = m.carica_esempi(c)
            flash(f"Caricati {n} articoli di esempio con 2 fornitori, ricarichi e giacenze in SEDE.", "ok")
        return redirect(url_for("articoli"))

    @app.route("/articoli/<int:aid>", methods=["GET", "POST"])
    def articolo(aid):
        c = db()
        a = c.execute("SELECT a.*, f.nome AS fornitore_pref FROM articoli a "
                      "LEFT JOIN fornitori f ON f.id = a.fornitore_id WHERE a.id = ?", (aid,)).fetchone()
        if a is None:
            return redirect(url_for("articoli"))
        if request.method == "POST":
            f = request.form
            try:
                azione = f.get("azione")
                if azione == "anagrafica":
                    m.salva_articolo(c, aid, descrizione=f.get("descrizione", "").strip(),
                                     famiglia=f["famiglia"], gruppo=f.get("gruppo", "").strip(),
                                     um=f["um"], fornitore=f.get("fornitore", "").strip() or None)
                    if "scorta_minima" in f:          # il pannello laterale salva anche la scorta
                        v = f.get("scorta_minima", "").strip()
                        q = _float(v) if v else None
                        if q is not None and q < 0:
                            raise ValueError("La scorta minima non può essere negativa.")
                        c.execute("UPDATE articoli SET scorta_minima = ? WHERE id = ?", (q or None, aid))
                        c.commit()
                    flash(f"Articolo {a['codice']} salvato.", "ok")
                elif azione == "elimina":
                    m.elimina_articolo(c, aid)
                    flash(f"Articolo {a['codice']} eliminato.", "ok")
                    return redirect(url_for("articoli"))
                elif azione in ("disattiva", "riattiva"):
                    m.imposta_articolo_attivo(c, aid, azione == "riattiva")
                    flash(f"Articolo {a['codice']} " + ("riattivato: si può di nuovo usare nei preventivi." if azione == "riattiva"
                          else "disattivato: resta nello storico ma non si usa più nei nuovi preventivi."), "ok")
                elif azione == "scorta":
                    v = f.get("scorta_minima", "").strip()
                    q = _float(v) if v else None
                    if q is not None and q < 0:
                        raise ValueError("La scorta minima non può essere negativa.")
                    c.execute("UPDATE articoli SET scorta_minima = ? WHERE id = ?", (q or None, aid))
                    c.commit()
                    flash("Scorta minima salvata." if q else "Scorta minima tolta.", "ok")
                elif azione == "ricarico":
                    m.imposta_ricarico(c, [aid], f.get("ricarico_tipo") or None,
                                       _float(f["valore"]) if f.get("valore") else None,
                                       _float(f["iva_pct"]) if f.get("iva_pct") else None)
                    flash("Ricarico salvato.", "ok")
                elif azione == "storico_prezzi":
                    if f.get("elimina_prezzo"):
                        fid = m.elimina_prezzo(c, int(f["elimina_prezzo"]))
                        flash("Prezzo tolto dallo storico.", "ok")
                        if fid and not m.dipendenze_fornitore(c, fid):
                            return redirect(url_for("articolo", aid=aid, fornitore_libero=fid) + "#storico")
                        return redirect(url_for("articolo", aid=aid, modifica=1) + "#storico")
                    cambiati = 0
                    for pid in f.getlist("pid"):
                        cambiati += m.modifica_prezzo(c, int(pid), _float(f.get(f"prezzo_{pid}")), f.get(f"um_{pid}"),
                                                      f.get(f"dal_{pid}"), f.get(f"forn_{pid}"))
                    c.commit()
                    flash(f"{cambiati} {'prezzo corretto' if cambiati == 1 else 'prezzi corretti'}." if cambiati
                          else "Nessuna modifica.", "ok")
                    return redirect(url_for("articolo", aid=aid) + "#storico")
                elif azione == "elimina_fornitore":
                    fo = c.execute("SELECT nome FROM fornitori WHERE id = ?", (int(f["fornitore_id"]),)).fetchone()
                    m.elimina_fornitore(c, int(f["fornitore_id"]))
                    flash(f"Fornitore {fo['nome'] if fo else ''} eliminato.", "ok")
                elif azione == "preferito":
                    c.execute("UPDATE articoli SET fornitore_id = ? WHERE id = ?",
                              (int(f["fornitore_id"]) or None, aid))
                    c.commit()
                    flash("Fornitore preferito aggiornato.", "ok")
                else:
                    s.aggiungi_prezzo(c, a["codice"], _float(f["prezzo"]), f["um_prezzo"], f["valido_dal"],
                                      fornitore=f.get("fornitore") or None,
                                      finitura=f.get("finitura") or None)
                    c.commit()
                    flash("Prezzo aggiunto. Il prezzo precedente resta nello storico.", "ok")
            except Exception as e:
                flash(f"Errore: {e}", "errore")
            torna = f.get("torna", "")
            if torna.startswith("/") and not torna.startswith("//"):     # dal pannello laterale di Articoli
                return redirect(torna)
            return redirect(url_for("articolo", aid=aid))
        storico = s.storico_prezzi(c, a["codice"])
        giac = c.execute(
            "SELECT m.codice AS magazzino, SUM(mv.quantita) AS q FROM movimenti mv "
            "JOIN magazzini m ON m.id = mv.magazzino_id WHERE mv.articolo_id = ? "
            "GROUP BY m.id ORDER BY m.codice", (aid,)).fetchall()
        movimenti = c.execute(
            "SELECT mv.*, m.codice AS magazzino, co.numero AS commessa FROM movimenti mv "
            "JOIN magazzini m ON m.id = mv.magazzino_id LEFT JOIN commesse co ON co.id = mv.commessa_id "
            "WHERE mv.articolo_id = ? ORDER BY mv.data DESC, mv.id DESC LIMIT 100", (aid,)).fetchall()
        prezzo = s.prezzo_valido(c, aid)
        netto, lordo = m.prezzo_vendita(a, prezzo["prezzo"] if prezzo else None)
        disp = next((r for r in mg.disponibilita(c) if r["articolo_id"] == aid), None)
        dipendenze = m.dipendenze_articolo(c, aid)
        return render_template("articolo.html", a=a, storico=storico, giac=giac, movimenti=movimenti, disp=disp, dipendenze=dipendenze,
                               n_prezzi=len(storico),
                               prezzo=prezzo, confronto=m.prezzi_per_fornitore(c, aid),
                               vendita_netto=netto, vendita_lordo=lordo, TIPI=m.TIPI_RICARICO,
                               gruppi=m.gruppi(c), fornitori=m.fornitori(c),
                               modifica=bool(request.args.get("modifica")),
                               fornitore_libero=_fornitore_libero(c, request.args.get("fornitore_libero")),
                               immagini_cat=cp.immagini(c, articolo_id=aid), pagine_cat=cp.pagine_con_codice(c, a["codice"]))

    @app.route("/articoli/gruppo", methods=["GET", "POST"])
    def articoli_gruppo():
        """Modifica di gruppo: il pannello (GET) e il salvataggio dei soli campi toccati (POST)."""
        c = db()
        if request.method == "GET":
            ids = [int(x) for x in request.args.getlist("ids") if x.isdigit()]
            arts = c.execute(f"SELECT id, codice, descrizione FROM articoli WHERE id IN ({','.join('?' * len(ids))}) "
                             "ORDER BY codice", ids).fetchall() if ids else []
            if len(arts) < 2:
                return "Seleziona almeno due articoli.", 400
            return render_template("_articoli_gruppo.html", arts=arts, v=m.valori_comuni(c, ids), DIVERSI=m.DIVERSI,
                                   CAMPI=m.CAMPI_GRUPPO, TIPI=m.TIPI_RICARICO, gruppi=m.gruppi(c),
                                   fornitori=m.fornitori(c), torna=request.args.get("torna") or url_for("articoli"))
        f = request.form
        ids = [int(x) for x in f.getlist("ids") if x.isdigit()]
        torna = f.get("torna", "")
        if not (torna.startswith("/") and not torna.startswith("//")):
            torna = url_for("articoli")
        valori = {}
        try:
            for k in dict.fromkeys(f.getlist("campi")):
                if k not in m.CAMPI_GRUPPO:
                    continue
                x = f.get(k, "").strip()
                if k in ("scorta_minima", "ricarico_valore", "iva_pct"):
                    valori[k] = _float(x) if x else None
                elif k == "fornitore_id":
                    valori[k] = int(x) if x.isdigit() else None
                elif k == "attivo":
                    valori[k] = x == "1"
                else:
                    valori[k] = x
            n = m.modifica_gruppo(c, ids, valori)
            flash(f"Modificati {n} articoli: " + ", ".join(m.CAMPI_GRUPPO[k] for k in valori) +
                  ". Il resto è rimasto com'era.", "ok")
        except Exception as e:
            flash(f"Nessun articolo modificato: {e}", "errore")
        return redirect(torna)

    @app.route("/articoli/<int:aid>/pannello")
    def articolo_pannello(aid):
        """Dati principali dell'articolo da modificare nel pannello laterale dell'elenco."""
        c = db()
        a = c.execute("SELECT a.*, f.nome AS fornitore_pref FROM articoli a "
                      "LEFT JOIN fornitori f ON f.id = a.fornitore_id WHERE a.id = ?", (aid,)).fetchone()
        if a is None:
            return "Articolo non trovato.", 404
        prezzo = s.prezzo_valido(c, aid)
        netto, lordo = m.prezzo_vendita(a, prezzo["prezzo"] if prezzo else None)
        giacenza = c.execute("SELECT COALESCE(SUM(quantita), 0) FROM movimenti WHERE articolo_id = ?",
                             (aid,)).fetchone()[0]
        return render_template("_articolo_pannello.html", a=a, prezzo=prezzo, vendita_netto=netto,
                               vendita_lordo=lordo, giacenza=giacenza, TIPI=m.TIPI_RICARICO,
                               confronto=m.prezzi_per_fornitore(c, aid), gruppi=m.gruppi(c),
                               fornitori=m.fornitori(c), torna=request.args.get("torna") or url_for("articoli"))

    def _fornitore_libero(c, fid):
        """Fornitore rimasto senza prezzi, fatture e movimenti: si propone di eliminarlo."""
        if not (fid or "").isdigit():
            return None
        fo = c.execute("SELECT id, nome FROM fornitori WHERE id = ?", (int(fid),)).fetchone()
        return fo if fo and not m.dipendenze_fornitore(c, fo["id"]) else None   # anche senza prezzi
