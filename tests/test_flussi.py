"""Flussi completi dalle pagine web, come li fa l'utente: preventivo -> commessa, Bilancio, dipendenti,
magazzino. Controllano che le pagine restino collegate dopo ogni modifica del codice."""
import re
from datetime import date

import pytest

from gestionale.db import connetti
from gestionale.web import crea_app
from gestionale import materiali as m


@pytest.fixture
def app_db(tmp_path):
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    return app.test_client(), connetti(tmp_path / "t.db")


def _id(r, prefisso):
    return int(re.search(rf"{prefisso}/(\d+)", r.headers["Location"]).group(1))


def test_preventivo_fino_alla_commessa(app_db):
    cl, c = app_db
    r = cl.post("/preventivi", data={"cliente": "Rossi Mario", "oggetto": "Finestre soggiorno"})
    pid = _id(r, "/preventivi")
    for desc, q, costo, prezzo in (("Finestra 2 ante", "2", "300", "520"), ("Posa", "1", "80", "150")):
        cl.post(f"/preventivi/{pid}", data={"azione": "aggiungi", "n_tipo": "materiale", "n_desc": desc,
                                            "n_q": q, "n_costo": costo, "n_prezzo": prezzo})
    righe = c.execute("SELECT * FROM righe_preventivo WHERE preventivo_id = ? ORDER BY id", (pid,)).fetchall()
    assert [r["descrizione"] for r in righe] == ["Finestra 2 ante", "Posa"]
    pagina = cl.get(f"/preventivi/{pid}").get_data(as_text=True)
    assert "1.190,00" in pagina                      # 2 x 520 + 150
    # salva con una riga modificata (quantita' con la virgola)
    dati = {"azione": "salva", "cliente": "Rossi Mario", "oggetto": "Finestre soggiorno", "validita_giorni": "30",
            "sconto_pct": "", "r_id": [str(r["id"]) for r in righe]}
    for r in righe:
        dati |= {f"r_tipo_{r['id']}": "materiale", f"r_desc_{r['id']}": r["descrizione"],
                 f"r_q_{r['id']}": "3" if r["descrizione"].startswith("Fin") else "1",
                 f"r_costo_{r['id']}": str(r["costo_unitario"]), f"r_prezzo_{r['id']}": str(r["prezzo_unitario"])}
    cl.post(f"/preventivi/{pid}", data=dati)
    assert c.execute("SELECT quantita FROM righe_preventivo WHERE id = ?", (righe[0]["id"],)).fetchone()[0] == 3
    cl.post(f"/preventivi/{pid}", data={"azione": "inviato"})
    assert c.execute("SELECT stato FROM preventivi WHERE id = ?", (pid,)).fetchone()[0] == "inviato"
    # revisione: il preventivo di prima resta com'era
    nid = _id(cl.post(f"/preventivi/{pid}", data={"azione": "duplica"}), "/preventivi")
    assert nid != pid and c.execute("SELECT COUNT(*) FROM righe_preventivo WHERE preventivo_id = ?",
                                    (nid,)).fetchone()[0] == 2
    # accettazione: Indietro non cambia nulla, Conferma crea la commessa con i valori previsti
    assert cl.get(f"/preventivi/{nid}/accetta").status_code == 200
    cl.post(f"/preventivi/{nid}/accetta", data={"azione": "indietro"})
    assert c.execute("SELECT stato FROM preventivi WHERE id = ?", (nid,)).fetchone()[0] != "accettato"
    cid = _id(cl.post(f"/preventivi/{nid}/accetta", data={"azione": "conferma"}), "/commesse")
    co = c.execute("SELECT * FROM commesse WHERE id = ?", (cid,)).fetchone()
    assert co["cliente"] == "Rossi Mario" and co["valore_previsto"] == pytest.approx(1710.0)
    assert cl.get(f"/commesse/{cid}").status_code == 200
    assert cl.get(f"/preventivi/{nid}/stampa").status_code == 200
    # un preventivo inesistente non fa errore
    assert cl.get("/preventivi/9999").status_code == 302


