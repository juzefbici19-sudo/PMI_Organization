from datetime import date
from pathlib import Path

import pytest

from gestionale import bilancio as b
from gestionale import dipendenti as dp
from gestionale import servizi as s
from gestionale.db import connetti
from gestionale.distinta_pdf import analizza_testo
from gestionale.web import crea_app

TESTO = (Path(__file__).parent / "fixtures" / "distinta_esempio.txt").read_text(encoding="utf-8")


@pytest.fixture
def conn():
    c = connetti(":memory:")
    s.importa_distinta(c, analizza_testo(TESTO))
    return c


def nuovo(conn, **kw):
    dati = {"nome": "Anna Verdi", "lordo_mensile": 2000, "netto_mensile": 1500, "mensilita": 13,
            "data_assunzione": "2025-01-01", **kw}
    return dp.salva_dipendente(conn, dati)


def test_proposta_e_tredicesima(conn):
    did = nuovo(conn)
    p = dp.proposta_busta(conn, did, 2026, 3)
    assert p["lordo"] == 2000 and p["inps_dip"] == 183.8 and p["inps_ditta"] == 600
    assert p["irpef"] == pytest.approx(2000 - 183.8 - 1500)
    assert p["tfr"] == pytest.approx(2000 * 13 / 13.5 / 12, abs=0.01)
    assert dp.proposta_busta(conn, did, 2026, 12)["lordo"] == 4000


def test_busta_crea_uscite_nel_bilancio_e_si_aggiorna(conn):
    did = nuovo(conn, giorno_pagamento=10)
    dp.registra_busta(conn, did, 2026, 3)
    mov = b.movimenti(conn, "2026-04-01", "2026-04-30")
    per = {r["categoria"]: r for r in mov}
    assert per["Stipendi"]["importo"] == 1500 and per["Stipendi"]["data"] == "2026-04-10"
    assert per["Contributi INPS / INAIL"]["importo"] == pytest.approx(783.8)
    assert per["Imposte (F24)"]["data"] == "2026-04-16"
    assert all(r["pagato"] == 0 for r in mov)
    # correzione con il cedolino vero: aggiorna, non duplica
    dp.registra_busta(conn, did, 2026, 3, {"netto": 1523.4})
    mov = b.movimenti(conn, "2026-04-01", "2026-04-30")
    assert len(mov) == 3
    assert {r["categoria"]: r["importo"] for r in mov}["Stipendi"] == 1523.4


def test_prepara_mese_rispetta_assunzione(conn):
    nuovo(conn, nome="A")
    nuovo(conn, nome="B", data_assunzione="2026-06-01")
    assert dp.prepara_mese(conn, 2026, 3) == 1
    assert dp.prepara_mese(conn, 2026, 3) == 0
    assert dp.prepara_mese(conn, 2026, 6) == 2


def test_tfr_e_manodopera_commessa(conn):
    did = nuovo(conn)
    for m in range(1, 4):
        dp.registra_busta(conn, did, 2026, m)
    assert dp.tfr_maturato(conn, did) == pytest.approx(3 * 160.49, abs=0.05)
    co = conn.execute("SELECT id FROM commesse").fetchone()[0]
    dp.registra_ore(conn, did, co, "2026-03-10", 10)
    m = dp.manodopera_commessa(conn, co)
    assert m[0]["ore"] == 10 and m[0]["costo"] == pytest.approx(10 * dp.costo_orario(conn, did), abs=0.01)
    assert 10 < dp.costo_orario(conn, did) < 40


def test_elimina_busta_toglie_solo_uscite_non_pagate(conn):
    did = nuovo(conn)
    bid = dp.registra_busta(conn, did, 2026, 3)
    bp = conn.execute("SELECT * FROM buste_paga WHERE id=?", (bid,)).fetchone()
    b.segna_pagato(conn, bp["mov_netto_id"])
    dp.elimina_busta(conn, bid)
    rimasti = b.movimenti(conn, "2026-01-01", "2026-12-31")
    assert [r["id"] for r in rimasti] == [bp["mov_netto_id"]]


def test_esempi_dipendenti(conn):
    vero = nuovo(conn)
    dp.registra_busta(conn, vero, 2026, 1)
    dp.carica_esempi(conn)
    assert len(dp.dipendenti(conn)) == 3
    b.elimina_esempi(conn)          # il pulsante del Bilancio toglie anche questi
    assert [d["id"] for d in dp.dipendenti(conn)] == [vero]
    assert len(b.movimenti(conn, "2000-01-01", "2100-01-01")) == 3


def test_pagine(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    r = cl.post("/dipendenti", data={"nome": "Anna", "lordo_mensile": "2.000,00", "netto_mensile": "1500",
                                     "mensilita": "13", "ore_settimanali": "40"}, follow_redirects=True)
    assert r.status_code == 200 and "Anna" in r.get_data(as_text=True)
    oggi = date.today()
    r = cl.post("/dipendenti/prepara", data={"anno": oggi.year, "mese": oggi.month}, follow_redirects=True)
    assert "Preparate 1 buste" in r.get_data(as_text=True)
    assert cl.get(f"/dipendenti/1/busta/{oggi.year}/{oggi.month}").status_code == 200
    r = cl.post(f"/dipendenti/1/busta/{oggi.year}/{oggi.month}", data={"netto": "1.512,30"},
                follow_redirects=True)
    assert "1.512,30" in r.get_data(as_text=True)
    r = cl.post("/dipendenti/esempi", follow_redirects=True)
    assert "Mario Rossi" in r.get_data(as_text=True)
    assert cl.get("/dipendenti/2").status_code == 200
    assert cl.get("/bilancio").status_code == 200
