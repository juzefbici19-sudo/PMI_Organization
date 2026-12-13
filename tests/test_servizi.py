from pathlib import Path

import pytest

from gestionale import servizi as s
from gestionale.db import connetti
from gestionale.distinta_pdf import analizza_testo

TESTO = (Path(__file__).parent / "fixtures" / "distinta_esempio.txt").read_text(encoding="utf-8")


@pytest.fixture
def conn():
    c = connetti(":memory:")
    s.importa_distinta(c, analizza_testo(TESTO))
    return c


def test_import_crea_articoli_e_commessa(conn):
    assert conn.execute("SELECT COUNT(*) FROM articoli").fetchone()[0] == 33
    d = s.distinta_corrente(conn, "2421/2026")
    assert d["data_documento"] == "2026-09-24"


def test_reimport_crea_nuova_versione_senza_perdere_storico(conn):
    nuova = s.importa_distinta(conn, analizza_testo(TESTO), data="2026-10-01")
    assert s.distinta_corrente(conn, "2421/2026")["id"] == nuova
    assert conn.execute("SELECT COUNT(*) FROM distinte").fetchone()[0] == 2


def test_prezzo_valido_e_storico(conn):
    s.aggiungi_prezzo(conn, "402.001.01", 0.50, "pz", "2026-01-01")
    s.aggiungi_prezzo(conn, "402.001.01", 0.60, "pz", "2026-07-01")
    art = s.articolo(conn, "402.001.01")
    assert s.prezzo_valido(conn, art["id"], "2026-03-15")["prezzo"] == 0.50
    assert s.prezzo_valido(conn, art["id"], "2026-12-31")["prezzo"] == 0.60
    assert s.prezzo_valido(conn, art["id"], "2025-12-31") is None
    assert [r["prezzo"] for r in s.storico_prezzi(conn, "402.001.01")] == [0.50, 0.60]


def test_profilo_prezzo_a_kg(conn):
    s.aggiungi_prezzo(conn, "R72C758", 10.0, "kg", "2026-01-01")
    art = s.articolo(conn, "R72C758")
    _, v = s.valore(conn, art, 11, "2026-09-24")   # 11 barre = 107,039 kg
    assert v == pytest.approx(1070.39, abs=0.1)


def test_magazzini_giacenze_e_inventario_fisico(conn):
    s.carico(conn, "402.001.01", 200, "SEDE", data="2026-02-01")
    s.trasferisci(conn, "402.001.01", 50, "SEDE", "FURGONE", data="2026-03-01")
    s.scarico(conn, "402.001.01", 98, "SEDE", data="2026-09-24", commessa="2421/2026")
    g = {(r["magazzino"], r["codice"]): r["giacenza"] for r in s.giacenze(conn, "2026-12-31")}
    assert g[("SEDE", "402.001.01")] == 52
    assert g[("FURGONE", "402.001.01")] == 50
    # giacenza a una data passata
    g_feb = {(r["magazzino"], r["codice"]): r["giacenza"] for r in s.giacenze(conn, "2026-02-15")}
    assert g_feb == {("SEDE", "402.001.01"): 200}
    # conteggio fisico: trovati 48 pezzi in sede -> rettifica di -4
    assert s.registra_inventario_fisico(conn, "SEDE", {"402.001.01": 48}, "2026-12-31") == 1
    g = {(r["magazzino"], r["codice"]): r["giacenza"] for r in s.giacenze(conn, "2026-12-31")}
    assert g[("SEDE", "402.001.01")] == 48


def test_inventario_valorizzato_ed_excel(conn, tmp_path):
    s.carico(conn, "402.001.01", 100, "SEDE", data="2026-02-01")
    s.aggiungi_prezzo(conn, "402.001.01", 0.5, "pz", "2026-01-01")
    righe = s.inventario_valorizzato(conn, "2026-12-31")
    assert righe[0]["valore"] == 50.0
    out = s.esporta_excel(righe, tmp_path / "inv.xlsx")
    assert out.exists()


def test_import_listino_csv(conn, tmp_path):
    f = tmp_path / "listino.csv"
    f.write_text("codice;prezzo;um\n402.001.01;0,55;pz\nG117.2001;1,20;m\n", encoding="utf-8")
    assert s.importa_listino(conn, f, "2026-06-01", fornitore="Original Systems") == 2
    righe = s.distinta_valorizzata(conn, "2421/2026", "2026-09-24")
    per = {r["codice"]: r for r in righe}
    assert per["402.001.01"]["valore"] == pytest.approx(53.9)
    assert per["G117.2001"]["valore"] == pytest.approx(198.0)
    assert per["R72C758"]["valore"] is None   # senza prezzo


def test_stesso_file_non_si_importa_due_volte(tmp_path, monkeypatch):
    c = connetti(":memory:")
    f = tmp_path / "d.pdf"
    f.write_bytes(b"finto")
    monkeypatch.setattr(s, "leggi_pdf", lambda _p: analizza_testo(TESTO))
    s.importa_distinta(c, f)
    with pytest.raises(s.FileGiaImportato):
        s.importa_distinta(c, f)