def test_preventivo_errore_numero_non_valido_non_salva(app_db):
    cl, c = app_db
    pid = _id(cl.post("/preventivi", data={"cliente": "X"}), "/preventivi")
    r = cl.post(f"/preventivi/{pid}", data={"azione": "aggiungi", "n_desc": "Vetro", "n_q": "due"},
                follow_redirects=True)
    assert "Non salvato" in r.get_data(as_text=True)
    assert c.execute("SELECT COUNT(*) FROM righe_preventivo WHERE preventivo_id = ?", (pid,)).fetchone()[0] == 0


def test_bilancio_voce_pagata_doppione_ed_eliminata(app_db):
    cl, c = app_db
    cat = c.execute("SELECT id FROM categorie_bilancio WHERE tipo = 'uscita' ORDER BY id LIMIT 1").fetchone()[0]
    oggi = date.today().isoformat()
    voce = {"data": oggi, "categoria_id": str(cat), "importo": "1.234,50", "descrizione": "Affitto capannone",
            "controparte": "Immobiliare Srl", "torna": "/bilancio"}
    cl.post("/bilancio/movimento", data=voce)
    mv = c.execute("SELECT * FROM movimenti_bilancio WHERE descrizione = 'Affitto capannone'").fetchone()
    assert mv["importo"] == pytest.approx(1234.5) and not mv["pagato"]
    # la stessa voce di nuovo: chiede conferma invece di registrarla due volte
    r = cl.post("/bilancio/movimento", data=voce)
    assert r.status_code == 200 and c.execute(
        "SELECT COUNT(*) FROM movimenti_bilancio WHERE descrizione = 'Affitto capannone'").fetchone()[0] == 1
    cl.post("/bilancio/movimento", data=voce | {"conferma_doppione": "1"})
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE descrizione = 'Affitto capannone'"
                     ).fetchone()[0] == 2
    # pagata con una data futura: si ferma a oggi
    cl.post(f"/bilancio/{mv['id']}/pagato", data={"valore": "1", "data_pagamento": "2999-01-01", "torna": "/"})
    mv2 = c.execute("SELECT pagato, data_pagamento FROM movimenti_bilancio WHERE id = ?", (mv["id"],)).fetchone()
    assert mv2["pagato"] == 1 and mv2["data_pagamento"] == oggi
    assert "Affitto capannone" in cl.get("/bilancio?mese=0").get_data(as_text=True)
    cl.post(f"/bilancio/{mv['id']}/elimina", data={"torna": "/bilancio"})
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE id = ?", (mv["id"],)).fetchone()[0] == 0
    for url in ("/bilancio/scadenze", "/bilancio/gruppi", "/bilancio/fisse", "/bilancio/categorie",
                "/bilancio/da-assegnare"):
        assert cl.get(url).status_code == 200, url
    assert cl.get("/bilancio/excel").data[:2] == b"PK"


def test_dipendente_busta_va_nel_bilancio(app_db):
    cl, c = app_db
    did = _id(cl.post("/dipendenti", data={"nome": "Luca Posatore", "lordo_mensile": "2.000,00",
                                           "netto_mensile": "1.500", "data_assunzione": "2026-01-01"}),
              "/dipendenti")
    assert cl.get(f"/dipendenti/{did}/busta/2026/3").status_code == 200
    cl.post(f"/dipendenti/{did}/busta/2026/3", data={"lordo": "2000", "netto": "1.480,00", "inps_dip": "184",
                                                    "inps_ditta": "600", "irpef": "336", "tfr": "138"})
    bp = c.execute("SELECT * FROM buste_paga WHERE dipendente_id = ?", (did,)).fetchone()
    assert bp["netto"] == pytest.approx(1480)
    netto = c.execute("SELECT * FROM movimenti_bilancio WHERE id = ?", (bp["mov_netto_id"],)).fetchone()
    assert netto["importo"] == pytest.approx(1480) and netto["tipo"] == "uscita"
    assert bp["mov_irpef_id"] and bp["mov_inps_id"]
    assert "Luca Posatore" in cl.get("/dipendenti?anno=2026&mese=3").get_data(as_text=True)
    cl.post(f"/dipendenti/{did}/busta/2026/3", data={"azione": "elimina"})
    assert c.execute("SELECT COUNT(*) FROM buste_paga WHERE dipendente_id = ?", (did,)).fetchone()[0] == 0


