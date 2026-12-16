import io
import json

import pytest

from gestionale.web import crea_app


@pytest.fixture
def client(tmp_path):
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    return app.test_client()


def _testo(r):
    assert r.status_code == 200, r.status_code
    return r.get_data(as_text=True)


def test_cataloghi_e_serramenti_dalle_pagine(client):
    assert "Nessun catalogo" in _testo(client.get("/cataloghi"))
    t = _testo(client.post("/cataloghi", data={"azione": "aggiungi", "incluso": "pe75tt_hi_2025.json"}))
    assert "Cosa ho riconosciuto" in t and "PR Building System" in t and "Conferma e carica" in t
    t = _testo(client.post("/cataloghi", data={"azione": "importa", "incluso": "pe75tt_hi_2025.json",
                                               "fornitore_nome": "PR Building"}, follow_redirects=True))
    assert "Catalogo caricato" in t and "Finestra 2 ante pista 16" in t
    assert "PE75TT HI" in _testo(client.get("/fornitori/1?vista=cataloghi"))
    for scheda in ("documento", "serie", "articoli", "fornitori", "dati"):
        _testo(client.get(f"/cataloghi/1?scheda={scheda}"))
    # vetro e colore dalla pagina del catalogo
    t = _testo(client.post("/cataloghi/1", data={"azione": "vetro", "scheda": "vetri", "codice": "VT-4-16-4", "composizione": "4/16/4 BE",
                                                 "spessore_mm": "24", "ug": "1,1", "rw": "32", "kg_m2": "20"},
                           follow_redirects=True))
    assert "Vetro salvato" in t and "4/16/4 BE" in t
    _testo(client.post("/cataloghi/1", data={"azione": "colore", "codice": "RAL9010", "nome": "Bianco",
                                             "valore": "10", "sovrapprezzo_tipo": "pct"}, follow_redirects=True))
    # fermavetro per spessore: un codice inesistente non si salva
    t = _testo(client.post("/cataloghi/1", data={"azione": "varianti", "serie_id": "1", "vn_tipo": "fermavetro",
                                                 "vn_codice": "NON-ESISTE", "vn_min": "20", "vn_max": "26"},
                           follow_redirects=True))
    assert "non esiste" in t
    _testo(client.post("/cataloghi/1", data={"azione": "varianti", "serie_id": "1", "vn_tipo": "fermavetro",
                                             "vn_codice": "PR50561", "vn_min": "20", "vn_max": "26"},
                       follow_redirects=True))
    t = _testo(client.get("/cataloghi/tipologia/1?L=1000&H=1400"))
    assert "1.355" in t          # montante anta: H-44 e -1 mm di tolleranza
    assert "Prova del calcolo" in t and "1.444" in t
    # serramento nel preventivo
    client.post("/preventivi", data={"cliente": "Rossi"})
    vetro = 1 + 52        # articoli del catalogo (52) e poi il vetro
    dati = {"nome": "Cucina", "quantita": "2", "modalita": "produzione", "schema_id": "1", "larghezza_mm": "1000",
            "altezza_mm": "1400", "tipo_misura": "luce", "n_ante": "1", "ap_0": "anta_ribalta", "ce_0": "sx",
            "vetro_id": str(vetro), "colore_int_id": "1", "colore_est_id": "1", "posa": "1", "var_Hm": "400",
            "n_acc": "1", "acc_desc_0": "Coprifilo", "acc_q_0": "1", "acc_costo_0": "12"}
    r = client.post("/preventivi/1/serramento/anteprima", data=dati)
    x = r.get_json()
    assert "<svg" in x["svg"] and x["prezzo"]["quantita"] == 2 and x["uw"]["uw"] is not None
    t = _testo(client.post("/preventivi/1/serramento/nuovo", data=dati, follow_redirects=True))
    assert "Serramento aggiunto" in t and "Distinta" in t and "PR50561" in t        # fermavetro dallo spessore
    # correzione a mano di una riga della distinta
    rid = t.split('name="d_id" value="')[1].split('"')[0]
    pezzi = t.split(f'name="d_pezzi_orig_{rid}" value="')[1].split('"')[0]
    dati2 = {**dati, "d_id": rid, f"d_pezzi_{rid}": "3", f"d_pezzi_orig_{rid}": pezzi, "azione": "salva"}
    t = _testo(client.post("/preventivi/1/serramento/1", data=dati2, follow_redirects=True))
    assert "ripristina" in t
    t = _testo(client.get("/preventivi/1"))
    assert "Cucina" in t and "Lista di taglio" in t and "<svg" in t
    t = _testo(client.get("/preventivi/1/stampa"))
    assert "Cucina" in t and "UNI EN ISO 10077-1" in t and "Posa in opera" in t and "Coprifilo" in t
    assert "Costo" not in t and "Margine" not in t           # costi e margini solo interni
    t = _testo(client.get("/preventivi/1/taglio"))
    assert "PR78101" in t and "Lista di taglio" in t
    t = _testo(client.post("/preventivi/1/taglio", follow_redirects=True))
    assert "Taglio registrato" in t
    assert "4/16/4" in _testo(client.get("/preventivi/1/vetri"))
    # rivendita
    t = _testo(client.post("/preventivi/1/serramento/nuovo", data={
        "modalita": "rivendita", "nome": "Portoncino", "larghezza_mm": "900", "altezza_mm": "2100", "fornitore_id": "1",
        "codice_fornitore": "PT-9", "descrizione": "Portoncino blindato", "prezzo_acquisto": "800",
        "sch_uw": "1,3", "n_ante": "1", "ap_0": "anta", "ce_0": "sx"}, follow_redirects=True))
    assert "Serramento aggiunto" in t
    t = _testo(client.get("/preventivi/1/rivendita"))
    assert "PT-9" in t and "800" in t
    # ordine, ricalcolo, zona climatica
    client.post("/preventivi/1/serramenti?pos_id=2", data={"azione": "su"})
    t = _testo(client.post("/preventivi/1/serramenti", data={"azione": "ricalcola"}, follow_redirects=True))
    assert "ricalcolati" in t
    assert t.index("Portoncino") < t.index("Cucina")
    # impostazioni
    t = _testo(client.get("/impostazioni/configuratore"))
    assert "Spessore della lama" in t
    t = _testo(client.post("/impostazioni/configuratore", data={"conf_lama_mm": "4", "conf_base_prezzo": "medio"},
                           follow_redirects=True))
    assert "salvate" in t
    _testo(client.get("/magazzino/spezzoni"))


