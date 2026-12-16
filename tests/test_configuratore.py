import json
from datetime import date
from pathlib import Path

import pytest

from gestionale import cataloghi as ct
from gestionale import configuratore as cf
from gestionale import formule as fo
from gestionale import magazzino as mg
from gestionale import ottimizza as ot
from gestionale import preventivi as pv
from gestionale.db import connetti

PE75 = Path(__file__).resolve().parent.parent / "gestionale" / "cataloghi_dati" / "pe75tt_hi_2025.json"
VETRI = {"nome": "Vetri prova", "tipo": "vetri",
         "articoli": [{"codice": "VT-4-16-4", "descrizione": "Vetrocamera 4/16/4", "famiglia": "riempimento",
                       "um": "m2", "prezzo": "40", "um_prezzo": "m2"}],
         "vetri": [{"codice": "VT-4-16-4", "composizione": "4/16/4 basso emissivo", "spessore_mm": 24, "ug": 1.1,
                    "rw": 32, "kg_m2": 20, "psi": 0.04, "minimo_m2": 0.5}]}


# ------------------------------------------------------------------ formule

def test_formule_come_nei_cataloghi():
    v = {"L": 1000, "H": 1400, "Ht": 450}
    assert fo.calcola("H+44", v) == 1444
    assert fo.calcola("L/2-24,5", v) == 475.5
    assert fo.calcola("2L+3H", v) == 6200
    assert fo.calcola("2(L+H)", v) == 4800
    assert fo.calcola("(L/2 - 135,5)", v) == 364.5
    assert fo.calcola("H-ht-92", v) == 858            # maiuscole/minuscole indifferenti
    assert fo.calcola(" -L + 2 ", v) == -998
    for sbagliata in ("H+", "L**2", "__import__('os')", "L;H", "H+X"):
        with pytest.raises(fo.ErroreFormula):
            fo.calcola(sbagliata, v)
    assert fo.valida("L/2-24,5", {"L", "H"}) is None
    assert "sconosciuta" in fo.valida("H-Ht", {"L", "H"})
    assert fo.variabili_usate("H-Ht-92") == {"H", "Ht"} and fo.variabili_usate("L;H") == set()
    assert fo.numero("1.234,5") == 1234.5 and fo.numero("24,5") == 24.5 and fo.numero("") is None


# ------------------------------------------------------------------ ottimizzazione

def test_ottimizza_lama_intestatura_e_avanzi():
    pezzi = [ot.Pezzo(2000, "A"), ot.Pezzo(2000, "B"), ot.Pezzo(1500, "C"), ot.Pezzo(900, "D")]
    r = ot.ottimizza(pezzi, 6500, lama=5, intestatura=50, sfrido_min=800)
    assert r["n_barre"] == 1 and r["netto_mm"] == 6400 and r["lama_mm"] == 20
    # 6500 - 50 intestatura - 6400 - 4 tagli da 5 = 30 mm di scarto (piu' l'intestatura)
    assert r["barre"][0]["residuo"] == 30 and r["scarto_mm"] == 80 and r["avanzi_mm"] == []
    assert r["pagata_mm"] == 6500

    r = ot.ottimizza([ot.Pezzo(3000, "A")], 6500, lama=5, intestatura=50, lati_intestatura=2, sfrido_min=800)
    assert r["avanzi_mm"] == [3395] and r["pagata_mm"] == 3105      # l'avanzo torna in magazzino: non si paga
    r = ot.ottimizza([ot.Pezzo(7000, "lungo"), ot.Pezzo(1000, "corto")], 6500, sfrido_min=800)
    assert len(r["troppo_lunghi"]) == 1 and r["n_barre"] == 1


def test_ottimizza_usa_prima_gli_spezzoni():
    r = ot.ottimizza([ot.Pezzo(1000, "A"), ot.Pezzo(700, "B")], 6500, lama=5, intestatura=50, sfrido_min=800,
                     spezzoni=[(7, 1200), (8, 2500)])
    assert r["n_barre"] == 0 and r["spezzoni_usati"]
    assert all(b["tipo"] == "spezzone" for b in r["barre"])


