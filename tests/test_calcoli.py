"""Verifica dei calcoli con casi scritti a mano: arrotondamenti, IVA, sconti, ricarichi, conversioni, valori."""
from gestionale import materiali as m
from gestionale import preventivi as pv
from gestionale import servizi as s
from gestionale.db import connetti
from gestionale.numeri import cent


def test_cent_arrotonda_il_5_per_eccesso():
    assert round(1.005, 2) == 1.0 and cent(1.005) == 1.01        # round() sbaglia sul valore binario
    assert round(0.125, 2) == 0.12 and cent(0.125) == 0.13       # round() arrotonda al pari
    assert cent(2.255) == 2.26 and cent(-2.255) == -2.26
    assert cent(None) is None and cent(10) == 10.0 and cent(0.1 + 0.2) == 0.3


def test_preventivo_righe_al_centesimo_iva_e_sconto():
    c = connetti(":memory:")
    pid = pv.crea(c, cliente="Prova", iva_pct=22)
    pv.aggiungi_riga(c, pid, descrizione="Guarnizione", quantita=3, costo_unitario=0.2, prezzo_unitario=0.335)
    pv.aggiungi_riga(c, pid, descrizione="Vite", quantita=7, costo_unitario=0.0333, prezzo_unitario=0.0555)
    t = pv.totali(c, pid)
    # 3 x 0,335 = 1,005 -> 1,01 ; 7 x 0,0555 = 0,3885 -> 0,39 ; costo 0,60 + 0,2331 -> 0,23
    assert (t["subtotale"], t["costo"]) == (1.40, 0.83)
    assert (t["imponibile"], t["iva"], t["totale"], t["margine"]) == (1.40, 0.31, 1.71, 0.57)
    c.execute("UPDATE preventivi SET sconto_pct = 12.5 WHERE id = ?", (pid,))
    pv.aggiungi_riga(c, pid, descrizione="Finestra", quantita=1, costo_unitario=400, prezzo_unitario=650)
    t = pv.totali(c, pid)
    # 651,40 - 12,5% (81,425 -> 81,43) = 569,97 ; IVA 22% = 125,3934 -> 125,39
    assert (t["subtotale"], t["sconto"], t["imponibile"], t["iva"], t["totale"]) == \
        (651.40, 81.43, 569.97, 125.39, 695.36)
    assert round(t["imponibile"] + t["iva"], 2) == t["totale"]


def test_prezzo_di_vendita_dal_ricarico():
    art = {"iva_pct": 22, "ricarico_tipo": "pct", "ricarico_valore": 30}
    assert m.prezzo_vendita(art, 100) == (130.0, 158.6)
    assert m.prezzo_vendita({**art, "ricarico_tipo": "euro", "ricarico_valore": 15}, 100) == (115.0, 140.3)
    assert m.prezzo_vendita({**art, "ricarico_tipo": "lordo", "ricarico_valore": 122}, None) == (100.0, 122.0)
    assert m.prezzo_vendita({**art, "ricarico_tipo": "netto", "ricarico_valore": 80, "iva_pct": 10}, None) \
        == (80.0, 88.0)
    assert m.prezzo_vendita({**art, "ricarico_tipo": None}, 100) == (None, None)
    assert m.prezzo_vendita(art, None) == (None, None)


def test_valore_con_conversione_e_unita_non_convertibile():
    c = connetti(":memory:")
    s.assicura_articolo(c, "PR1", um="barre", famiglia="profilo", lunghezza_barra_m=6.5, peso_kg_m=1.2)
    s.aggiungi_prezzo(c, "PR1", 4.10, "kg", "2026-01-01")
    art = s.articolo(c, "PR1")
    p, v = s.valore(c, art, 3, "2026-06-01")           # 3 barre x 6,5 m x 1,2 kg/m = 23,4 kg x 4,10
    assert v == 95.94
    s.assicura_articolo(c, "VT1", um="pz")
    s.aggiungi_prezzo(c, "VT1", 2.5, "kg", "2026-01-01")   # prezzo al kg su un articolo a pezzi
    p, v = s.valore(c, s.articolo(c, "VT1"), 10, "2026-06-01")
    assert p is not None and v is None                  # niente errore: valore sconosciuto
    assert pv.costo_articolo(c, "VT1")["costo"] is None


def test_prezzo_valido_alla_data_e_fornitore_preferito():
    c = connetti(":memory:")
    s.assicura_articolo(c, "A1", um="pz")
    s.aggiungi_prezzo(c, "A1", 10, "pz", "2026-01-01", fornitore="Uno")
    s.aggiungi_prezzo(c, "A1", 12, "pz", "2026-06-01", fornitore="Uno")
    s.aggiungi_prezzo(c, "A1", 9, "pz", "2026-07-01", fornitore="Due")
    aid = s.articolo(c, "A1")["id"]
    assert s.prezzo_valido(c, aid, "2026-03-01")["prezzo"] == 10
    assert s.prezzo_valido(c, aid, "2026-08-01")["prezzo"] == 9          # l'ultimo, di chiunque
    uno = c.execute("SELECT id FROM fornitori WHERE nome = 'Uno'").fetchone()[0]
    c.execute("UPDATE articoli SET fornitore_id = ? WHERE id = ?", (uno, aid))
    assert s.prezzo_valido(c, aid, "2026-08-01")["prezzo"] == 12         # quello del preferito
    assert s.prezzo_valido(c, aid, "2025-12-31") is None


def test_controllo_date_fattura():
    from datetime import date
    from gestionale.fatture import controlla_date
    oggi = date(2026, 12, 16)
    assert controlla_date("2026-12-10", ["2027-01-31"], oggi) == []
    av = controlla_date("2026-12-26", ["2026-10-21", "2027-01-31"], oggi)
    assert len(av) == 2 and "futuro" in av[0] and "21/10/2026" in av[1] and "31/01" not in av[1]
    assert "vecchia" in controlla_date("2006-01-01", [], oggi)[0]
    assert controlla_date("", ["x"], oggi) == [] and controlla_date("2026-12-01", [None, "boh"], oggi) == []
