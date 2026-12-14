import io
import re

from gestionale import bilancio as b
from gestionale import fatture as fa
from gestionale import gestione as ge
from gestionale.db import connetti
from gestionale.web import crea_app
from tests.test_fatture import XML, _campi


def _gid(c, nome):
    return c.execute("SELECT id FROM gruppi_lavoro WHERE nome = ?", (nome,)).fetchone()[0]


def test_gruppi_proposti_e_sottogruppi():
    c = connetti(":memory:")
    nomi = [g["nome"] for g in ge.gruppi(c)]
    assert nomi[:2] == ["Serramenti", "Zanzariere"] and "Costi generali aziendali" in nomi
    pvc = ge.salva_gruppo(c, "PVC", _gid(c, "Serramenti"))
    g = next(x for x in ge.gruppi(c) if x["id"] == pvc)
    assert g["livello"] == 1 and g["percorso"] == "Serramenti › PVC"


def test_imponibile_iva_e_margini():
    c = connetti(":memory:")
    serr, pvc = _gid(c, "Serramenti"), None
    pvc = ge.salva_gruppo(c, "PVC", serr)
    lavori = b._cat_id(c, "Lavori e forniture (fatture emesse)", "entrata", "Ricavi")
    profili = b._cat_id(c, "Profili", "uscita", "Materiali e produzione")
    affitto = b._cat_id(c, "Affitto", "uscita", "Spese fisse sede")
    iva = b._cat_id(c, "IVA da versare", "uscita", "Tasse e banca")
    b.registra(c, data="2026-03-01", categoria_id=lavori, importo=1220, iva_pct=22, gruppo_lavoro_id=pvc)
    b.registra(c, data="2026-03-02", categoria_id=profili, importo=488, iva_pct=22, gruppo_lavoro_id=serr)
    b.registra(c, data="2026-03-03", categoria_id=affitto, importo=500)
    b.registra(c, data="2026-03-04", categoria_id=iva, importo=300)
    m = b.movimenti(c, "2026-03-01", "2026-03-31")
    assert (m[0]["imponibile"], m[0]["iva"]) == (1000, 220) and m[2]["imponibile"] == 500
    assert [r["natura"] for r in m] == ["ricavo", "diretto", "indiretto", "escluso"]
    mg = ge.margini_per_gruppo(c, "2026-03-01", "2026-03-31")
    s = next(g for g in mg["gruppi"] if g["nome"] == "Serramenti")
    assert (s["ricavi"], s["diretti"], s["margine"]) == (1000, 400, 600)
    assert s["sotto"][0][0] == "PVC"
    assert mg["totali"]["indiretti"] == 500 and mg["totali"]["margine"] == 100
    # la conferma di una bolletta ricalcola l'imponibile
    b.conferma_importo(c, m[2]["id"], 610)
    assert b.movimenti(c, "2026-03-03", "2026-03-03")[0]["imponibile"] == 610


def test_fattura_sostituisce_la_voce_a_mano():
    c = connetti(":memory:")
    profili = b._cat_id(c, "Profili", "uscita", "Materiali e produzione")
    mid = b.registra(c, data="2026-12-28", categoria_id=profili, importo=67.10, controparte="Alluminio Test",
                     pagato=True, data_pagamento="2026-12-29")
    f = fa.leggi_file("f.xml", XML)[0]
    an = fa.analizza(c, f)
    assert [s["id"] for s in an["simili"]] == [mid]
    fa.salva(c, f, tipo="acquisto", categoria_id=profili, sostituisci_movimenti=[mid],
             gruppo_lavoro_id=_gid(c, "Serramenti"))
    m = b.movimenti(c, "2026-01-01", "2027-12-31")
    assert len(m) == 2 and all(r["fattura_id"] for r in m)
    assert [(r["pagato"], r["data_pagamento"]) for r in m] == [(1, "2026-12-29"), (0, None)]
    assert m[0]["imponibile"] == 55.0 and m[0]["gruppo_lavoro_nome"] == "Serramenti"
    assert m[0]["origine"] == "fattura"


