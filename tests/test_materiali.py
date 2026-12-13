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
                                         "valido_dal": date.today().isoformat()})
    assert "Anteprima aumento" in r.get_data(as_text=True)
    r = cl.post("/articoli/massa", data={"ids": ["3"], "azione": "aumento_pct", "valore_aumento": "10",
                                         "valido_dal": date.today().isoformat(), "conferma": "1"},
                follow_redirects=True)
    assert "Creati 2 nuovi prezzi" in r.get_data(as_text=True)      # ES-AC01 ha 2 fornitori
    r = cl.post("/articoli/nuovo", data={"codice": "N1", "descrizione": "Prova", "famiglia": "altro",
                "um": "pz", "fornitore": "Nuovo forn", "prezzo": "12,50", "ricarico_tipo": "pct",
                "ricarico_valore": "20"}, follow_redirects=True)
    assert "€ 15,00" in r.get_data(as_text=True)
    assert cl.get("/magazzino/modello").status_code == 200
    r = cl.post("/importa", data={"tipo": "inventario", "data": "2026-12-31", "magazzino": "SEDE",
                "file": (io.BytesIO(b"codice;quantita\nES-AC01;100\n"), "conta.csv")},
                content_type="multipart/form-data", follow_redirects=True)
    assert "1 giacenze corrette" in r.get_data(as_text=True)


def test_fornitori_aumento_con_anteprima_e_disattivazione(conn):
    fid = m.salva_fornitore(conn, {"nome": "Alluminio Spa", "telefono": "0861 000"})
    m.nuovo_articolo(conn, codice="P1", um="pz", gruppo="Profili", fornitore="Alluminio Spa", prezzo=10,
                     valido_dal="2026-01-01")
    m.nuovo_articolo(conn, codice="A1", um="pz", gruppo="Ferramenta", fornitore="Alluminio Spa", prezzo=4,
                     valido_dal="2026-01-01")
    m.nuovo_articolo(conn, codice="Z1", um="pz", fornitore="Altro", prezzo=100, valido_dal="2026-01-01")
    s.aggiungi_prezzo(conn, "P1", 9, "pz", "2026-02-01", fornitore="Altro")
    ids = [p["a"]["id"] for p in m.articoli_fornitore(conn, fid)]
    assert len(ids) == 2
    ant = m.anteprima_aumento(conn, ids, pct=10, valido_dal="2027-01-01", fornitore_id=fid)
    assert {r["codice"]: r["nuovo"] for r in ant} == {"P1": 11.0, "A1": 4.4}
    assert conn.execute("SELECT COUNT(*) FROM prezzi").fetchone()[0] == 4     # anteprima non salva
    assert m.aumenta_listino(conn, ids, euro=1, valido_dal="2027-01-01", fornitore_id=fid) == 2
    p1 = conn.execute("SELECT id FROM articoli WHERE codice='P1'").fetchone()[0]
    assert m._prezzo_fornitore(conn, p1, "2027-01-01", fid)["prezzo"] == 11   # 10 + 1, non 9 (Altro)
    assert m._prezzo_fornitore(conn, p1, "2026-12-31", fid)["prezzo"] == 10
    assert m.anteprima_aumento(conn, [p1], pct=10, valido_dal="2027-06-01")[0]["fornitore"] in ("Altro", "Alluminio Spa")
    assert len(m.anteprima_aumento(conn, [p1], pct=10, valido_dal="2027-06-01")) == 2   # tutti i fornitori
    m.imposta_fornitore_attivo(conn, fid, False)
    assert "Alluminio Spa" not in [f["nome"] for f in m.fornitori(conn)]
    assert len(m.riepilogo_fornitori(conn)) == 2


def test_pagine_fornitori(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    cl.post("/articoli/esempi")
    assert "Nuovo fornitore" in cl.get("/fornitori").get_data(as_text=True)
    r = cl.post("/fornitori/1", data={"azione": "anteprima", "valore": "5", "tipo": "pct",
                                      "valido_dal": "2027-01-01", "gruppo": ""})
    t = r.get_data(as_text=True)
    assert "Anteprima" in t and "Conferma l" in t
    r = cl.post("/fornitori/1", data={"azione": "conferma", "valore": "5", "tipo": "pct",
                                      "valido_dal": "2027-01-01", "gruppo": ""}, follow_redirects=True)
    assert "Listino aggiornato" in r.get_data(as_text=True)
    r = cl.post("/fornitori", data={"nome": "Vetreria Nuova"}, follow_redirects=True)
    assert "Vetreria Nuova" in r.get_data(as_text=True)
    r = cl.post("/fornitori/3", data={"azione": "disattiva"}, follow_redirects=True)
    assert "disattivato" in r.get_data(as_text=True)


def test_aumento_solo_su_un_gruppo(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    cl.post("/articoli/esempi")
    t = cl.post("/fornitori/2", data={"azione": "anteprima", "valore": "1", "tipo": "euro",
                                      "valido_dal": "2027-01-01", "gruppo": "Ferramenta"}).get_data(as_text=True)
    assert "Anteprima: 2 prodotti" in t


def test_caso_utente_piu_fornitori_e_aumento_sul_prezzo_attuale(conn):
    """Articolo con due fornitori: Pippo 22 (apr), 25 (ott), 22 (da domani); Pluto 20 (oggi)."""
    aid = m.nuovo_articolo(conn, codice="280.029.55", um="pz", fornitore="Pippo", prezzo=22,
                           valido_dal="2026-04-01", ricarico_tipo="pct", ricarico_valore=10)
    conn.execute("UPDATE articoli SET fornitore_id = NULL WHERE id = ?", (aid,))
    s.aggiungi_prezzo(conn, "280.029.55", 25, "pz", "2026-10-10", fornitore="Pippo")
    s.aggiungi_prezzo(conn, "280.029.55", 20, "pz", "2026-12-13", fornitore="Pluto")
    s.aggiungi_prezzo(conn, "280.029.55", 22, "pz", "2026-12-14", fornitore="Pippo")
    righe = m.elenco(conn, alla_data="2026-12-13")
    assert [(r["prezzo"]["fornitore"], r["prezzo"]["prezzo"], r["vendita_netto"]) for r in righe] == \
        [("Pluto", 20, 22.0), ("Pippo", 25, 27.5)]
    pippo = conn.execute("SELECT id FROM fornitori WHERE nome='Pippo'").fetchone()[0]
    # aumento del 4% dal 1/7: la base e' il prezzo attuale di Pippo (22 dal 14/12), non quello di luglio
    ant = m.anteprima_aumento(conn, [aid], pct=4, valido_dal="2026-07-01", fornitore_id=pippo)
    assert ant[0]["prezzo"] == 22 and ant[0]["nuovo"] == 22.88 and ant[0]["superato"]
    m.aumenta_listino(conn, [aid], pct=4, valido_dal="2026-07-01", fornitore_id=pippo)
    assert m._prezzo_fornitore(conn, aid, "2026-12-14", pippo)["prezzo"] == 22.88
