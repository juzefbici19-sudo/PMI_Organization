from datetime import date

import pytest

from gestionale import bilancio as b
from gestionale.db import connetti
from gestionale.web import crea_app


@pytest.fixture
def conn():
    return connetti(":memory:")


def cat(conn, nome):
    return conn.execute("SELECT id FROM categorie_bilancio WHERE nome = ?", (nome,)).fetchone()["id"]


def test_categorie_proposte_e_nuove(conn):
    assert len(b.categorie(conn)) == len(b.CATEGORIE_PROPOSTE)
    cid = b.aggiungi_categoria(conn, "Noleggio ponteggi", "uscita", "Materiali e produzione")
    b.modifica_categoria(conn, cid, "Noleggio ponteggi e piattaforme", "Materiali e produzione", False)
    assert all(c["id"] != cid for c in b.categorie(conn))          # disattivata: non si propone
    assert any(c["id"] == cid for c in b.categorie(conn, solo_attive=False))
    # riavviare il db non ricrea le proposte cancellate/modificate
    b.inizializza(conn)
    assert len(b.categorie(conn, solo_attive=False)) == len(b.CATEGORIE_PROPOSTE) + 1


def test_totali_e_gruppi(conn):
    b.registra(conn, data="2026-03-10", categoria_id=cat(conn, "Lavori e forniture (fatture emesse)"),
               importo=5000, pagato=True)
    b.registra(conn, data="2026-03-05", categoria_id=cat(conn, "Affitto"), importo=800, pagato=True)
    b.registra(conn, data="2026-03-20", categoria_id=cat(conn, "Profili"), importo=1200)
    t = b.totali(b.movimenti(conn, "2026-03-01", "2026-03-31"))
    assert t == {"entrate": 5000, "uscite": 2000, "saldo": 3000, "da_incassare": 0, "da_pagare": 1200}
    gruppi = b.per_gruppo(b.movimenti(conn, "2026-03-01", "2026-03-31"))
    assert gruppi[0]["tipo"] == "entrata"
    assert [g["gruppo"] for g in gruppi[1:]] == ["Materiali", "Godimento beni di terzi"]
    mar = b.andamento_annuale(conn, 2026)[2]
    assert mar["saldo"] == 3000


def test_importo_negativo_rifiutato(conn):
    with pytest.raises(ValueError):
        b.registra(conn, data="2026-01-01", categoria_id=cat(conn, "Affitto"), importo=-5)


def test_spese_fisse_ricorrenti(conn):
    b.aggiungi_ricorrente(conn, descrizione="Affitto", categoria_id=cat(conn, "Affitto"),
                          importo=800, frequenza=1, giorno=31, dal="2026-01-01")
    b.aggiungi_ricorrente(conn, descrizione="Luce", categoria_id=cat(conn, "Energia elettrica"),
                          importo=300, frequenza=2, giorno=15, dal="2026-01-01", al="2026-06-30")
    assert b.genera_ricorrenti(conn, 2026, 2) == 1          # solo affitto (luce bimestrale)
    assert b.genera_ricorrenti(conn, 2026, 2) == 0          # niente doppioni
    feb = b.movimenti(conn, "2026-02-01", "2026-02-28")
    assert feb[0]["data"] == "2026-02-28" and feb[0]["pagato"] == 0
    assert b.genera_ricorrenti(conn, 2026, 3) == 2
    assert b.genera_ricorrenti(conn, 2026, 7) == 1          # luce finita a giugno
    assert b.genera_ricorrenti(conn, 2025, 12) == 0         # prima dell'inizio


