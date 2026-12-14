from gestionale import commesse as cm
from gestionale import preventivi as pv
from gestionale.db import connetti
from gestionale.web import crea_app


def test_preventivo_totali_ricarico_revisione_e_accettazione(tmp_path):
    c = connetti(tmp_path / "t.db")
    pid = pv.crea(c, cliente="Rossi", oggetto="6 finestre", iva_pct=10)
    assert c.execute("SELECT numero FROM preventivi").fetchone()[0].startswith("P1/")
    pv.aggiungi_riga(c, pid, tipo="materiale", descrizione="Finestra PVC", quantita=6, um="pz",
                     costo_unitario=300, prezzo_unitario=450)
    pv.aggiungi_riga(c, pid, tipo="posa", descrizione="Posa", quantita=12, um="h", costo_unitario=25,
                     prezzo_unitario=40)
    c.execute("UPDATE preventivi SET sconto_pct = 10 WHERE id = ?", (pid,))
    t = pv.totali(c, pid)
    assert (t["subtotale"], t["sconto"], t["imponibile"], t["iva"], t["totale"]) == (3180, 318, 2862, 286.2, 3148.2)
    assert t["costo"] == 2100 and t["margine"] == 762
    assert pv.applica_ricarico(c, pid, 50, "materiale") == 1
    assert pv.righe(c, pid)[0]["prezzo_unitario"] == 450       # 300 * 1.5
    rev = pv.duplica(c, pid)
    assert pv.preventivo(c, rev)["numero"].endswith("-R1") and len(pv.righe(c, rev)) == 2

    a = pv.anteprima_accettazione(c, pid)
    assert a["commessa"] is None and a["dopo"]["valore_previsto"] == 2862
    assert c.execute("SELECT COUNT(*) FROM commesse").fetchone()[0] == 0        # anteprima: nulla cambia
    cid = pv.accetta(c, pid)
    co = c.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
    assert (co["stato"], co["valore_previsto"], co["costo_previsto"], co["manodopera_prevista"]) == \
        ("accettata", 2862, 1800, 300)
    assert pv.preventivo(c, pid)["stato"] == "accettato"
    ce = cm.conto_economico(c, cid)
    assert ce["previsto"]["margine"] == 762 and ce["previsto"]["manodopera_da"] == "preventivo"


def test_sincro_uid_e_eliminazioni(tmp_path):
    c = connetti(tmp_path / "t.db")
    pid = pv.crea(c, cliente="X")
    r = c.execute("SELECT uid, modificato_il FROM preventivi WHERE id = ?", (pid,)).fetchone()
    assert len(r["uid"]) == 32 and r["modificato_il"]
    c.execute("UPDATE preventivi SET modificato_il = '2000-01-01' WHERE id = ?", (pid,))
    c.execute("UPDATE preventivi SET oggetto = 'nuovo' WHERE id = ?", (pid,))
    assert c.execute("SELECT modificato_il FROM preventivi").fetchone()[0] > "2020"
    pv.elimina(c, pid)
    assert c.execute("SELECT tabella, uid FROM eliminazioni").fetchall()[-1][1] == r["uid"]


def test_pagine_preventivi_e_vista_fattura(tmp_path):
    cl = crea_app(tmp_path / "t.db").test_client()
    r = cl.post("/preventivi", data={"cliente": "Bianchi", "oggetto": "Zanzariere", "iva_pct": "22"},
                follow_redirects=True)
    h = r.get_data(as_text=True)
    assert "Preventivo creato" in h and "Voci del preventivo" in h
    dati = {"azione": "aggiungi", "n_tipo": "materiale", "n_desc": "Zanzariera", "n_q": "2", "n_um": "pz",
            "n_costo": "80", "n_prezzo": "130,50", "iva_pct": "22", "sconto_pct": "0", "validita_giorni": "30"}
    h = cl.post("/preventivi/1", data=dati, follow_redirects=True).get_data(as_text=True)
    assert "Riga aggiunta" in h and "€ 261,00" in h
    assert "Preventivo n. P1/" in cl.get("/preventivi/1/stampa").get_data(as_text=True)
    h = cl.get("/preventivi/1/accetta").get_data(as_text=True)
    assert "Controlla prima di confermare" in h
    h = cl.post("/preventivi/1/accetta", data={"azione": "conferma"}, follow_redirects=True).get_data(as_text=True)
    assert "Preventivo accettato" in h and "Conto economico" in h
    assert cl.get("/fatture/99/vista").status_code == 302


def test_aliquote_iva_tabella_e_preventivo(tmp_path):
    c = connetti(tmp_path / "t.db")
    al = pv.aliquote(c)
    assert [a["pct"] for a in al] == [22, 10, 4, 0] and "104" in al[2]["condizione"]
    dieci = al[1]["id"]
    pid = pv.crea(c, cliente="X", aliquota_id=dieci)
    assert pv.preventivo(c, pid)["iva_pct"] == 10 and "abitazioni" in pv.preventivo(c, pid)["iva_descrizione"]
    pv.salva_aliquota(c, {"pct": 9, "descrizione": "cambiata", "valida_al": "2026-01-31"}, dieci)
    assert pv.preventivo(c, pid)["iva_pct"] == 10                    # il preventivo resta com'era
    assert dieci not in [a["id"] for a in pv.aliquote(c, "2026-06-01")]  # scaduta: non si propone piu'
    cl = crea_app(tmp_path / "t.db").test_client()
    assert "Aliquote IVA" in cl.get("/impostazioni/iva").get_data(as_text=True)
    r = cl.post("/impostazioni/iva", data={"pct": "4", "descrizione": "Legge 104 dal 2027", "valida_dal": "2027-01-01"},
                follow_redirects=True)
    assert "Legge 104 dal 2027" in r.get_data(as_text=True)
    h = cl.get(f"/preventivi/{pid}").get_data(as_text=True)
    assert "cambiata" in h                                            # quella scelta resta visibile