# ------------------------------------------------------------------ cataloghi

def _db(tmp_path):
    c = connetti(tmp_path / "t.db")
    fid = c.execute("INSERT INTO fornitori (nome) VALUES ('PR Building')").lastrowid
    c.commit()
    ct.importa_dati(c, json.loads(PE75.read_text(encoding="utf-8")), fornitore_id=fid)
    ct.importa_dati(c, VETRI, fornitore_id=fid)
    return c, fid


def _schema(c, nome):
    return c.execute("SELECT id FROM schemi WHERE nome = ?", (nome,)).fetchone()["id"]


def _articolo(c, codice):
    return c.execute("SELECT id FROM articoli WHERE codice = ?", (codice,)).fetchone()["id"]


def test_catalogo_pe75_si_carica_senza_doppioni(tmp_path):
    c, fid = _db(tmp_path)
    cats = ct.elenco(c)
    pe = next(x for x in cats if x["nome"] == "PE75TT HI")
    assert [f["nome"] for f in pe["fornitori"]] == ["PR Building"] and pe["marca"] == "PR Building System"
    assert pe["n_schemi"] == 5 and pe["da_verificare"] > 0
    n_art = c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0]
    # ricaricare lo stesso catalogo aggiorna, non duplica
    esito = ct.importa_dati(c, json.loads(PE75.read_text(encoding="utf-8")), fornitore_id=fid)
    assert esito["aggiornato"] and esito["articoli_nuovi"] == 0
    assert c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0] == n_art
    assert c.execute("SELECT COUNT(*) FROM cataloghi WHERE nome = 'PE75TT HI'").fetchone()[0] == 1
    # le formule del catalogo sono tutte calcolabili (manca solo la regola dell'asta, da compilare)
    for sc in ct.schemi_di(c, ct.serie_attive(c)[0]["id"]):
        assert all("Asta" in e for e in ct.controlla_schema(c, sc["id"]))


def test_import_rifiuta_formule_e_codici_sbagliati(tmp_path):
    c = connetti(tmp_path / "t.db")
    dati = {"nome": "Prova", "articoli": [], "serie": [{"nome": "S", "schemi": [
        {"nome": "T", "righe": [{"tipo": "profilo", "codice": "X1", "pezzi": "2", "misura": "H+Q"}]}]}]}
    p = ct.anteprima_dati(c, dati)
    assert p["errori"] and p["codici_mancanti"] == ["X1"]
    with pytest.raises(ValueError):
        ct.importa_dati(c, dati)
    assert c.execute("SELECT COUNT(*) FROM cataloghi").fetchone()[0] == 0


def test_excel_andata_e_ritorno(tmp_path):
    c, fid = _db(tmp_path)
    cid = c.execute("SELECT id FROM cataloghi WHERE nome = 'PE75TT HI'").fetchone()["id"]
    dati = ct.esporta_dati(c, cid)
    f = ct.scrivi_excel(dati, tmp_path / "pe75.xlsx")
    letto = ct.leggi_excel(f)
    assert letto["nome"] == "PE75TT HI" and len(letto["serie"][0]["schemi"]) == 5
    sc_a = {s["nome"]: s for s in dati["serie"][0]["schemi"]}
    for sc in letto["serie"][0]["schemi"]:
        orig = sc_a[sc["nome"]]
        assert [(r["codice"], r["pezzi"], r["misura"]) for r in sc["righe"]] == \
            [(r["codice"], r["pezzi"], r["misura"]) for r in orig["righe"]]
        assert sc["ferramenta"] == orig["ferramenta"] and set(sc["variabili"]) == set(orig["variabili"])
    assert ct.anteprima_dati(c, {**letto, "fornitore_id": fid})["aggiorna_id"] == cid
    ct.scrivi_excel(None, tmp_path / "vuoto.xlsx")        # il modello vuoto si legge con un errore chiaro
    with pytest.raises(ValueError, match="nome"):
        ct.leggi_excel(tmp_path / "vuoto.xlsx")