def test_pagine_bilancio(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    for url in ("/bilancio", "/bilancio?mese=0&anno=2026", "/bilancio/fisse", "/bilancio/categorie"):
        assert cl.get(url).status_code == 200, url
    with app.app_context():
        c = connetti(tmp_path / "t.db")
        aid = cat(c, "Affitto")
    r = cl.post("/bilancio/movimento", data={"data": "2026-12-01", "categoria_id": aid,
                "importo": "1.250,50", "pagato": "1", "torna": "/bilancio?mese=12&anno=2026"},
                follow_redirects=True)
    assert "1.250,50" in r.get_data(as_text=True)
    cl.post("/bilancio/fisse", data={"descrizione": "Rata furgone", "categoria_id": aid, "importo": "450",
            "frequenza": "1", "giorno": "10", "dal": "2026-01-01"})
    r = cl.post("/bilancio/genera", data={"anno": "2026", "mese": "12"}, follow_redirects=True)
    assert "Spese fisse create: 1" in r.get_data(as_text=True)
    r = cl.post("/bilancio/categorie", data={"nome": "Noleggio ponteggi", "tipo": "uscita",
                "gruppo": "Materiali e produzione"}, follow_redirects=True)
    assert "Noleggio ponteggi" in r.get_data(as_text=True)
    assert cl.get("/bilancio/excel?anno=2026&mese=0").status_code == 200


def test_esempi_si_caricano_e_si_tolgono_senza_toccare_i_dati_veri(conn):
    vero = b.registra(conn, data="2026-05-01", categoria_id=cat(conn, "Affitto"), importo=1000)
    n = b.carica_esempi(conn, 2025)
    assert n > 50
    assert b.carica_esempi(conn, 2025) == n          # ricaricare non duplica
    descr = {r["descrizione"] for r in b.movimenti(conn, "2025-01-01", "2025-12-31")}
    assert "[ESEMPIO] Affitto capannone" in descr and "[ESEMPIO] Bolletta acqua" in descr
    assert b.elimina_esempi(conn) == n
    rimasti = b.movimenti(conn, "2000-01-01", "2100-01-01")
    assert [r["id"] for r in rimasti] == [vero]
    assert b.ricorrenti(conn) == []


def test_scadenze_future(conn):
    b.aggiungi_ricorrente(conn, descrizione="Affitto", categoria_id=cat(conn, "Affitto"),
                          importo=800, dal="2026-01-01", giorno=5)
    assert b.genera_prossimi_mesi(conn, 12, date(2026, 12, 13)) == 12
    assert b.genera_prossimi_mesi(conn, 12, date(2026, 12, 13)) == 0
    b.registra(conn, data="2028-03-01", categoria_id=cat(conn, "Profili"), importo=500)
    sc = b.scadenze(conn, "2028-12-31")
    assert sc[-1]["data"] == "2028-03-01" and len(sc) == 13
    assert b.movimenti(conn, "2027-11-01", "2027-11-30")[0]["data"] == "2027-11-05"


def test_pagina_scadenze(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    with app.app_context():
        aid = cat(connetti(tmp_path / "t.db"), "Affitto")
    cl.post("/bilancio/movimento", data={"data": "2028-05-10", "categoria_id": aid, "importo": "777",
            "descrizione": "Pagamento futuro"})
    t = cl.get("/bilancio/scadenze?mesi=36").get_data(as_text=True)
    assert "Pagamento futuro" in t and "Maggio 2028" in t
    assert "2031" in cl.get("/bilancio").get_data(as_text=True)


def test_utenze_variabili_stima_e_conferma(conn):
    luce = cat(conn, "Energia elettrica")
    assert conn.execute("SELECT gruppo FROM categorie_bilancio WHERE id=?", (luce,)).fetchone()[0] == "Servizi"
    rid = b.aggiungi_ricorrente(conn, descrizione="Luce", categoria_id=luce, importo=300,
                                dal="2026-01-01", giorno=20, variabile=True)
    b.genera_ricorrenti(conn, 2026, 1)
    gen = b.movimenti(conn, "2026-01-01", "2026-01-31")[0]
    assert gen["importo"] == 300 and gen["da_confermare"] == 1
    b.conferma_importo(conn, gen["id"], 360)
    b.genera_ricorrenti(conn, 2026, 2)
    feb = b.movimenti(conn, "2026-02-01", "2026-02-28")[0]
    assert feb["importo"] == 360 and feb["da_confermare"] == 1     # stima = media bollette vere
    affitto = b.aggiungi_ricorrente(conn, descrizione="Affitto", categoria_id=cat(conn, "Affitto"),
                                    importo=800, dal="2026-01-01")
    b.genera_ricorrenti(conn, 2026, 3)
    marzo = {r["descrizione"]: r for r in b.movimenti(conn, "2026-03-01", "2026-03-31")}
    assert marzo["Affitto"]["da_confermare"] == 0


def test_migrazione_database_vecchio(tmp_path):
    import sqlite3
    p = tmp_path / "vecchio.db"
    c = sqlite3.connect(p)
    c.executescript("""CREATE TABLE voci_ricorrenti (id INTEGER PRIMARY KEY, descrizione TEXT NOT NULL,
        categoria_id INTEGER NOT NULL, importo REAL NOT NULL, frequenza INTEGER NOT NULL DEFAULT 1,
        giorno INTEGER NOT NULL DEFAULT 1, dal TEXT NOT NULL, al TEXT, controparte TEXT,
        attiva INTEGER NOT NULL DEFAULT 1);""")
    c.close()
    c = connetti(p)
    cols = {r[1] for r in c.execute("PRAGMA table_info(voci_ricorrenti)")}
    assert "variabile" in cols


def test_categorie_riordinate_come_conto_economico():
    from gestionale.db import connetti
    c = connetti(":memory:")
    # database vecchio: gruppi di prima e una categoria creata a mano
    c.execute("UPDATE categorie_bilancio SET gruppo = 'Utenze' WHERE nome = 'Energia elettrica'")
    c.execute("UPDATE categorie_bilancio SET gruppo = 'Veicoli' WHERE nome = 'Carburante'")
    c.execute("INSERT INTO categorie_bilancio (tipo, gruppo, nome) VALUES ('uscita', 'Materiali e produzione', 'Lamiere')")
    c.execute("DELETE FROM impostazioni WHERE chiave = 'categorie_2425'")
    b.riordina_2425(c)
    g = dict(c.execute("SELECT nome, gruppo FROM categorie_bilancio").fetchall())
    assert g["Energia elettrica"] == "Servizi" and g["Carburante"] == "Mezzi" and g["Lamiere"] == "Materiali"
    assert c.execute("SELECT natura FROM categorie_bilancio WHERE nome = 'Lamiere'").fetchone()[0] == "diretto"
    assert [x["gruppo"] for x in b.categorie(c, "uscita")][0] == "Materiali"
    luce = c.execute("SELECT id FROM categorie_bilancio WHERE nome = 'Energia elettrica'").fetchone()[0]
    b.registra(c, data="2026-03-10", categoria_id=luce, importo=80)
    assert len(b.movimenti(c, "2026-03-01", "2026-03-31", categoria_id="g:Servizi")) == 1
    assert len(b.movimenti(c, "2026-03-01", "2026-03-31", categoria_id="g:Mezzi")) == 0


def test_fette_massimo_cinque_piu_altro():
    f = b.fette([(f"F{i}", 10 - i) for i in range(8)])
    assert len(f) == 6 and f[-1]["nome"] == "Altro (3)" and f[-1]["colore"] == b.GRIGIO_ALTRO
    assert abs(sum(x["pct"] for x in f) - 100) < 1e-9 and f[1]["inizio"] == f[0]["pct"]
    assert b.fette([]) == []


def test_bilancio_pulsanti_periodo_e_vai_alla_voce(tmp_path):
    from gestionale.web import crea_app
    from gestionale.db import connetti
    app = crea_app(tmp_path / "t.db")
    c = connetti(tmp_path / "t.db")
    luce = c.execute("SELECT id FROM categorie_bilancio WHERE nome = 'Energia elettrica'").fetchone()[0]
    b.registra(c, data="2026-02-10", categoria_id=luce, importo=80, controparte="Enel")
    b.registra(c, data="2026-11-10", categoria_id=luce, importo=90, controparte="Enel")
    cl = app.test_client()
    h = cl.get("/bilancio?dal=2026-01-01&al=2026-03-31").get_data(as_text=True)
    assert "Gennaio – Marzo 2026" in h and "Trimestre" not in h and "Anno corrente" in h and "Scarica Excel" in h
    assert h.count('<tr id="mov-') == 1
    # dal pannello: "Vai a Servizi" tiene il periodo e mostra le stesse voci del grafico
    import re
    link = re.search(r'href="(/bilancio\?[^"]*categoria=g:Servizi[^"]*)"', h).group(1).replace("&amp;", "&")
    assert "dal=2026-01-01" in link
    h2 = cl.get(link).get_data(as_text=True)
    assert h2.count('<tr id="mov-') == 1
    assert cl.get("/bilancio/excel?dal=2026-01-01&al=2026-03-31").status_code == 200


def test_segna_pagato_con_data_scelta(tmp_path):
    from datetime import date as _d
    from gestionale.web import crea_app
    from gestionale.db import connetti
    app = crea_app(tmp_path / "t.db")
    c = connetti(tmp_path / "t.db")
    cat = c.execute("SELECT id FROM categorie_bilancio WHERE nome = 'Affitto'").fetchone()[0]
    mid = b.registra(c, data="2026-03-05", categoria_id=cat, importo=900)
    cl = app.test_client()
    assert 'data-paga="/bilancio/%d/pagato"' % mid in cl.get("/bilancio?anno=2026&mese=3").get_data(as_text=True)
    cl.post(f"/bilancio/{mid}/pagato", data={"valore": "1", "data_pagamento": "2026-03-07"})
    assert c.execute("SELECT data_pagamento FROM movimenti_bilancio WHERE id = ?", (mid,)).fetchone()[0] == "2026-03-07"
    h = cl.get("/bilancio?anno=2026&mese=3").get_data(as_text=True)
    assert "pagato il 07/03/2026" in h and "cambia data" in h
    cl.post(f"/bilancio/{mid}/pagato", data={"valore": "1", "data_pagamento": "2999-01-01"})   # futuro: diventa oggi
    assert c.execute("SELECT data_pagamento FROM movimenti_bilancio WHERE id = ?", (mid,)).fetchone()[0] == _d.today().isoformat()
