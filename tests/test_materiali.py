import io
from datetime import date

import pytest

from gestionale import materiali as m
from gestionale import servizi as s
from gestionale.db import connetti
from gestionale.web import crea_app


@pytest.fixture
def conn():
    return connetti(":memory:")


def test_nuovo_articolo_e_ricarichi(conn):
    aid = m.nuovo_articolo(conn, codice="X1", descrizione="Maniglia", famiglia="accessorio", um="pz",
                           gruppo="Ferramenta", fornitore="A", prezzo=10, valido_dal="2026-01-01",
                           ricarico_tipo="pct", ricarico_valore=30)
    a = conn.execute("SELECT * FROM articoli WHERE id=?", (aid,)).fetchone()
    assert m.prezzo_vendita(a, 10) == (13.0, 15.86)
    m.imposta_ricarico(conn, [aid], "euro", 5)
    a = conn.execute("SELECT * FROM articoli WHERE id=?", (aid,)).fetchone()
    assert m.prezzo_vendita(a, 10)[0] == 15
    m.imposta_ricarico(conn, [aid], "lordo", 24.4)
    a = conn.execute("SELECT * FROM articoli WHERE id=?", (aid,)).fetchone()
    assert m.prezzo_vendita(a, 10) == (20.0, 24.4)
    with pytest.raises(ValueError):
        m.nuovo_articolo(conn, codice="X1")


def test_prezzi_per_fornitore_e_preferito(conn):
    aid = m.nuovo_articolo(conn, codice="X1", um="pz", fornitore="A", prezzo=10, valido_dal="2026-01-01")
    s.aggiungi_prezzo(conn, "X1", 9, "pz", "2026-02-01", fornitore="B")
    s.aggiungi_prezzo(conn, "X1", 11, "pz", "2026-03-01", fornitore="A")
    confronto = m.prezzi_per_fornitore(conn, aid, "2026-12-31")
    assert [(p["fornitore"], p["prezzo"]) for p in confronto] == [("B", 9), ("A", 11)]
    assert s.prezzo_valido(conn, aid, "2026-12-31")["prezzo"] == 11      # preferito A
    assert s.prezzo_valido(conn, aid, "2026-02-15")["prezzo"] == 10
    b = conn.execute("SELECT id FROM fornitori WHERE nome='B'").fetchone()[0]
    assert len(m.elenco(conn, fornitore_id=b)) == 1
    assert m.elenco(conn, fornitore_id=b)[0]["prezzo"]["prezzo"] == 9


def test_aumento_listino_mantiene_storico(conn):
    aid = m.nuovo_articolo(conn, codice="X1", um="pz", fornitore="A", prezzo=10, valido_dal="2026-01-01")
    assert m.aumenta_listino(conn, [aid], pct=5, valido_dal="2026-07-01") == 1
    assert s.prezzo_valido(conn, aid, "2026-06-30")["prezzo"] == 10
    assert s.prezzo_valido(conn, aid, "2026-07-01")["prezzo"] == pytest.approx(10.5)
    m.aumenta_listino(conn, [aid], euro=0.5, valido_dal="2026-09-01")
    assert s.prezzo_valido(conn, aid, "2026-09-01")["prezzo"] == pytest.approx(11.0)


def test_filtri_gruppo_famiglia(conn):
    m.nuovo_articolo(conn, codice="A", famiglia="accessorio", gruppo="Ferramenta")
    m.nuovo_articolo(conn, codice="B", famiglia="profilo", gruppo="Serie 70")
    assert [r["a"]["codice"] for r in m.elenco(conn, gruppo="Serie 70")] == ["B"]
    assert [r["a"]["codice"] for r in m.elenco(conn, famiglia="accessorio")] == ["A"]
    assert m.gruppi(conn) == ["Ferramenta", "Serie 70"]


def test_importa_inventario(conn, tmp_path):
    m.nuovo_articolo(conn, codice="A", um="pz")
    s.carico(conn, "A", 10, "SEDE", data="2026-01-01")
    f = tmp_path / "conta.csv"
    f.write_text("codice;quantita;magazzino;descrizione\nA;7;SEDE;\nNUOVO;3;FURGONE;Viti\nB;;SEDE;\n",
                 encoding="utf-8")
    r = m.importa_inventario(conn, f, "2026-12-31", "SEDE")
    assert r == {"righe": 2, "rettifiche": 2, "creati": 1, "magazzini": ["FURGONE", "SEDE"]}
    g = {(x["magazzino"], x["codice"]): x["giacenza"] for x in s.giacenze(conn, "2026-12-31")}
    assert g == {("SEDE", "A"): 7, ("FURGONE", "NUOVO"): 3}
    assert any(x["codice"] == "A" for x in m.modello_inventario(conn))


def test_esempi(conn):
    m.nuovo_articolo(conn, codice="VERO", fornitore="Mio")
    assert m.carica_esempi(conn) == 7
    assert m.carica_esempi(conn) == 7
    m.elimina_esempi(conn)
    assert [r["a"]["codice"] for r in m.elenco(conn)] == ["VERO"]
    assert [f["nome"] for f in m.fornitori(conn)] == ["Mio"]


def test_pagine(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    r = cl.post("/articoli/esempi", follow_redirects=True)
    t = r.get_data(as_text=True)
    assert "ES-AC02" in t and "€ 19,90" in t
    assert cl.get("/articoli?gruppo=Ferramenta&fornitore=2").status_code == 200
    assert cl.get("/articoli/1").status_code == 200
    r = cl.post("/articoli/massa", data={"ids": ["1", "2"], "azione": "ricarico", "ricarico_tipo": "pct",
                                         "valore": "40", "iva_pct": "22", "filtri": ""}, follow_redirects=True)
    assert "Ricarico applicato a 2 articoli" in r.get_data(as_text=True)
    r = cl.post("/articoli/massa", data={"ids": ["3"], "azione": "aumento_pct", "valore_aumento": "10",
                                         "valido_dal": date.today().isoformat()}, follow_redirects=True)
    assert "Nuovo prezzo d&#39;acquisto per 1 articoli" in r.get_data(as_text=True) or \
        "Nuovo prezzo d'acquisto per 1 articoli" in r.get_data(as_text=True)
    r = cl.post("/articoli/nuovo", data={"codice": "N1", "descrizione": "Prova", "famiglia": "altro",
                "um": "pz", "fornitore": "Nuovo forn", "prezzo": "12,50", "ricarico_tipo": "pct",
                "ricarico_valore": "20"}, follow_redirects=True)
    assert "€ 15,00" in r.get_data(as_text=True)
    assert cl.get("/magazzino/modello").status_code == 200
    r = cl.post("/importa", data={"tipo": "inventario", "data": "2026-12-31", "magazzino": "SEDE",
                "file": (io.BytesIO(b"codice;quantita\nES-AC01;100\n"), "conta.csv")},
                content_type="multipart/form-data", follow_redirects=True)
    assert "1 giacenze corrette" in r.get_data(as_text=True)