def test_catalogo_excel_anteprima_e_import(client):
    client.post("/cataloghi", data={"azione": "importa", "incluso": "pe75tt_hi_2025.json", "fornitore_nome": "PR"})
    r = client.get("/cataloghi/1/excel")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    assert client.get("/cataloghi/modello.xlsx").status_code == 200
    t = _testo(client.post("/cataloghi", data={"azione": "aggiungi", "fornitore_nome": "PR",
                                               "file": (io.BytesIO(r.data), "pe75.xlsx")},
                           content_type="multipart/form-data"))
    import html
    assert "Questo catalogo c'è già" in html.unescape(t) and "Conferma e carica" in t
    dati = t.split('<textarea name="dati" hidden>')[1].split("</textarea>")[0]
    import html
    dati = html.unescape(dati)
    assert json.loads(dati)["nome"] == "PE75TT HI"
    t = _testo(client.post("/cataloghi", data={"azione": "importa", "dati": dati, "fornitore_id": "1",
                                               "file_nome": "pe75.xlsx"}, follow_redirects=True))
    assert "Catalogo aggiornato" in t
    # un file che non e' ne' PDF ne' Excel si rifiuta con un messaggio, e un finto PDF anche
    t = _testo(client.post("/cataloghi", data={"azione": "aggiungi", "fornitore_nome": "PR",
                                               "file": (io.BytesIO(b"x"), "a.docx")},
                           content_type="multipart/form-data", follow_redirects=True))
    assert "in PDF o nel modello Excel" in t
    t = _testo(client.post("/cataloghi", data={"azione": "aggiungi", "fornitore_nome": "PR",
                                               "file": (io.BytesIO(b"x"), "a.pdf")},
                           content_type="multipart/form-data", follow_redirects=True))
    assert "il file non è un PDF" in t