def test_magazzino_carico_scarico_e_disponibilita(app_db):
    cl, c = app_db
    aid = m.nuovo_articolo(c, codice="PRF-70", descrizione="Profilo telaio 70", um="m")
    c.commit()
    mag = c.execute("SELECT nome FROM magazzini ORDER BY id LIMIT 1").fetchone()
    nome_mag = mag["nome"] if mag else "Principale"
    for tipo, q in (("carico", "12,5"), ("scarico", "2,5")):
        cl.post("/magazzino/movimento", data={"codice": "PRF-70", "tipo": tipo, "quantita": q,
                                              "magazzino": nome_mag, "data": date.today().isoformat()})
    from gestionale import magazzino as mg
    assert mg.giacenze_totali(c)[aid] == pytest.approx(10)
    # quantita' zero o negativa: rifiutata, nessun movimento
    r = cl.post("/magazzino/movimento", data={"codice": "PRF-70", "tipo": "scarico", "quantita": "0",
                                              "magazzino": nome_mag}, follow_redirects=True)
    assert "maggiore di zero" in r.get_data(as_text=True) and mg.giacenze_totali(c)[aid] == pytest.approx(10)
    r = cl.post("/magazzino/movimento", data={"codice": "NON-ESISTE", "tipo": "carico", "quantita": "1",
                                              "magazzino": nome_mag}, follow_redirects=True)
    assert "Articolo non trovato" in r.get_data(as_text=True)
    h = cl.get("/magazzino").get_data(as_text=True)
    assert "PRF-70" in h
    assert cl.get("/magazzino/excel").data[:2] == b"PK"
    assert cl.get("/magazzino?solo=da_ordinare").status_code == 200


def test_bozze_ordine_per_fornitore(app_db):
    cl, c = app_db
    assert "Niente da ordinare" in cl.get("/magazzino/ordini").get_data(as_text=True)
    fid = c.execute("INSERT INTO fornitori (nome, email) VALUES ('Ferramenta Bianchi', 'ordini@example.com')").lastrowid
    a1 = m.nuovo_articolo(c, codice="MAN-1", descrizione="Maniglia", um="pz")
    m.nuovo_articolo(c, codice="GUA-1", descrizione="Guarnizione", um="m")
    c.execute("UPDATE articoli SET fornitore_id = ?, scorta_minima = 3.2 WHERE id = ?", (fid, a1))
    c.execute("UPDATE articoli SET scorta_minima = 12.5 WHERE codice = 'GUA-1'")
    c.commit()
    prima = c.execute("SELECT COUNT(*) FROM movimenti").fetchone()[0]
    from gestionale import magazzino as mg
    bozze = mg.bozze_ordine(c)
    assert bozze[0]["fornitore"]["nome"] == "Ferramenta Bianchi" and bozze[0]["righe"][0]["quantita"] == 4
    assert bozze[1]["fornitore"] is None and bozze[1]["righe"][0]["quantita"] == 12.5
    h = cl.get("/magazzino/ordini").get_data(as_text=True)
    assert "Richiesta d'ordine" in h and "ordini@example.com" in h and "senza fornitore preferito" in h
    assert c.execute("SELECT COUNT(*) FROM movimenti").fetchone()[0] == prima     # solo una bozza