# ------------------------------------------------------------------ calcolo delle posizioni

def _prezzi(c):
    """Profili a 10 €/kg (listino), accessori e guarnizioni a 1 € (inseriti a mano)."""
    serie_id = ct.serie_attive(c)[0]["id"]
    assert ct.imposta_prezzo_serie(c, serie_id, 10, "2026-01-01") > 20
    for (aid,) in c.execute("SELECT id FROM articoli WHERE famiglia IN ('accessorio', 'guarnizione')").fetchall():
        um = c.execute("SELECT um FROM articoli WHERE id = ?", (aid,)).fetchone()[0]
        c.execute("INSERT INTO prezzi (articolo_id, prezzo, um_prezzo, valido_dal) VALUES (?,?,?,?)",
                  (aid, 1, um, "2026-12-01"))
    c.commit()


def test_finestra_1_anta_come_il_catalogo(tmp_path):
    c, _ = _db(tmp_path)
    pid = pv.crea(c, cliente="Rossi")
    pos = cf.salva(c, pid, {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1000, "altezza_mm": 1400})
    calc = cf.calcolo_salvato(cf.posizione(c, pos))
    m = {r["descrizione"]: r for r in calc["righe"]}
    assert (m["Montante telaio"]["misura"], m["Montante telaio"]["pezzi"]) == (1444, 2)       # H+44
    assert m["Traverso superiore telaio"]["misura"] == 1044                                     # L+44
    assert m["Montante anta"]["misura"] == 1355           # H-44 e -1 mm di tolleranza
    assert m["Traverso anta"]["misura"] == 955            # L-44 e -1 mm (mono anta)
    assert (m["Fermavetro verticale"]["misura"], m["Fermavetro orizzontale"]["misura"]) == (1216, 816)
    assert (m["Vetro"]["misura"], m["Vetro"]["misura2"]) == (849, 1249)
    assert m["Guarnizione centrale di tenuta"]["quantita"] == pytest.approx(4.8 * 1.05)     # 2L+2H + 5%
    assert m["Cerniera a 2 ali"]["pezzi"] == 1            # anta-ribalta: l'altra cerniera e' nel kit
    assert "Asta di chiusura" not in m and "Cremonese" not in m     # anta-ribalta: sono nel kit
    assert any("fermavetro" in x for x in calc["controlli"]) and any("Vetro non scelto" in x for x in calc["controlli"])
    assert calc["esterno_l"] == 1044 and calc["superficie_m2"] == pytest.approx(1.044 * 1.444, abs=1e-3)

    # punta lunga: si toglie l'aletta (22 mm per lato) e si torna alle stesse misure di luce
    pl = cf.calcola(c, {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1044, "altezza_mm": 1444,
                        "tipo_misura": "punta_lunga"})
    assert (pl["L"], pl["H"]) == (1000, 1400)
    # anta a battente: 2 cerniere e niente kit
    bat = cf.calcola(c, {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1000, "altezza_mm": 1400,
                         "ante": [{"apertura": "anta", "cerniere": "dx"}]})
    mb = {r["descrizione"]: r for r in bat["righe"]}
    assert mb["Cerniera a 2 ali"]["pezzi"] == 2 and "Kit completo anta-ribalta" not in mb
    assert "regola di taglio da compilare nel catalogo" in mb["Asta di chiusura"]["avvisi"]


