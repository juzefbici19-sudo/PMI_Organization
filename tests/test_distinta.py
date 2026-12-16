from datetime import date
from pathlib import Path

from gestionale.distinta_pdf import analizza_testo

TESTO = (Path(__file__).parent / "fixtures" / "distinta_esempio.txt").read_text(encoding="utf-8")


def test_intestazione():
    d = analizza_testo(TESTO)
    assert d.riferimento == "2421/2026"
    assert d.data_documento == date(2026, 9, 24)
    assert d.righe_non_riconosciute == []


def test_conteggi_per_famiglia():
    d = analizza_testo(TESTO)
    assert len(d.per_famiglia("profilo")) == 8
    assert len(d.per_famiglia("accessorio")) == 17
    assert len(d.per_famiglia("guarnizione")) == 7
    assert len(d.per_famiglia("riempimento")) == 4


def test_profili_totali_come_nel_pdf():
    profili = analizza_testo(TESTO).per_famiglia("profilo")
    assert sum(p.n_barre for p in profili) == 41
    assert round(sum(p.peso_kg for p in profili), 3) == 291.369
    r = next(p for p in profili if p.codice == "R72C758")
    assert r.descrizione == "Telaio mobile"
    assert r.serie == "R72 T.T. 1.3"
    assert r.lunghezza_barra_m == 6.8 and r.sfrido_pct == 8.0
    assert r.peso_kg_m == 1.431


def test_descrizioni_su_piu_righe():
    d = analizza_testo(TESTO)
    per_codice = {r.codice: r for r in d.righe}
    assert per_codice["A.0228.EN"].descrizione == "Angolo stampato per guarnizione di precamera"
    assert per_codice["G117.2001"].descrizione == "Guarnizione battuta e vetro pvc coestruso"
    assert per_codice["G117.2001"].quantita == 165 and per_codice["G117.2001"].um == "m"
    assert per_codice["GIESSE FLASH"].sistema == "UNIVERSALE"


def test_vetri_in_metri_quadri():
    vetri = analizza_testo(TESTO).per_famiglia("riempimento")
    assert sum(v.n_pezzi for v in vetri) == 17
    assert round(sum(v.quantita for v in vetri), 2) == 13.04
    assert vetri[1].larghezza_mm == 431 and vetri[1].altezza_mm == 1715
    assert vetri[1].codice_ident == "DPC.2v"