def test_web_doppione_manuale_e_pagine(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    cat = b._cat_id(c, "Carburante", "uscita", "Veicoli")
    dati = {"data": "2026-05-10", "categoria_id": str(cat), "importo": "80,00", "controparte": "ENI"}
    cl.post("/bilancio/movimento", data=dati)
    h = cl.post("/bilancio/movimento", data=dati).get_data(as_text=True)
    assert "c'è forse già" in h
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio").fetchone()[0] == 1
    cl.post("/bilancio/movimento", data=dati | {"conferma_doppione": "1"})
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio").fetchone()[0] == 2
    for u in ("/bilancio?anno=2026&mese=5", "/bilancio/gruppi?anno=2026&mese=0", "/bilancio?gruppo=-1&anno=2026",
              "/bilancio/excel-gruppi?anno=2026", "/impostazioni/gruppi", "/bilancio/categorie", "/bilancio/fisse",
              "/bilancio?natura=indiretto&origine=manuale&anno=2026"):
        assert cl.get(u).status_code == 200, u
    r = cl.post("/impostazioni/gruppi", data={"nome": "Persiane", "padre_id": ""}, follow_redirects=True)
    assert "Persiane" in r.get_data(as_text=True)


def test_riepilogo_kpi_e_filtri(tmp_path):
    c = connetti(tmp_path / "t.db")
    lavori = b._cat_id(c, "Lavori e forniture (fatture emesse)", "entrata", "Ricavi")
    profili = b._cat_id(c, "Profili", "uscita", "Materiali e produzione")
    serr, zanz = _gid(c, "Serramenti"), _gid(c, "Zanzariere")
    b.registra(c, data="2026-02-10", categoria_id=lavori, importo=1220, iva_pct=22, gruppo_lavoro_id=serr,
               controparte="Rossi")
    b.registra(c, data="2026-02-11", categoria_id=lavori, importo=244, iva_pct=22, gruppo_lavoro_id=zanz,
               controparte="Bianchi", pagato=True)
    b.registra(c, data="2026-02-12", categoria_id=profili, importo=122, iva_pct=22, gruppo_lavoro_id=serr)
    r = ge.riepilogo(c, "2026-01-01", "2026-12-31")["kpi"]
    assert (r["ricavi_netto"], r["ricavi_lordo"], r["costi"], r["margine"]) == (1200, 1464, 100, 1100)
    assert r["crediti"] == 1220 and r["debiti"] == 122
    r = ge.riepilogo(c, "2026-01-01", "2026-12-31", gruppo_id=zanz)["kpi"]
    assert r["ricavi_netto"] == 200 and r["costi"] == 0
    assert ge.riepilogo(c, "2026-01-01", "2026-12-31", controparte="ross")["kpi"]["ricavi_netto"] == 1000
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    h = cl.get("/?dal=2026-01-01&al=2026-12-31").get_data(as_text=True)
    assert "1.100,00" in h and "Ricavi e costi per mese" in h
    h = cl.get(f"/riepilogo/voci?voce=crediti&dal=2026-01-01&al=2026-12-31&gruppo={serr}").get_data(as_text=True)
    assert "<td>Rossi" in h and "<td>Bianchi" not in h
    r = cl.get("/riepilogo/voci?voce=ricavi&dal=2026-01-01&al=2026-12-31&excel=1")
    assert r.data[:2] == b"PK"


def test_da_assegnare_consiglio_e_assegnazione_multipla(tmp_path):
    c = connetti(tmp_path / "t.db")
    serr, zanz = _gid(c, "Serramenti"), _gid(c, "Zanzariere")
    lavori = b._cat_id(c, "Lavori e forniture (fatture emesse)", "entrata", "Ricavi")
    profili = b._cat_id(c, "Profili", "uscita", "Materiali e produzione")
    affitto = b._cat_id(c, "Affitto", "uscita", "Spese fisse sede")
    iva = b._cat_id(c, "IVA da versare", "uscita", "Tasse e banca")
    b.registra(c, data="2026-11-02", categoria_id=profili, importo=100, controparte="Alu Spa", gruppo_lavoro_id=serr)
    a = b.registra(c, data="2026-12-02", categoria_id=profili, importo=200, controparte="alu spa ")
    r = b.registra(c, data="2026-12-03", categoria_id=lavori, importo=500, controparte="Rossi")
    b.registra(c, data="2026-12-04", categoria_id=affitto, importo=600)      # indiretto: non serve
    b.registra(c, data="2026-12-05", categoria_id=iva, importo=300)          # escluso: non serve
    voci = ge.da_assegnare(c, "2026-12-01", "2026-12-31")
    assert [v["chiave"] for v in voci] == [f"m{a}", f"m{r}"]
    assert voci[0]["consigliato"] == serr and voci[1]["consigliato"] is None
    assert [x["id"] for x in b.movimenti(c, "2026-12-01", "2026-12-31", gruppo_id=-1)] == [a, r]

    cl = crea_app(tmp_path / "t.db").test_client()
    h = cl.get("/bilancio/da-assegnare?anno=2026&mese=12").get_data(as_text=True)
    assert "<td>Rossi</td>" in h and "<td>Affitto</td>" not in h
    assert "bilancio/da-assegnare" in cl.get("/bilancio/gruppi?anno=2026&mese=12").get_data(as_text=True)
    dati = {"sel": [f"m{a}", f"m{r}"], f"g_m{a}": str(serr), f"g_m{r}": str(zanz)}
    h = cl.post("/bilancio/da-assegnare?anno=2026&mese=12", data=dati | {"azione": "anteprima"}).get_data(as_text=True)
    assert "Controlla prima di salvare: 2 voci" in h and "Zanzariere" in h
    assert len(ge.da_assegnare(c)) == 2                                     # niente cambia senza conferma
    h = cl.post("/bilancio/da-assegnare?anno=2026&mese=12", data=dati | {"azione": "conferma"},
                follow_redirects=True).get_data(as_text=True)
    assert "Gruppo assegnato a 2 voci" in h and ge.da_assegnare(c) == []