def test_due_ante_tolleranza_e_portafinestra_con_traverso(tmp_path):
    c, _ = _db(tmp_path)
    due = cf.calcola(c, {"schema_id": _schema(c, "Finestra 2 ante"), "larghezza_mm": 1200, "altezza_mm": 1400})
    m = {r["descrizione"]: r for r in due["righe"]}
    assert m["Traverso anta"]["misura"] == 575 and m["Traverso anta"]["pezzi"] == 4   # L/2-24,5 e -0,5
    assert m["Cerniera a 2 ali"]["pezzi"] == 3                # 2 ante: una anta-ribalta e una a battente
    pf = cf.calcola(c, {"schema_id": _schema(c, "Portafinestra 2 ante con traverso"), "larghezza_mm": 1200,
                        "altezza_mm": 2200, "variabili": {"Ht": 500}})
    v = {r["descrizione"]: r for r in pf["righe"] if r["tipo"] == "vetro"}
    assert (v["Vetro superiore"]["misura2"], v["Vetro inferiore"]["misura2"]) == (2200 - 500 - 59, 500 - 227)
    assert not any(a.startswith("Ht non indicato") for a in pf["avvisi"])
    senza = cf.calcola(c, {"schema_id": _schema(c, "Portafinestra 2 ante con traverso"), "larghezza_mm": 1200,
                           "altezza_mm": 2200})
    assert any(a.startswith("Ht non indicato") for a in senza["avvisi"])


def test_prezzi_fonti_uw_e_correzioni(tmp_path):
    c, _ = _db(tmp_path)
    _prezzi(c)
    vetro = _articolo(c, "VT-4-16-4")
    fv = _articolo(c, "PR50561")
    pos = {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1000, "altezza_mm": 1400, "vetro_id": vetro,
           "fermavetro_id": fv}
    calc = cf.calcola(c, pos, zona="E")
    m = {r["descrizione"]: r for r in calc["righe"]}
    assert m["Fermavetro verticale"]["codice"] == "PR50561"
    v = next(r for r in calc["righe"] if r["tipo"] == "vetro")
    assert v["descrizione"] == "Vetro 4/16/4 basso emissivo" and v["codice"] == "VT-4-16-4"
    assert v["quantita"] == pytest.approx(0.849 * 1.249, abs=1e-4)
    assert v["costo"] == pytest.approx(0.849 * 1.249 * 40, abs=0.01)
    assert m["Montante telaio"]["prezzo"]["fonte"] == "listino"
    assert m["Squadretta anta"]["prezzo"]["fonte"] == "manuale" and m["Squadretta anta"]["costo"] == 4
    telaio = next(b for b in calc["barre"] if b["codice"] == "PR78101")
    assert telaio["costo"] == pytest.approx(telaio["pagata_mm"] / 1000 * 1.393 * 10, abs=0.01)
    # Uw = (Ag·Ug + Af·Uf + lg·Ψ) / Aw con 15 mm di vetro coperto per lato
    ag = (0.849 - 0.03) * (1.249 - 0.03)
    lg = 2 * ((0.849 - 0.03) + (1.249 - 0.03))
    aw = 1.044 * 1.444
    atteso = (ag * 1.1 + (aw - ag) * 1.6 + lg * 0.04) / aw
    assert calc["uw"]["uw"] == round(atteso, 2)
    assert any("zona E" in x for x in calc["controlli"])        # Uw sopra 1,30
    assert calc["peso"] > 0 and calc["peso_anta"] > 0
    # prezzo: costi diretti + 10% spese generali + 30% ricarico
    diretti = calc["costo"]["materiali"] + calc["costo"]["lavorazione"]
    assert calc["prezzo"]["unitario"] == pytest.approx(diretti * 1.1 * 1.3, abs=0.02)

    # il prezzo scritto a mano nella posizione vince; la correzione a mano di una riga resta segnata
    rid = m["Squadretta anta"]["riga_id"]
    pos2 = {**pos, "modifiche": {"prezzi": {str(_articolo(c, "PRA71")): "2,5"}, str(rid): {"pezzi": 6}}}
    calc2 = cf.calcola(c, pos2)
    m2 = {r["descrizione"]: r for r in calc2["righe"]}
    assert m2["Squadretta anta"]["costo"] == 15 and m2["Squadretta anta"]["modificata"]
    assert m2["Squadretta anta"]["prezzo"]["fonte"] == "posizione"
    # prezzo vecchio: avviso
    c.execute("UPDATE prezzi SET valido_dal = '2025-01-01' WHERE articolo_id = ?", (_articolo(c, "PRA71"),))
    calc3 = cf.calcola(c, pos)
    assert "prezzo vecchio" in {r["descrizione"]: r for r in calc3["righe"]}["Squadretta anta"]["avvisi"]