def test_predefiniti_salvataggio_automatico_annulla_e_whatsapp(client, monkeypatch):
    for nome, forn in (("pe75tt_hi_2025.json", "PR Building"), ("giesse_futura_3d.json", "Giesse")):
        _testo(client.post("/cataloghi", data={"azione": "importa", "incluso": nome, "fornitore_nome": forn},
                           follow_redirects=True))
    assert "Valori predefiniti" in _testo(client.get("/impostazioni/configuratore"))
    t = _testo(client.post("/impostazioni/configuratore/predefiniti", data={
        "schema_id": "1", "sistema_camera_europea": "Giesse Futura 3D 130", "posa": "1", "tipo_misura": "luce"},
        follow_redirects=True))
    assert "Valori predefiniti salvati" in t
    client.post("/preventivi", data={"cliente": "Rossi"})
    t = _testo(client.get("/preventivi/1/serramento/nuovo"))
    assert 'name="sistema_ferramenta"' in t and "Giesse Futura 3D 130" in t
    dati = {"nome": "Cucina", "quantita": "1", "modalita": "produzione", "schema_id": "1", "larghezza_mm": "1000",
            "altezza_mm": "1400", "tipo_misura": "luce", "n_ante": "1", "ap_0": "anta_ribalta", "ce_0": "sx",
            "posa": "1", "var_Hm": "500"}
    t = _testo(client.post("/preventivi/1/serramento/nuovo", data=dati, follow_redirects=True))
    assert "Annulla: <span>Aggiunto Cucina" in t and "Asta B" in t
    # salvataggio automatico: salva se il calcolo va, altrimenti lo dice e non tocca niente
    x = client.post("/preventivi/1/serramento/1/autosalva", data={**dati, "larghezza_mm": "1100"}).get_json()
    assert x["ok"] and "Distinta" in x["sotto"] and x["annulla"] == "Modificato Cucina"
    assert "larghezza" in client.post("/preventivi/1/serramento/1/autosalva",
                                      data={**dati, "larghezza_mm": ""}).get_json()["errore"]
    t = _testo(client.post("/preventivi/1/annulla", data={"pos_id": "1"}, follow_redirects=True))
    assert "Annullato: Modificato Cucina" in t and 'value="1.000"' in t
    # piu' serramenti insieme
    client.post("/preventivi/1/serramento/1", data={"azione": "duplica"})
    t = _testo(client.post("/preventivi/1/serramenti", data={"azione": "massa", "sel": ["1", "2"], "m_posa": "0",
                                                            "m_ricarico_pct": "40"}, follow_redirects=True))
    assert "Cambiati 2 serramenti" in t
    assert "Annullato: Modificati 2 serramenti" in _testo(client.post("/preventivi/1/annulla", follow_redirects=True))
    # dati del preventivo salvati da soli (le righe da togliere aspettano "Salva")
    x = client.post("/preventivi/1/autosalva", data={"cliente": "Rossi", "oggetto": "Villa", "data": "2026-12-16",
                                                    "validita_giorni": "30", "sconto_pct": "0"}).get_json()
    assert x["ok"] and x["annulla"] == "Modificato il preventivo"
    # WhatsApp: stato inviato e numero controllato
    assert client.post("/preventivi/1/whatsapp", data={"telefono": "12"}).status_code == 400
    x = client.post("/preventivi/1/whatsapp", data={"telefono": "333 1234567"}).get_json()
    assert x["stato"] == "inviato" and x["numero"] == "393331234567"
    t = _testo(client.get("/preventivi/1"))
    assert "Invia su WhatsApp" in t and "Annulla: <span>Inviato su WhatsApp" in t
    # revisione con i prezzi di oggi
    t = _testo(client.post("/preventivi/1", data={"azione": "duplica"}, follow_redirects=True))
    assert "Nuova revisione P" in t and "con i prezzi di oggi" in t
    # PDF fatto dal browser del PC (se c'e')
    from pathlib import Path
    from gestionale import stampa_pdf as sp
    for prova in ("/opt/pw-browsers/chromium",):
        if Path(prova).exists():
            monkeypatch.setenv("GESTIONALE_BROWSER_PDF", prova)
    if sp.trova_browser() is None:
        pytest.skip("nessun browser per il PDF su questo computer")
    r = client.get("/preventivi/1/pdf")
    assert r.status_code == 200 and r.data[:5] == b"%PDF-" and "Preventivo P1-2026 Rossi.pdf" in r.headers["Content-Disposition"]
