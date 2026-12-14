from gestionale import bilancio as b
from gestionale import commesse as cm
from gestionale.db import connetti
from gestionale.web import crea_app


def test_stati_e_conto_economico(tmp_path):
    c = connetti(tmp_path / "t.db")
    assert cm.prossimo_numero(c, 2026) == "1/2026"
    cid = cm.crea(c, "1/2026", cliente="Rossi Mario", descrizione="6 finestre", valore_previsto=10000,
                   data="2026-11-01")
    assert cm.prossimo_numero(c, 2026) == "2/2026"
    try:
        cm.crea(c, "1/2026")
        assert False
    except ValueError:
        pass
    cm.cambia_stato(c, cid, "accettata", "2026-12-01", "firmato")
    assert c.execute("SELECT stato FROM commesse WHERE id = ?", (cid,)).fetchone()[0] == "accettata"
    assert [h["stato"] for h in cm.storico_stati(c, cid)][0] == "accettata"

    lavori = b._cat_id(c, "Lavori e forniture (fatture emesse)", "entrata", "Ricavi")
    profili = b._cat_id(c, "Profili", "uscita", "Materiali e produzione")
    iva = b._cat_id(c, "IVA da versare", "uscita", "Tasse e banca")
    b.registra(c, data="2026-12-02", categoria_id=profili, importo=3660, iva_pct=22, commessa_id=cid)
    b.registra(c, data="2026-12-10", categoria_id=lavori, importo=6100, iva_pct=22, commessa_id=cid, pagato=True,
               data_pagamento="2026-12-10")
    b.registra(c, data="2026-12-11", categoria_id=iva, importo=100, commessa_id=cid)       # escluso
    b.registra(c, data="2026-12-11", categoria_id=profili, importo=999)                     # altra commessa
    ce = cm.conto_economico(c, cid)
    k, p = ce["consuntivo"], ce["previsto"]
    assert (k["ricavi"], k["materiali"], k["margine"]) == (5000, 3000, 2000)
    assert round(k["margine_pct"], 1) == 40.0 and ce["da_fatturare"] == 5000 and ce["incassato"] == 6100
    assert p["ricavi"] == 10000 and p["materiali"] is None
    cm.aggiorna(c, cid, {"cliente": "Rossi Mario", "valore_previsto": 10000, "costo_previsto": 4000})
    assert cm.conto_economico(c, cid)["previsto"]["margine"] == 6000
    e = cm.elenco(c, "aperte")
    assert e[0]["numero"] == "1/2026" and e[0]["margine"] == 2000
    cm.cambia_stato(c, cid, "chiusa")
    assert cm.elenco(c, "aperte") == [] and cm.conteggio_stati(c) == {"chiusa": 1}


def test_pagine_commesse(tmp_path):
    cl = crea_app(tmp_path / "t.db").test_client()
    r = cl.post("/commesse", data={"numero": "7/2026", "cliente": "Bianchi", "valore_previsto": "1.500,00",
                                   "stato": "preventivo"}, follow_redirects=True)
    h = r.get_data(as_text=True)
    assert "Commessa creata" in h and "Preventivo inviato" in h and "Conto economico" in h
    c = connetti(tmp_path / "t.db")
    cid = c.execute("SELECT id, valore_previsto FROM commesse").fetchone()
    assert cid[1] == 1500
    h = cl.post(f"/commesse/{cid[0]}", data={"azione": "stato", "stato": "posa", "nota": "squadra 1"},
                follow_redirects=True).get_data(as_text=True)
    assert "Stato: In posa" in h and "squadra 1" in h
    assert "Commessa 7/2026" not in cl.get("/commesse?stato=chiusa").get_data(as_text=True)
    assert "7/2026" in cl.get("/commesse?stato=posa").get_data(as_text=True)
    h = cl.post("/commesse", data={"numero": "7/2026"}, follow_redirects=True).get_data(as_text=True)
    assert "esiste già" in h