def test_preventivo_con_posizioni_totali_revisione_e_commessa(tmp_path):
    c, fid = _db(tmp_path)
    _prezzi(c)
    pid = pv.crea(c, cliente="Bianchi")
    p1 = cf.salva(c, pid, {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1000, "altezza_mm": 1400,
                           "quantita": 2, "posa": 1, "vetro_id": _articolo(c, "VT-4-16-4"),
                           "fermavetro_id": _articolo(c, "PR50561")})
    cf.salva(c, pid, {"modalita": "rivendita", "nome": "Portoncino", "fornitore_id": fid, "codice_fornitore": "PT-1",
                      "descrizione": "Portoncino blindato", "prezzo_acquisto": 900, "larghezza_mm": 900,
                      "altezza_mm": 2100, "prezzo_manuale": 1500, "scheda": {"uw": 1.2}})
    r1 = cf.posizione(c, p1)
    t = pv.totali(c, pid)
    assert t["posizioni"] == 2
    atteso_prezzo = (r1["prezzo_unitario"] + r1["prezzo_posa"]) * 2 + 1500
    assert t["subtotale"] == pytest.approx(atteso_prezzo, abs=0.05)
    assert t["per_tipo"]["posa"]["costo"] == pytest.approx(r1["costo_posa"] * 2, abs=0.01)
    assert t["spese_generali"] > 0 and t["utile"] < t["margine"]
    # costi diretti in commessa: senza spese generali
    a = pv.anteprima_accettazione(c, pid)
    assert a["dopo"]["costo_previsto"] == pytest.approx(r1["costo_materiali"] * 2 + 900, abs=0.05)
    # revisione: le posizioni passano con il loro calcolo
    rev = pv.duplica(c, pid)
    assert len(cf.posizioni(c, rev)) == 2 and pv.totali(c, rev)["subtotale"] == t["subtotale"]
    # materiali per l'impegno del magazzino: profili in barre, vetri in m2
    mat = mg.materiali_preventivo(c, pid)
    assert mat[_articolo(c, "VT-4-16-4")] == pytest.approx(0.849 * 1.249 * 2, abs=1e-3)
    assert 0 < mat[_articolo(c, "PR78101")] < 3
    # ordini: vetri e rivendita
    vetri = cf.ordine_vetri(c, [pid])
    assert vetri[0]["pezzi"] == 2 and vetri[0]["larghezza"] == 849
    riv = cf.ordini_rivendita(c, [pid])
    assert riv[0]["fornitore"] == "PR Building" and riv[0]["totale"] == 900
    pv.elimina(c, rev)
    assert not cf.posizioni(c, rev)


def test_lista_di_taglio_e_spezzoni(tmp_path):
    c, _ = _db(tmp_path)
    pid = pv.crea(c, cliente="Verdi")
    cf.salva(c, pid, {"schema_id": _schema(c, "Finestra 2 ante"), "larghezza_mm": 1200, "altezza_mm": 1400,
                      "quantita": 3, "fermavetro_id": _articolo(c, "PR50561")})
    lista = cf.lista_taglio(c, [pid])
    telaio = next(p for p in lista["profili"] if p["codice"] == "PR78101")
    assert sum(len(b["pezzi"]) for b in telaio["barre"]) == 3 * 4      # 2 montanti + 2 traversi per finestra
    esito = cf.registra_taglio(c, [pid])
    assert esito["spezzoni_nuovi"] == len(cf.spezzoni_disponibili(c)) > 0
    # la volta dopo gli spezzoni si usano prima delle barre nuove
    di_nuovo = cf.lista_taglio(c, [pid])
    assert any(p["spezzoni_usati"] for p in di_nuovo["profili"])
    sid = cf.spezzoni_disponibili(c)[0]["id"]
    cf.scarta_spezzone(c, sid)
    assert sid not in [s["id"] for s in cf.spezzoni_disponibili(c)]


