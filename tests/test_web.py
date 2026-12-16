import io
from pathlib import Path

import pytest

from gestionale.db import connetti
from gestionale.web import crea_app


@pytest.fixture
def client(tmp_path):
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    return app.test_client()


def test_pagine_vuote(client):
    for url in ("/", "/importa", "/articoli", "/magazzino", "/commesse"):
        assert client.get(url).status_code == 200, url


def test_flusso_completo(client):
    pdf = Path("/mnt/user-data/uploads/InventarioPMI/input/Distinta materiale.pdf")
    if not pdf.exists():
        pytest.skip("PDF di esempio non disponibile")
    r = client.post("/importa", data={"tipo": "distinta", "file": (io.BytesIO(pdf.read_bytes()), pdf.name)},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "36 righe" in r.get_data(as_text=True)
    listino = b"codice;prezzo;um\n402.001.01;0,55;pz\nR72C758;9,80;kg\n"
    r = client.post("/importa", data={"tipo": "listino", "valido_dal": "2026-01-01", "fornitore": "OS",
                                      "file": (io.BytesIO(listino), "listino.csv")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "2 prezzi importati" in r.get_data(as_text=True)
    client.post("/magazzino/nuovo", data={"codice": "SEDE"})
    r = client.post("/magazzino/movimento", data={"tipo": "carico", "codice": "402.001.01",
                    "quantita": "200", "magazzino": "SEDE", "data": "2026-02-01"}, follow_redirects=True)
    assert "Movimento registrato" in r.get_data(as_text=True)
    r = client.get("/magazzino?vista=inventario&data=2026-12-31")
    assert "110,00" in r.get_data(as_text=True)
    r = client.get("/commesse/1?data=2026-09-24")
    testo = r.get_data(as_text=True)
    assert "Commessa 2421/2026" in testo and "1.048,98" in testo   # 107,039 kg * 9,80
    assert client.get("/commesse/1/excel").status_code == 200
    assert client.get("/articoli/1").status_code == 200


def test_strumenti_esporta_e_importa_database(tmp_path):
    import sqlite3
    app = crea_app(tmp_path / "a" / "t.db")
    cl = app.test_client()
    cl.post("/magazzino/nuovo", data={"codice": "SEDE"})
    h = cl.get("/impostazioni").get_data(as_text=True)
    assert "Dati della ditta" in h and 'class="attivo">Dati dell&#39;azienda' in h      # si apre sulla prima voce
    assert "Condividi o sposta il database" in cl.get("/impostazioni/backup").get_data(as_text=True)
    r = cl.get("/impostazioni/esporta")
    dati = r.data
    assert r.status_code == 200 and dati.startswith(b"SQLite format 3")
    assert cl.get("/impostazioni/esporta?con_file=1").data[:2] == b"PK"
    # un altro PC: database vuoto, importa il file
    app2 = crea_app(tmp_path / "b" / "t.db")
    cl2 = app2.test_client()
    r = cl2.post("/impostazioni/importa", data={"file": (io.BytesIO(b"non sono un db"), "x.db")},
                 content_type="multipart/form-data", follow_redirects=True)
    assert "non è un database" in r.get_data(as_text=True)
    r = cl2.post("/impostazioni/importa", data={"file": (io.BytesIO(dati), "g.db")}, content_type="multipart/form-data")
    h = r.get_data(as_text=True)
    assert "Sostituire i dati" in h
    import re
    token = re.search(r"/impostazioni/importa/(tmp\w+)", h).group(1)
    cl2.post(f"/impostazioni/importa/{token}", data={"azione": "annulla"})
    c = sqlite3.connect(tmp_path / "b" / "t.db")
    assert c.execute("SELECT COUNT(*) FROM magazzini").fetchone()[0] == 0
    r = cl2.post("/impostazioni/importa", data={"file": (io.BytesIO(dati), "g.db")}, content_type="multipart/form-data")
    token = re.search(r"/impostazioni/importa/(tmp\w+)", r.get_data(as_text=True)).group(1)
    r = cl2.post(f"/impostazioni/importa/{token}", data={"azione": "conferma"}, follow_redirects=True)
    assert "Database importato" in r.get_data(as_text=True)
    assert c.execute("SELECT codice FROM magazzini").fetchone()[0] == "SEDE"
    assert list((tmp_path / "b" / "copie_sicurezza").glob("*.db"))


def test_zip_con_file_e_condividi(tmp_path):
    import re
    app = crea_app(tmp_path / "a" / "dati" / "t.db")
    app.config["TESTING"] = True
    cl = app.test_client()
    from tests.test_fatture import XML
    r = cl.post("/fatture/importa", data={"file": (io.BytesIO(XML), "f.xml")}, content_type="multipart/form-data")
    from tests.test_fatture import _campi
    url = r.location
    d = _campi(cl.get(url).get_data(as_text=True)); d["azione"] = "salva"
    cl.post(url, data=d)
    z = cl.get("/impostazioni/esporta?con_file=1").data
    r = cl.post("/impostazioni/condividi", data={"con_file": "1"}, follow_redirects=True)
    assert "File pronto" in r.get_data(as_text=True)
    assert list((tmp_path / "a" / "output" / "da_condividere").glob("*.zip"))
    app2 = crea_app(tmp_path / "b" / "dati" / "t.db")
    cl2 = app2.test_client()
    h = cl2.post("/impostazioni/importa", data={"file": (io.BytesIO(z), "g.zip")},
                 content_type="multipart/form-data").get_data(as_text=True)
    token = re.search(r"/impostazioni/importa/(tmp\w+)", h).group(1)
    r = cl2.post(f"/impostazioni/importa/{token}", data={"azione": "conferma"}, follow_redirects=True)
    assert "Ripristinati anche 1 file" in r.get_data(as_text=True)
    import shutil
    shutil.rmtree(tmp_path / "a")              # il PC di partenza non c'e' piu'
    r = cl2.get("/fatture/1/file")
    assert r.status_code == 200 and r.data == XML


def test_file_fattura_percorsi_relativi_alla_cartella_del_programma(tmp_path, monkeypatch):
    """I percorsi si salvano relativi alla cartella del programma (dati/archivio_file/...), si aprono
    da qualunque cartella di avvio, e quelli vecchi (assoluti, con le \\) vengono convertiti."""
    (tmp_path / "dati" / "archivio_file" / "x").mkdir(parents=True)
    (tmp_path / "dati" / "archivio_file" / "x" / "f.pdf").write_bytes(b"%PDF-1.4 prova")
    c = connetti(tmp_path / "dati" / "g.db")
    for perc in ("dati\\archivio_file\\x\\f.pdf", "D:\\Vecchio PC\\dati\\archivio_file\\x\\f.pdf"):
        c.execute("INSERT INTO fatture (tipo, numero, data, file_nome, file_percorso) VALUES "
                  "('acquisto', ?, '2026-12-01', 'f.pdf', ?)", (perc[:5], perc))
    c.commit()
    monkeypatch.chdir(tmp_path.parent)                  # avviato da un'altra cartella
    cl = crea_app(tmp_path / "dati" / "g.db").test_client()
    assert [r[0] for r in c.execute("SELECT file_percorso FROM fatture")] == ["dati/archivio_file/x/f.pdf"] * 2
    for fid in (1, 2):
        r = cl.get(f"/fatture/{fid}/file")
        assert r.status_code == 200 and r.data.startswith(b"%PDF")


def test_pagina_errore_registro_copia_automatica_e_file_doppio(tmp_path):
    app = crea_app(tmp_path / "dati" / "g.db")
    assert list((tmp_path / "dati" / "copie_sicurezza").glob("automatica_*.db"))

    @app.route("/rotta-che-sbaglia")
    def sbaglia():
        raise RuntimeError("prova")
    cl = app.test_client()
    assert "non esiste" in cl.get("/pagina-che-non-c-e").get_data(as_text=True)
    r = cl.get("/rotta-che-sbaglia")
    assert r.status_code == 500 and "RuntimeError: prova" in r.get_data(as_text=True)
    assert "RuntimeError" in (tmp_path / "dati" / "errori.log").read_text(encoding="utf-8")

    from tests.test_fatture import XML
    for _ in range(2):
        cl.post("/fatture/importa", data={"file": (io.BytesIO(XML), "f.xml")}, content_type="multipart/form-data")
    assert len(list((tmp_path / "dati" / "archivio_file").glob("*/f.xml"))) == 1


def test_impostazioni_solo_configurazione_e_sistema(tmp_path):
    cl = crea_app(tmp_path / "dati" / "g.db").test_client()
    h = cl.get("/impostazioni/sistema").get_data(as_text=True)
    assert "Cartelle del gestionale" in h and "copie_sicurezza" in h and ">Fornitori</a>" not in h.split("menu-lat")[1][:2500]
    h = cl.post("/impostazioni/sistema", data={"copie_automatiche": "30"}, follow_redirects=True).get_data(as_text=True)
    assert "ultime 30 copie" in h


def test_logo_predefinito_e_personale(tmp_path):
    from PIL import Image
    cl = crea_app(tmp_path / "dati" / "g.db").test_client()
    r = cl.get("/logo")
    assert r.status_code == 200 and r.data[:4] == b"\x89PNG"
    img = Image.new("RGB", (200, 80), "white")
    for x in range(40, 160):
        for y in range(30, 50):
            img.putpixel((x, y), (20, 20, 20))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    h = cl.post("/fatture/ditta", data={"torna": "/impostazioni/ditta", "logo": (io.BytesIO(buf.getvalue()), "l.png")},
                content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "Logo aggiornato" in h
    nuovo = Image.open(tmp_path / "dati" / "logo.png")
    assert nuovo.size == (120, 20) and nuovo.getpixel((5, 5))[:3] == (255, 255, 255)   # ritagliato e chiaro
    cl.post("/fatture/ditta", data={"torna": "/", "logo_predefinito": "1"})
    assert not (tmp_path / "dati" / "logo.png").exists()


def test_assistenza_salva_segnalazione_e_mailto(tmp_path):
    cl = crea_app(tmp_path / "dati" / "g.db").test_client()
    assert cl.post("/assistenza", data={"messaggio": ""}).status_code == 400
    j = cl.post("/assistenza", data={"tipo": "Problema", "messaggio": "Non si apre", "pagina": "/fatture"}).get_json()
    assert j["ok"] and j["mailto"] is None and "Pagina: /fatture" in open(j["file"], encoding="utf-8").read()
    cl.post("/impostazioni/sistema", data={"assistenza_email": "aiuto@example.com", "assistenza_telefono": "123"})
    j = cl.post("/assistenza", data={"messaggio": "ciao"}).get_json()
    assert j["mailto"].startswith("mailto:aiuto@example.com?subject=")
    h = cl.get("/impostazioni/sistema").get_data(as_text=True)
    assert "Contattaci · segnala un problema" in h and "aiuto@example.com" in h


def test_nome_ditta_nella_barra(client):
    assert b'alt="BCI PMI"' in client.get("/").data
    client.post("/fatture/ditta", data={"ditta_nome_breve": "SBF Serramenti", "torna": "/strumenti"})
    pagina = client.get("/").data.decode()
    assert '<span class="nome-ditta">SBF Serramenti</span>' in pagina and 'alt="SBF Serramenti"' not in pagina
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (60, 20), "black").save(buf, "PNG")
    client.post("/fatture/ditta", data={"torna": "/strumenti", "logo": (io.BytesIO(buf.getvalue()), "logo.png")},
                content_type="multipart/form-data")
    pagina = client.get("/").data.decode()
    assert 'alt="SBF Serramenti"' in pagina and 'class="nome-ditta"' not in pagina   # con il logo, solo il logo


def test_fattura_collegata_dalla_pagina(tmp_path):
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    ids = [c.execute("INSERT INTO fatture (tipo, tipo_documento, numero, data, controparte, imponibile, totale) "
                     "VALUES ('vendita', 'TD01', ?, ?, 'Rossi', 100, 122)", (n, d)).lastrowid
           for n, d in (("10", "2026-01-01"), ("11", "2026-02-01"))]
    c.commit()
    pag = cl.get(f"/fatture/{ids[1]}").get_data(as_text=True)
    assert "Fatture collegate" in pag and "10 del 01/01/2026" in pag
    pag = cl.post(f"/fatture/{ids[1]}/collega", data={"altra_id": ids[0], "tipo": "integrazione",
                                                      "stessa_commessa": "1"}, follow_redirects=True).get_data(as_text=True)
    assert "Tutto il lavoro" in pag and "200,00" in pag
    assert "Tutto il lavoro" in cl.get(f"/fatture/{ids[0]}").get_data(as_text=True)
    assert "🔗" in cl.get("/fatture").get_data(as_text=True)


def test_ripristino_tiene_le_modifiche_scelte(tmp_path):
    import re
    app = crea_app(tmp_path / "dati" / "g.db")
    cl = app.test_client()
    c = connetti(tmp_path / "dati" / "g.db")
    c.execute("INSERT INTO fornitori (nome) VALUES ('Primo')"); c.commit()
    vecchio = cl.get("/impostazioni/esporta").data
    c.execute("INSERT INTO fornitori (nome) VALUES ('Secondo')")
    c.execute("INSERT INTO clienti (nome) VALUES ('Bianchi')"); c.commit()
    h = cl.post("/impostazioni/importa", data={"file": (io.BytesIO(vecchio), "g.db")},
                content_type="multipart/form-data").get_data(as_text=True)
    assert "Fatte qui dopo il file (2)" in h and "Fornitore · Secondo" in h
    token = re.search(r"/impostazioni/importa/(tmp\w+)", h).group(1)
    chiave = re.search(r'name="tieni" value="(fornitori:\w+)"', h).group(1)
    r = cl.post(f"/impostazioni/importa/{token}", data={"azione": "conferma", "con_delta": "1", "tieni": [chiave]},
                follow_redirects=True)
    assert "Tenute 1 modifiche" in r.get_data(as_text=True)
    assert [x[0] for x in c.execute("SELECT nome FROM fornitori ORDER BY id")] == ["Primo", "Secondo"]
    assert c.execute("SELECT COUNT(*) FROM clienti").fetchone()[0] == 0
    # dalla copia di sicurezza appena fatta: Bianchi torna come differenza da tenere
    copia = next((tmp_path / "dati" / "copie_sicurezza").glob("prima_di_import_*.db")).name
    h = cl.post(f"/impostazioni/copie/{copia}/ripristina").get_data(as_text=True)
    assert "Importa database" in h


def test_storico_prezzi_modifica_elimina_e_fornitore(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    from gestionale import servizi as s
    aid = c.execute("INSERT INTO articoli (codice, descrizione, famiglia, um) VALUES ('X1', 'Vite', 'accessorio', 'pz')").lastrowid
    s.aggiungi_prezzo(c, "X1", 1.0, "pz", "2026-01-01", fornitore="Pippo")
    s.aggiungi_prezzo(c, "X1", 2.0, "pz", "2026-02-01", fornitore="Vero Srl")
    car = c.execute("INSERT INTO caricamenti (tipo, data_riferimento) VALUES ('fattura', '2026-03-01')").lastrowid
    c.execute("INSERT INTO fatture (tipo, numero, data, totale, caricamento_id) VALUES ('acquisto', 'F1', '2026-03-01', 3, ?)", (car,))
    s.aggiungi_prezzo(c, "X1", 3.0, "pz", "2026-03-01", caricamento_id=car)
    c.commit()
    ids = {r["prezzo"]: r["id"] for r in c.execute("SELECT id, prezzo FROM prezzi")}
    h = cl.get(f"/articoli/{aid}").get_data(as_text=True)
    assert "✎" in h and "Viene dalla fattura F1" in h
    # correzione di una riga manuale
    cl.post(f"/articoli/{aid}", data={"azione": "storico_prezzi", "pid": [ids[2.0]], f"prezzo_{ids[2.0]}": "2,5",
                                      f"um_{ids[2.0]}": "pz", f"dal_{ids[2.0]}": "2026-02-01", f"forn_{ids[2.0]}": "Vero Srl"})
    assert c.execute("SELECT prezzo FROM prezzi WHERE id = ?", (ids[2.0],)).fetchone()[0] == 2.5
    # quella della fattura no
    r = cl.post(f"/articoli/{aid}", data={"azione": "storico_prezzi", "elimina_prezzo": ids[3.0]}, follow_redirects=True)
    assert "si toglie eliminando o correggendo la fattura" in r.get_data(as_text=True)
    # tolgo Pippo: propone di eliminare il fornitore
    r = cl.post(f"/articoli/{aid}", data={"azione": "storico_prezzi", "elimina_prezzo": ids[1.0]}, follow_redirects=True)
    assert "non ha più prezzi né fatture" in r.get_data(as_text=True)
    pippo = c.execute("SELECT id FROM fornitori WHERE nome = 'Pippo'").fetchone()[0]
    cl.post(f"/articoli/{aid}", data={"azione": "elimina_fornitore", "fornitore_id": pippo})
    assert c.execute("SELECT COUNT(*) FROM fornitori WHERE nome = 'Pippo'").fetchone()[0] == 0
    # un fornitore con prezzi non si elimina
    vero = c.execute("SELECT id FROM fornitori WHERE nome = 'Vero Srl'").fetchone()[0]
    c.execute("UPDATE fatture SET fornitore_id = ?", (vero,)); c.commit()
    r = cl.post(f"/fornitori/{vero}", data={"azione": "elimina"}, follow_redirects=True)
    assert "si può solo disattivare" in r.get_data(as_text=True)
    # storico vuoto: niente matita
    aid2 = c.execute("INSERT INTO articoli (codice, descrizione, famiglia, um) VALUES ('X2', 'Dado', 'accessorio', 'pz')").lastrowid
    c.commit()
    assert "✎" not in cl.get(f"/articoli/{aid2}").get_data(as_text=True)


def test_elimina_fornitore_con_i_suoi_prodotti(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    from gestionale import servizi as s
    for cod in ("A", "B", "C"):
        c.execute("INSERT INTO articoli (codice, descrizione, famiglia, um) VALUES (?, 'x', 'accessorio', 'pz')", (cod,))
    s.aggiungi_prezzo(c, "A", 1, "pz", "2026-01-01", fornitore="Pippo")
    s.aggiungi_prezzo(c, "B", 1, "pz", "2026-01-01", fornitore="Pippo")
    s.aggiungi_prezzo(c, "B", 2, "pz", "2026-02-01", fornitore="Pluto")
    s.aggiungi_prezzo(c, "C", 1, "pz", "2026-01-01", fornitore="Pippo")
    pippo = c.execute("SELECT id FROM fornitori WHERE nome = 'Pippo'").fetchone()[0]
    c.execute("UPDATE articoli SET fornitore_id = ?", (pippo,))
    cid = c.execute("SELECT id FROM articoli WHERE codice = 'C'").fetchone()[0]
    mag = c.execute("INSERT INTO magazzini (codice) VALUES ('SEDE')").lastrowid
    c.execute("INSERT INTO movimenti (articolo_id, magazzino_id, tipo, quantita, data) VALUES (?, ?, 'carico', 1, '2026-01-02')", (cid, mag))
    c.commit()
    h = cl.get(f"/fornitori/{pippo}").get_data(as_text=True)
    assert "Articoli eliminati" in h and "Articoli disattivati" in h and "→ Pluto" in h
    r = cl.post(f"/fornitori/{pippo}", data={"azione": "elimina"}, follow_redirects=True).get_data(as_text=True)
    assert "1 articolo eliminato" in r
    rest = {x["codice"]: x for x in c.execute("SELECT a.codice, a.attivo, f.nome FROM articoli a LEFT JOIN fornitori f ON f.id = a.fornitore_id")}
    assert set(rest) == {"B", "C"} and rest["B"]["nome"] == "Pluto" and rest["C"]["attivo"] == 0
    assert c.execute("SELECT COUNT(*) FROM prezzi").fetchone()[0] == 1


def test_accesso_dalla_rete_con_pin(tmp_path):
    app = crea_app(tmp_path / "dati" / "g.db")
    locale = app.test_client()
    fuori = app.test_client()
    fuori.environ_base["REMOTE_ADDR"] = "192.168.1.50"
    assert fuori.get("/").status_code == 403                       # spento di base
    assert "Accendi" in locale.get("/impostazioni/rete").get_data(as_text=True)
    locale.post("/impostazioni/sistema", data={"rete": "accendi"})
    c = connetti(tmp_path / "dati" / "g.db")
    pin = c.execute("SELECT valore FROM impostazioni WHERE chiave = 'rete_pin'").fetchone()[0]
    assert len(pin) == 6 and pin in locale.get("/impostazioni/rete").get_data(as_text=True)
    r = fuori.get("/fatture")
    assert r.status_code == 302 and "/accesso" in r.headers["Location"]
    assert "PIN sbagliato" in fuori.post("/accesso", data={"pin": "000000" if pin != "000000" else "111111"}).get_data(as_text=True)
    r = fuori.post("/accesso", data={"pin": pin, "dopo": "/fatture"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/fatture")
    assert fuori.get("/fatture").status_code == 200
    locale.post("/impostazioni/sistema", data={"rete": "pin"})          # nuovo PIN: va reinserito
    assert fuori.get("/fatture").status_code == 302
    assert (tmp_path / "dati" / ".chiave_sessioni").exists()
    altro = app.test_client()
    altro.environ_base["REMOTE_ADDR"] = "192.168.1.51"
    locale.post("/impostazioni/sistema", data={"rete": "senza_pin"})      # modalita' sviluppo
    assert altro.get("/fatture").status_code == 200
    locale.post("/impostazioni/sistema", data={"rete": "con_pin"})
    assert altro.get("/fatture").status_code == 302


def test_carica_preventivo_da_pdf(tmp_path):
    from gestionale import preventivi_import as pi
    righe = [[{"top": 370, "sx": "DETTAGLI", "dx": "IMPORTO"},
              {"top": 404, "sx": "Portone in alluminio argento", "dx": ""},
              {"top": 416, "sx": "", "dx": "€1.800 +iva cad 2"},
              {"top": 419, "sx": "spazzolato, con vetro", "dx": ""},
              {"top": 434, "sx": "44.2/16gas caldo/33.1", "dx": ""},
              {"top": 463, "sx": "Tapparelle in pvc", "dx": "650€ +iva"},
              {"top": 493, "sx": "Riparazioni", "dx": ""},
              {"top": 506, "sx": "Zanzariera laterale", "dx": "€90+iva cad 1"},
              {"top": 540, "sx": "Tempi di consegna 2 mesi", "dx": ""},
              {"top": 570, "sx": "Pagamento", "dx": ""},
              {"top": 585, "sx": "Anticipo 40%", "dx": ""}]]
    r = pi.leggi_testo(righe, "Preventivo per Mirco portone.pdf")
    assert r["cliente"] == "Mirco" and r["oggetto"] == "portone"
    assert [(v["quantita"], v["prezzo"]) for v in r["voci"]] == [(2, 1800), (1, 650), (1, 90)]
    assert r["voci"][0]["descrizione"].startswith("Portone in alluminio argento spazzolato")
    assert r["voci"][1]["descrizione"] == "Tapparelle in pvc"
    assert r["voci"][2]["descrizione"] == "Riparazioni: Zanzariera laterale"
    assert "Tempi di consegna 2 mesi" in r["condizioni"]
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    dati = {"azione": "salva", "n": "1", "p0_carica": "1", "p0_file": "x.pdf", "p0_numero": "P9/2026",
            "p0_data": "2026-11-30", "p0_cliente": "Mirco", "p0_oggetto": "portone", "p0_stato": "inviato",
            "p0_nv": "2", "p0_v0_descr": "Portone", "p0_v0_q": "2", "p0_v0_prezzo": "1.800,00",
            "p0_v1_descr": "", "p0_condizioni": "Tempi di consegna 2 mesi"}
    r = cl.post("/preventivi/carica", data=dati, follow_redirects=True).get_data(as_text=True)
    assert "Preventivo caricato" in r
    c = connetti(tmp_path / "t.db")
    p = c.execute("SELECT * FROM preventivi").fetchone()
    assert p["numero"] == "P9/2026" and p["stato"] == "inviato" and p["condizioni"] == "Tempi di consegna 2 mesi"
    assert c.execute("SELECT quantita * prezzo_unitario FROM righe_preventivo").fetchone()[0] == 3600
    cid = c.execute("SELECT id FROM clienti WHERE nome = 'Mirco'").fetchone()[0]      # creato dal preventivo
    pag = cl.get(f"/clienti/{cid}").get_data(as_text=True)
    assert "P9/2026" in pag and "Nessuna commessa" in pag


def test_bilancio_dove_vanno_i_soldi_segue_filtri_e_avvisa_periodo(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    usc = c.execute("SELECT id FROM categorie_bilancio WHERE tipo = 'uscita' LIMIT 1").fetchone()[0]
    ent = c.execute("SELECT id FROM categorie_bilancio WHERE tipo = 'entrata' LIMIT 1").fetchone()[0]
    for cat, imp in ((usc, "100"), (ent, "300")):
        cl.post("/bilancio/movimento", data={"data": "2026-03-05", "categoria_id": cat, "importo": imp,
                                             "pagato": "1", "anno": "2026", "mese": "3", "conferma_doppione": "1"})
    tutto = cl.get("/bilancio?anno=2026&mese=3").get_data(as_text=True)
    solo = cl.get("/bilancio?anno=2026&mese=3&tipo=entrata").get_data(as_text=True)
    box = lambda h: h.split('data-zona="dove-soldi"')[1].split("Andamento")[0]
    assert "100,00" in box(tutto) and "100,00" not in box(solo) and "con i filtri" in box(solo)
    r = cl.post("/bilancio/movimento", data={"data": "2026-05-01", "categoria_id": usc, "importo": "5", "anno": "2026",
                                             "mese": "3", "conferma_doppione": "1"}, follow_redirects=True)
    assert "fuori dal periodo" in r.get_data(as_text=True)


def test_server_waitress_e_ritorno_al_vecchio(monkeypatch):
    from gestionale import server
    monkeypatch.delenv("GESTIONALE_SERVER", raising=False)
    try:
        import waitress  # noqa: F401
        assert server.usa_waitress()
    except ImportError:
        assert not server.usa_waitress()
    monkeypatch.setenv("GESTIONALE_SERVER", "flask")
    assert not server.usa_waitress() and server.nome().startswith("Flask")


def test_articoli_pannello_laterale_e_senza_prezzo(client):
    from gestionale import materiali as m
    with client.application.app_context():
        c = connetti(client.application.config["DB"])
        a1 = m.nuovo_articolo(c, codice="MAN1", descrizione="Maniglia", prezzo=12.5, fornitore="Uno")
        a2 = m.nuovo_articolo(c, codice="CER1", descrizione="Cerniera")
        c.close()
    h = client.get("/articoli").get_data(as_text=True)
    assert f'data-pannello="{a1}"' in h and "Senza prezzo" in h
    h = client.get("/articoli?prezzo=manca").get_data(as_text=True)
    assert "CER1" in h and "MAN1" not in h
    p = client.get(f"/articoli/{a1}/pannello?torna=/articoli?pannello={a1}").get_data(as_text=True)
    assert "Apri dettaglio" in p and f"/articoli/{a1}" in p and "12,50" in p
    r = client.post(f"/articoli/{a2}", data={"azione": "anagrafica", "descrizione": "Cerniera 3D", "famiglia": "accessorio",
                                            "um": "pz", "scorta_minima": "4", "torna": f"/articoli?pannello={a2}"})
    assert r.status_code == 302 and r.headers["Location"].endswith(f"/articoli?pannello={a2}")
    r = client.post(f"/articoli/{a2}", data={"azione": "prezzo", "prezzo": "3,20", "um_prezzo": "pz",
                                            "valido_dal": "2026-01-01", "torna": "//sito-esterno.it"})
    assert r.headers["Location"].endswith(f"/articoli/{a2}")           # niente redirect fuori dal gestionale
    with client.application.app_context():
        c = connetti(client.application.config["DB"])
        a = c.execute("SELECT descrizione, scorta_minima FROM articoli WHERE id = ?", (a2,)).fetchone()
        assert (a[0], a[1]) == ("Cerniera 3D", 4)
    assert client.get("/articoli/9999/pannello").status_code == 404


def test_articoli_modifica_di_gruppo_solo_campi_toccati(client):
    from gestionale import materiali as m
    with client.application.app_context():
        c = connetti(client.application.config["DB"])
        ids = [m.nuovo_articolo(c, codice=f"G{i}", descrizione=f"Art {i}", gruppo=g, ricarico_tipo="pct",
                                ricarico_valore=v) for i, (g, v) in enumerate([("Ferramenta", 30), ("Viti", 40), ("Viti", 30)])]
        c.execute("UPDATE articoli SET scorta_minima = 5 WHERE id = ?", (ids[0],)); c.commit()
        prima = c.execute("SELECT COUNT(*) FROM storico WHERE tabella = 'articoli' AND azione = 'U'").fetchone()[0]
        c.close()
    h = client.get("/articoli/gruppo?" + "&".join(f"ids={i}" for i in ids)).get_data(as_text=True)
    assert "Modifica 3 articoli" in h and "(valori diversi)" in h and "Apri dettaglio" not in h
    assert client.get(f"/articoli/gruppo?ids={ids[0]}").status_code == 400          # serve piu' di un articolo
    r = client.post("/articoli/gruppo", data={"ids": ids, "campi": ["scorta_minima", "iva_pct"], "scorta_minima": "2,5",
                                             "iva_pct": "10", "gruppo": "IGNORATO", "torna": "/articoli?q=G"})
    assert r.headers["Location"].endswith("/articoli?q=G")
    with client.application.app_context():
        c = connetti(client.application.config["DB"])
        rr = c.execute("SELECT gruppo, ricarico_valore, scorta_minima, iva_pct, descrizione FROM articoli "
                       "WHERE codice LIKE 'G%' ORDER BY codice").fetchall()
        assert [tuple(x) for x in rr] == [("Ferramenta", 30, 2.5, 10, "Art 0"), ("Viti", 40, 2.5, 10, "Art 1"),
                                          ("Viti", 30, 2.5, 10, "Art 2")]
        n_storico = c.execute("SELECT COUNT(*) FROM storico WHERE tabella = 'articoli' AND azione = 'U'").fetchone()[0]
        assert n_storico - prima == 3                       # una riga di storico per articolo
        c.close()
    # valore non valido: nessun articolo cambia
    client.post("/articoli/gruppo", data={"ids": ids, "campi": ["scorta_minima", "gruppo"], "scorta_minima": "-1",
                                         "gruppo": "Nuovo"})
    with client.application.app_context():
        c = connetti(client.application.config["DB"])
        assert c.execute("SELECT COUNT(*) FROM articoli WHERE gruppo = 'Nuovo'").fetchone()[0] == 0


def test_richieste_da_altri_siti_bloccate(client):
    r = client.post("/magazzino/nuovo", data={"codice": "X"}, headers={"Origin": "https://sito-cattivo.example"})
    assert r.status_code == 403 and "Richiesta bloccata" in r.get_data(as_text=True)
    r = client.post("/magazzino/nuovo", data={"codice": "X"}, headers={"Origin": "null"})
    assert r.status_code == 403
    r = client.post("/magazzino/nuovo", data={"codice": "OK1"}, headers={"Origin": "http://localhost"})
    assert r.status_code == 302                                     # stessa origine: passa
    r = client.post("/magazzino/nuovo", data={"codice": "OK2"}, headers={"Referer": "http://localhost/magazzino"})
    assert r.status_code == 302


def test_ricerca_globale(tmp_path):
    from gestionale import materiali as m
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    m.nuovo_articolo(c, codice="ZX-100", descrizione="Maniglia cremonese bianca")
    m.nuovo_articolo(c, codice="ZX-200", descrizione="Cerniera anta ribalta")
    c.execute("INSERT INTO fornitori (nome, piva) VALUES ('Ferramenta Rossi', '01234567890')")
    c.execute("INSERT INTO clienti (nome, cf) VALUES ('Mario Bianchi', 'BNCMRA80A01H501Z')")
    c.commit()
    d = cl.get("/cerca.json?q=bianc").get_json()
    gruppi = {g["gruppo"]: g for g in d["gruppi"]}
    assert set(gruppi) == {"articoli", "clienti"}
    assert gruppi["articoli"]["risultati"][0]["url"].startswith("/articoli/")
    # piu' parole in qualsiasi ordine; P.IVA
    assert cl.get("/cerca.json?q=ribalta zx").get_json()["gruppi"][0]["risultati"][0]["titolo"] == "ZX-200"
    assert cl.get("/cerca.json?q=0123456").get_json()["gruppi"][0]["gruppo"] == "fornitori"
    # testo troppo corto o caratteri speciali: nessun errore
    assert cl.get("/cerca.json?q=a").get_json()["gruppi"] == []
    assert cl.get("/cerca.json?q=%25_'").status_code == 200
    r = cl.get("/cerca?q=rossi").get_data(as_text=True)
    assert "Ferramenta Rossi" in r and "Fornitori" in r
    assert "Ctrl K" in cl.get("/").get_data(as_text=True)


def test_per_iniziare_e_un_solo_periodo_attivo(client):
    h = client.get("/").get_data(as_text=True)
    assert "Per iniziare" in h and "0 di 5 fatti" in h
    assert h.count('class="chip attivo"') == 1        # anno corrente e Tutto coincidono: se ne evidenzia uno
