import io

from openpyxl import load_workbook

from gestionale import bilancio as b
from gestionale import commesse as cm
from gestionale import storico as st
from gestionale.db import connetti
from gestionale.web import crea_app


def test_storico_registra_modifiche(tmp_path):
    c = connetti(tmp_path / "t.db")
    assert st.conteggio(c) == 0                       # i dati iniziali non sono "modifiche"
    cid = cm.crea(c, "1/2026", cliente="Rossi")
    cm.aggiorna(c, cid, {"cliente": "Rossi Mario", "valore_previsto": 1000.5})
    cm.cambia_stato(c, cid, "accettata")
    eventi = st.elenco(c, tabella="commesse", riga_id=cid)
    assert [e["azione"] for e in eventi] == ["Modificato", "Modificato", "Inserito"]
    assert ("Cliente", "Rossi", "Rossi Mario") in eventi[1]["diff"]
    assert eventi[0]["diff"] == [("Stato", "richiesta", "accettata")]
    connetti(tmp_path / "t.db")                       # riaprire non crea eventi ne' rifa' i trigger
    assert len(st.elenco(c)) == 3
    c.execute("DELETE FROM commesse_stati")
    c.execute("DELETE FROM commesse WHERE id = ?", (cid,))
    c.commit()
    e = st.elenco(c, azione="D")[0]
    assert e["cosa"] == "Commessa" and "1/2026" in e["etichetta"] and e["link"] is None
    assert st.elenco(c, q="Rossi Mario") and not st.elenco(c, q="Bianchi")


def test_report_pdf_ed_excel(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    cid = cm.crea(c, "7/2026", cliente="Verdi", valore_previsto=10000)
    cm.aggiorna(c, cid, {"cliente": "Verdi", "valore_previsto": 10000, "costo_previsto": 6000})
    lavori = b._cat_id(c, "Lavori e forniture (fatture emesse)", "entrata", "Ricavi")
    b.registra(c, data="2026-03-02", categoria_id=lavori, importo=6100, iva_pct=22, commessa_id=cid)
    pagina = cl.get("/riepilogo/report?dal=2026-01-01&al=2026-12-31").get_data(as_text=True)
    assert "Andamento dal 01/01/2026 al 31/12/2026" in pagina and "7/2026" in pagina and "5.000,00" in pagina
    wb = load_workbook(io.BytesIO(cl.get("/riepilogo/report?dal=2026-01-01&al=2026-12-31&excel=1").data))
    assert wb.sheetnames == ["Sintesi", "Mesi", "Gruppi di lavoro", "Commesse", "Voci"]
    assert wb["Commesse"]["A2"].value == "7/2026"
    pagina = cl.get("/commesse/report?stato=tutte").get_data(as_text=True)
    assert "4.000,00" in pagina and "5.000,00" in pagina          # margine previsto, fatturato
    wb = load_workbook(io.BytesIO(cl.get("/commesse/report?stato=tutte&excel=1").data))
    riga = [x.value for x in wb["Commesse"][2]]
    assert riga[0] == "7/2026" and 4000 in riga and 5000 in riga
    assert cl.get(f"/impostazioni/storico?tabella=commesse&riga={cid}").status_code == 200


def test_storico_registra_chi_ha_fatto_la_modifica(tmp_path):
    from gestionale import materiali as m
    from gestionale import storico as st
    from gestionale.db import connetti, imposta_chi, nome_pc
    from gestionale.web import crea_app
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    cl.post("/articoli/nuovo", data={"codice": "X1", "famiglia": "altro", "um": "pz"})
    cl.post("/articoli/nuovo", data={"codice": "X2", "famiglia": "altro", "um": "pz"},
            environ_base={"REMOTE_ADDR": "192.168.1.50"},
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 14)"})
    c = connetti(tmp_path / "t.db")
    chi = {r["dispositivo"] for r in c.execute("SELECT dispositivo FROM storico WHERE tabella = 'articoli'")}
    assert nome_pc() in chi
    imposta_chi("Mario", "PC-UFFICIO")              # pronto per i profili utente
    m.nuovo_articolo(c, codice="X3")
    r = c.execute("SELECT utente, dispositivo FROM storico ORDER BY id DESC LIMIT 1").fetchone()
    assert (r["utente"], r["dispositivo"]) == ("Mario", "PC-UFFICIO")
    assert st.elenco(c, chi="PC-UFFICIO")[0]["utente"] == "Mario"
    imposta_chi()