def test_errori_chiari(tmp_path):
    c, _ = _db(tmp_path)
    pid = pv.crea(c, cliente="X")
    with pytest.raises(ValueError, match="tipologia"):
        cf.salva(c, pid, {"larghezza_mm": 1000, "altezza_mm": 1000})
    with pytest.raises(ValueError, match="Misure"):
        cf.salva(c, pid, {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 40, "altezza_mm": 1000,
                          "tipo_misura": "punta_lunga"})
    assert not cf.posizioni(c, pid)
    with pytest.raises(ValueError):
        cf.salva_impostazioni(c, {"conf_lama_mm": "cinque"})
    cf.salva_impostazioni(c, {"conf_lama_mm": "4,5"})
    assert cf.impostazione(c, "conf_lama_mm") == 4.5


# ------------------------------------------------------------------ ferramenta, predefiniti, revisioni, annulla

DATI = Path(__file__).resolve().parent.parent / "gestionale" / "cataloghi_dati"


def _db_ferramenta(tmp_path):
    c, fid = _db(tmp_path)
    for nome, forn in (("giesse_futura_3d.json", "Giesse"), ("roto_nx_pista16.json", "Roto")):
        f = c.execute("INSERT INTO fornitori (nome) VALUES (?)", (forn,)).lastrowid
        c.commit()
        ct.importa_dati(c, json.loads((DATI / nome).read_text(encoding="utf-8")), fornitore_id=f)
    return c, fid


def test_kit_giesse_aste_tagliate_e_sistema_scelto(tmp_path):
    c, _ = _db_ferramenta(tmp_path)
    assert cf.sistema_predefinito(c, "camera_europea") == "Giesse Futura 3D R"     # dalle impostazioni
    assert "Giesse Futura 3D 130" in ct.sistemi_ferramenta(c, "camera_europea")
    pos = {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1000, "altezza_mm": 1400,
           "variabili": {"Hm": 500}, "ante": [{"apertura": "anta_ribalta", "cerniere": "sx"}]}
    calc = cf.calcola(c, pos)
    assert calc["sistema_ferramenta"] == "Giesse Futura 3D R"
    nome = lambda r: r["descrizione"].split(": ")[-1].split(" (")[0]      # noqa: E731  "Kit: Asta B (...)"
    aste = {nome(r): r for r in calc["righe"] if r.get("gruppo") == "asta"}
    # anta 955 x 1355: B = HA-Hm-202, C = Hm-204, E = HA/2-90 (anta oltre 1200), A2 = LA-513 (581-1000)
    assert (aste["Asta B"]["misura"], aste["Asta C"]["misura"]) == (653, 296)
    assert aste["Asta E"]["misura"] == 587.5 and aste["Asta A2"]["misura"] == 442
    assert "Asta F" not in aste and all(a["codice"] == "PR50550" for a in aste.values())
    descr = [r["descrizione"] for r in calc["righe"]]
    assert any("T2" in d for d in descr) and not any("T1" in d for d in descr)
    assert "Cremonese" not in descr and calc["kit"] == ["Giesse Futura 3D R anta-ribalta"]
    # stesso serramento con l'altro sistema
    calc130 = cf.calcola(c, {**pos, "sistema_ferramenta": "Giesse Futura 3D 130"})
    aste130 = {nome(r): r["misura"] for r in calc130["righe"] if r.get("gruppo") == "asta"}
    assert aste130["Asta B"] == 1355 - 500 - 207 and aste130["Asta A2"] == 955 - 510


