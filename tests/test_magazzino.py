from datetime import date

from gestionale import commesse as cm
from gestionale import magazzino as mg
from gestionale import servizi as s
from gestionale.db import connetti
from gestionale.distinta_pdf import Distinta, RigaDistinta
from gestionale.web import crea_app


def _prepara(c):
    s.assicura_articolo(c, "PROF1", um="barre", famiglia="profilo", descrizione="Telaio")
    s.assicura_articolo(c, "MAN1", um="pz", famiglia="accessorio", descrizione="Maniglia")
    s.assicura_fornitore(c, "Alluminio Srl")
    s.carico(c, "PROF1", 10, "SEDE", data="2026-11-01")
    s.carico(c, "MAN1", 3, "SEDE", data="2026-11-01")
    cid = cm.crea(c, "5/2026", cliente="Rossi")
    s.importa_distinta(c, Distinta(riferimento="5/2026", data_documento=date(2026, 11, 2), righe=[
        RigaDistinta("profilo", "PROF1", quantita=4, um="barre"),
        RigaDistinta("profilo", "PROF1", quantita=2, um="barre"),
        RigaDistinta("accessorio", "MAN1", quantita=5, um="pz")]), commessa="5/2026")
    c.commit()
    return cid


def _riga(righe, codice):
    return next(r for r in righe if r["codice"] == codice)


def test_impegnato_disponibile_prelievo_resi(tmp_path):
    c = connetti(tmp_path / "t.db")
    cid = _prepara(c)
    # commessa solo richiesta: niente impegno
    assert mg.disponibilita(c, solo="impegnati") == []
    cm.cambia_stato(c, cid, "accettata")
    d = mg.disponibilita(c)
    p, m = _riga(d, "PROF1"), _riga(d, "MAN1")
    assert (p["giacenza"], p["impegnato"], p["disponibile"], p["da_ordinare"]) == (10, 6, 4, 0)
    assert (m["impegnato"], m["disponibile"], m["da_ordinare"]) == (5, -2, 2)
    assert [r["codice"] for r in mg.disponibilita(c, solo="da_ordinare")] == ["MAN1"]
    assert mg.da_ordinare_excel(c)[0]["commesse"] == "5/2026"

    # anteprima: le maniglie bastano solo in parte
    a = mg.anteprima_prelievo(c, cid, "SEDE")
    assert (_riga(a, "PROF1")["prelevabile"], _riga(a, "MAN1")["prelevabile"], _riga(a, "MAN1")["mancante"]) == (6, 3, 2)
    assert mg.preleva(c, cid, "SEDE", {r["articolo_id"]: r["prelevabile"] for r in a}) == 2
    d = mg.disponibilita(c)
    assert (_riga(d, "PROF1")["giacenza"], _riga(d, "PROF1")["impegnato"]) == (4, 0)
    assert (_riga(d, "MAN1")["giacenza"], _riga(d, "MAN1")["impegnato"], _riga(d, "MAN1")["da_ordinare"]) == (0, 2, 2)

    # reso dal cantiere: 1 barra avanzata torna, la commessa torna a "doverla" prelevare? no: solo se serve
    mg.reso_cantiere(c, "PROF1", 1, "SEDE", "5/2026")
    f = _riga(mg.fabbisogno_commessa(c, cid), "PROF1")
    assert (f["prelevato"], f["da_prelevare"], f["giacenza"]) == (5, 1, 5)

    # reso al fornitore: esce dal magazzino, non tocca la commessa, controlla la giacenza
    forn = c.execute("SELECT id FROM fornitori").fetchone()[0]
    mg.reso_fornitore(c, "PROF1", 2, "SEDE", forn, note="barre rigate")
    assert _riga(mg.disponibilita(c), "PROF1")["giacenza"] == 3
    assert _riga(mg.fabbisogno_commessa(c, cid), "PROF1")["prelevato"] == 5
    for errato in [lambda: mg.reso_fornitore(c, "PROF1", 99, "SEDE", forn),
                   lambda: mg.reso_fornitore(c, "PROF1", 1, "SEDE", None),
                   lambda: mg.reso_cantiere(c, "PROF1", 1, "SEDE", "99/2026")]:
        try:
            errato()
            assert False
        except ValueError:
            pass
    assert [mg.nome_movimento(r) for r in mg.movimenti(c, tipo="resi")] == ["Reso al fornitore", "Reso dal cantiere"]
    assert len(mg.movimenti(c, tipo="prelievo")) == 2

    # lavori finiti: l'impegno sparisce
    cm.cambia_stato(c, cid, "completata")
    assert mg.disponibilita(c, solo="impegnati") == []


def test_pagine_magazzino(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    with app.app_context():
        c = connetti(tmp_path / "t.db")
        cid = _prepara(c)
        cm.cambia_stato(c, cid, "produzione")
    for u in ["/magazzino", "/magazzino?vista=inventario", "/magazzino?vista=movimenti&tipo=resi",
              "/magazzino?solo=da_ordinare", f"/commesse/{cid}", f"/commesse/{cid}/preleva", "/magazzino/da-ordinare"]:
        assert cl.get(u).status_code == 200, u
    pagina = cl.get("/magazzino?solo=da_ordinare").data.decode()
    assert "MAN1" in pagina and "PROF1" not in pagina.split("<tbody>")[1].split("</tbody>")[0]
    # niente si scarica senza conferma
    cl.post(f"/commesse/{cid}/preleva", data={"magazzino": "SEDE", "azione": "annulla", "q_1": "6"})
    assert len(mg.movimenti(c, tipo="prelievo")) == 0
    art = c.execute("SELECT id FROM articoli WHERE codice = 'PROF1'").fetchone()[0]
    cl.post(f"/commesse/{cid}/preleva", data={"magazzino": "SEDE", "azione": "conferma", f"q_{art}": "1,5"})
    assert mg.movimenti(c, tipo="prelievo")[0]["quantita"] == -1.5
    r = cl.post("/magazzino/movimento", data={"tipo": "reso_cantiere", "codice": "PROF1", "quantita": "0,5",
                                              "magazzino": "SEDE", "commessa": "5/2026", "torna": "/magazzino"})
    assert r.status_code == 302
    assert mg.movimenti(c, tipo="reso_cantiere")[0]["quantita"] == 0.5