def test_kit_roto_pista16_lato_cerniere(tmp_path):
    c, _ = _db_ferramenta(tmp_path)
    calc = cf.calcola(c, {"schema_id": _schema(c, "Finestra 2 ante pista 16"), "larghezza_mm": 1200,
                          "altezza_mm": 1400, "ante": [{"apertura": "anta", "cerniere": "sx"},
                                                       {"apertura": "anta_ribalta", "cerniere": "dx"}]})
    assert calc["sistema_ferramenta"] == "Roto NX"
    codici = {r["codice"] for r in calc["righe"] if r.get("codice")}
    assert {"2007202", "787228"} <= codici and not {"2007201", "787227"} & codici     # solo i pezzi destri
    battente = next(r for r in calc["righe"] if r["descrizione"] == "Kit ferramenta anta (battente)")
    assert "nessun kit del sistema Roto NX" in battente["avvisi"][0]      # il kit Roto a battente manca ancora


def test_valori_predefiniti(tmp_path):
    c, _ = _db_ferramenta(tmp_path)
    vetro = _articolo(c, "VT-4-16-4")
    cf.salva_predefiniti(c, {"schema_id": str(_schema(c, "Finestra 2 ante")), "vetro_id": str(vetro), "posa": "1",
                             "sistema_camera_europea": "Giesse Futura 3D 130", "tipo_misura": "punta_lunga"})
    nuova = cf.posizione_nuova(c)
    assert nuova["schema_id"] == _schema(c, "Finestra 2 ante") and nuova["vetro_id"] == vetro
    assert nuova["posa"] == 1 and nuova["tipo_misura"] == "punta_lunga" and "prezzo_acquisto" in nuova
    assert cf.sistema_predefinito(c, "camera_europea") == "Giesse Futura 3D 130"
    with pytest.raises(ValueError, match="Vetro"):
        cf.salva_predefiniti(c, {"vetro_id": "99999"})
    with pytest.raises(ValueError, match="Misure"):
        cf.salva_predefiniti(c, {"tipo_misura": "a occhio"})


def test_revisione_con_i_prezzi_di_oggi(tmp_path):
    c, _ = _db(tmp_path)
    _prezzi(c)
    pid = pv.crea(c, cliente="Neri")
    cf.salva(c, pid, {"schema_id": _schema(c, "Finestra 1 anta"), "larghezza_mm": 1000, "altezza_mm": 1400})
    info = pv.costo_articolo(c, "PRA200")
    pv.aggiungi_riga(c, pid, descrizione="Squadrette di scorta", quantita=10, costo_unitario=info["costo"],
                     prezzo_unitario=info["costo"] * 1.5, codice="PRA200", articolo_id=info["articolo_id"])
    prima = pv.totali(c, pid)["imponibile"]
    aid = _articolo(c, "PRA200")
    c.execute("INSERT INTO prezzi (articolo_id, prezzo, um_prezzo, valido_dal) VALUES (?, 2, 'pz', ?)",
              (aid, date.today().isoformat()))
    c.commit()
    rev = pv.duplica(c, pid)
    riga = pv.righe(c, rev)[0]
    assert riga["costo_unitario"] == 2 and riga["prezzo_unitario"] == pytest.approx(3)     # stesso ricarico
    assert pv.totali(c, rev)["imponibile"] > prima and pv.totali(c, pid)["imponibile"] == prima
    assert pv.preventivo(c, rev)["numero"].endswith("-R1")
    nuovo = pv.duplica(c, pid, nuovo=True, prezzi_oggi=False)
    p = pv.preventivo(c, nuovo)
    assert p["origine_id"] is None and "-R" not in p["numero"] and pv.righe(c, nuovo)[0]["costo_unitario"] == 1


def test_modifica_di_piu_serramenti_e_annulla(tmp_path):
    from gestionale import storico as st
    c, _ = _db_ferramenta(tmp_path)
    pid = pv.crea(c, cliente="Gialli")
    sc = _schema(c, "Finestra 1 anta")
    with st.operazione(c, pid, "Aggiunto Pos. 1"):
        p1 = cf.salva(c, pid, {"schema_id": sc, "larghezza_mm": 1000, "altezza_mm": 1400, "posa": 1})
    with st.operazione(c, pid, "Aggiunto Pos. 2"):
        p2 = cf.salva(c, pid, {"schema_id": sc, "larghezza_mm": 800, "altezza_mm": 1200, "posa": 1})
    vetro = _articolo(c, "VT-4-16-4")
    with st.operazione(c, pid, "Modificati 2 serramenti"):
        esito = cf.modifica_massa(c, pid, [p1, p2], {"vetro_id": vetro, "posa": 0, "ricarico_pct": 40,
                                                     "sistema_ferramenta": "Giesse Futura 3D 130"})
    assert esito["cambiati"] == 2
    r = cf.posizione(c, p1)
    assert (r["vetro_id"], r["posa"], r["ricarico_pct"], r["sistema_ferramenta"]) == (vetro, 0, 40, "Giesse Futura 3D 130")
    assert cf.calcolo_salvato(r)["sistema_ferramenta"] == "Giesse Futura 3D 130"
    with pytest.raises(ValueError, match="Scegli"):
        cf.modifica_massa(c, pid, [p1], {})
    # un cambio fatto per altre vie blocca l'annulla: niente sovrascritto
    c.execute("UPDATE posizioni SET nome = 'altro' WHERE id = ?", (p2,))
    c.commit()
    with pytest.raises(ValueError, match="cambiato dopo"):
        pv.annulla(c, pid)
    c.execute("UPDATE posizioni SET nome = 'Pos. 2' WHERE id = ?", (p2,))
    c.commit()
    assert pv.annulla(c, pid) == "Modificati 2 serramenti"
    r = cf.posizione(c, p1)
    assert (r["vetro_id"], r["posa"], r["ricarico_pct"], r["sistema_ferramenta"]) == (None, 1, None, None)
    assert cf.calcolo_salvato(r)["sistema_ferramenta"] == "Giesse Futura 3D R"       # ricalcolato
    # serramento tolto e rimesso, salvataggi ravvicinati uniti in un passo
    with st.operazione(c, pid, "Tolto Pos. 2"):
        cf.elimina(c, pid, p2)
    assert pv.annulla(c, pid) == "Tolto Pos. 2" and cf.posizione(c, p2)["calcolato_il"] is not None
    for L in (1100, 1150):
        with st.operazione(c, pid, "Modificato Pos. 1", chiave=f"pos:{p1}"):
            cf.salva(c, pid, {"larghezza_mm": L}, p1)
    assert pv.annulla(c, pid) == "Modificato Pos. 1" and cf.posizione(c, p1)["larghezza_mm"] == 1000
    assert pv.annulla(c, pid) == "Aggiunto Pos. 2" and cf.posizione(c, p2) is None
    pv.annulla(c, pid)
    with pytest.raises(ValueError, match="niente"):
        pv.annulla(c, pid)


def test_whatsapp_numero_e_stato_inviato(tmp_path):
    c, _ = _db(tmp_path)
    assert pv.telefono_whatsapp("333 123 4567") == "393331234567"
    assert pv.telefono_whatsapp("+41 79 123 45 67") == "41791234567"
    assert pv.telefono_whatsapp("0039 0461 123456") == "390461123456"
    assert pv.telefono_whatsapp("12") is None
    cid = c.execute("INSERT INTO clienti (nome) VALUES ('Bruni')").lastrowid
    c.commit()
    pid = pv.crea(c, cliente="Bruni")
    assert pv.preventivo(c, pid)["cliente_id"] == cid
    esito = pv.segna_inviato_whatsapp(c, pid, "333 1234567", salva_nel_cliente=True)
    assert esito == {"stato": "inviato", "numero": "393331234567"}
    assert c.execute("SELECT telefono FROM clienti WHERE id = ?", (cid,)).fetchone()[0] == "333 1234567"
    pv.cambia_stato(c, pid, "accettato")
    assert pv.segna_inviato_whatsapp(c, pid, "333 1234567")["stato"] == "accettato"     # non torna indietro
    with pytest.raises(ValueError, match="non valido"):
        pv.segna_inviato_whatsapp(c, pid, "abc")
