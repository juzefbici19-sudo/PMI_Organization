"""Vita di un catalogo: una riga per catalogo con i suoi fornitori, copie doppie da unire, disattiva ed elimina."""
import json
from pathlib import Path

import pytest

from gestionale import catalogo_pdf as cp
from gestionale import cataloghi as ct
from gestionale import configuratore as cf
from gestionale import materiali as m
from gestionale import preventivi as pv
from gestionale.db import connetti
from gestionale.web import crea_app

PE75 = Path(__file__).resolve().parent.parent / "gestionale" / "cataloghi_dati" / "pe75tt_hi_2025.json"


def _due_copie(c):
    """Come con la versione di prima: lo stesso catalogo caricato una volta per fornitore."""
    f1 = c.execute("INSERT INTO fornitori (nome) VALUES ('Cerbone S.p.A.')").lastrowid
    f2 = c.execute("INSERT INTO fornitori (nome) VALUES ('PRIMA FERRAMENTA S.R.L.')").lastrowid
    c.commit()
    dati = json.loads(PE75.read_text(encoding="utf-8"))
    a = ct.importa_dati(c, dati, fornitore_id=f1, file_nome=PE75.name)["catalogo_id"]
    c.execute("UPDATE cataloghi SET versione = 'x' WHERE id = ?", (a,))
    b = ct.importa_dati(c, dati, fornitore_id=f2, file_nome=PE75.name)["catalogo_id"]
    c.execute("UPDATE cataloghi SET versione = '2025' WHERE id = ?", (a,))
    c.execute("UPDATE cataloghi SET marca = 'Cerbone S.p.A.' WHERE id = ?", (a,))
    c.execute("UPDATE cataloghi SET marca = 'PRIMA FERRAMENTA S.R.L.' WHERE id = ?", (b,))
    c.commit()
    return a, b, f1, f2


def _schema(c, cid, nome="Finestra 1 anta"):
    return c.execute("SELECT sc.id FROM schemi sc JOIN serie s ON s.id = sc.serie_id "
                     "WHERE s.catalogo_id = ? AND sc.nome = ?", (cid, nome)).fetchone()[0]


def test_produttore_corretto_dai_dati_del_catalogo(tmp_path):
    c = connetti(tmp_path / "t.db")
    a, b, *_ = _due_copie(c)
    c.execute("DELETE FROM impostazioni WHERE chiave = 'cataloghi_produttore_corretto'")
    ct.correggi_produttore(c)
    assert {r[0] for r in c.execute("SELECT marca FROM cataloghi")} == {"PR Building System"}
    # una volta sola: dopo il produttore lo decide l'utente
    c.execute("UPDATE cataloghi SET marca = 'Cerbone S.p.A.' WHERE id = ?", (a,))
    ct.correggi_produttore(c)
    assert c.execute("SELECT marca FROM cataloghi WHERE id = ?", (a,)).fetchone()[0] == "Cerbone S.p.A."
    c.close()


def test_copie_doppie_si_uniscono(tmp_path):
    c = connetti(tmp_path / "t.db")
    a, b, f1, f2 = _due_copie(c)
    # la copia b e' usata in un preventivo, la copia a ha un colore in piu' e una distinta cambiata
    pid = pv.crea(c, cliente="Bianchi")
    pos = cf.salva(c, pid, {"schema_id": _schema(c, b), "larghezza_mm": 1000, "altezza_mm": 1400})
    col = ct.salva_colore(c, {"codice": "RAL9010", "nome": "Bianco"}, a)
    pos2 = cf.salva(c, pid, {"schema_id": _schema(c, a), "larghezza_mm": 800, "altezza_mm": 1200,
                             "colore_int_id": col})
    cf.salva_predefiniti(c, {"schema_id": str(_schema(c, a, "Finestra 2 ante"))})
    c.execute("UPDATE righe_schema SET misura = 'L-99' WHERE id = (SELECT MIN(r.id) FROM righe_schema r "
              "WHERE r.schema_id = ?)", (_schema(c, a),))
    c.commit()
    g = ct.doppioni(c)
    assert len(g) == 1 and g[0]["tieni"] in (a, b) and len(g[0]["copie"]) == 2
    assert any("Finestra 1 anta" in d for d in g[0]["diversi"])
    # tieni quella consigliata: a parita' di serramenti, la prima caricata
    tieni, togli = g[0]["tieni"], ({a, b} - {g[0]["tieni"]}).pop()
    ct.unisci_cataloghi(c, None, tieni, togli)
    assert c.execute("SELECT COUNT(*) FROM cataloghi").fetchone()[0] == 1
    assert ct.catalogo(c, tieni)["marca"] == "PR Building System"      # non il nome di un fornitore
    assert {f["nome"] for f in ct.fornitori_di(c, tieni)} == {"Cerbone S.p.A.", "PRIMA FERRAMENTA S.R.L."}
    n = c.execute("SELECT COUNT(*) FROM schemi sc JOIN serie s ON s.id = sc.serie_id WHERE s.catalogo_id = ?",
                  (tieni,)).fetchone()[0]
    assert n == 5
    # i serramenti, il colore e il valore predefinito puntano alla copia che resta
    for p in (pos, pos2):
        assert c.execute("SELECT schema_id FROM posizioni WHERE id = ?", (p,)).fetchone()[0] == _schema(c, tieni)
    assert c.execute("SELECT catalogo_id FROM colori WHERE id = ?", (col,)).fetchone()[0] == tieni
    assert cf.predefiniti(c)["schema_id"] == _schema(c, tieni, "Finestra 2 ante")
    assert not c.execute("PRAGMA foreign_key_check").fetchall()
    assert ct.doppioni(c) == []
    # nell'elenco: una riga con due fornitori
    el = ct.elenco(c)
    assert len(el) == 1 and len(el[0]["fornitori"]) == 2 and el[0]["n_articoli"] > 0
    c.close()


def test_elimina_solo_se_disattivato_e_non_usato(tmp_path):
    c = connetti(tmp_path / "t.db")
    f1 = c.execute("INSERT INTO fornitori (nome) VALUES ('Cerbone S.p.A.')").lastrowid
    c.commit()
    cid = ct.importa_dati(c, json.loads(PE75.read_text(encoding="utf-8")), fornitore_id=f1)["catalogo_id"]
    with pytest.raises(ValueError, match="Prima disattiva"):
        ct.elimina_catalogo(c, None, cid)
    ct.imposta_attivo(c, "cataloghi", cid, False)
    pid = pv.crea(c, cliente="Bianchi")
    pos = cf.salva(c, pid, {"schema_id": _schema(c, cid), "larghezza_mm": 1000, "altezza_mm": 1400})
    assert ct.dipendenze_catalogo(c, cid)[0]["cosa"] == "serramento in 1 preventivo"
    with pytest.raises(ValueError, match="resta disattivato"):
        ct.elimina_catalogo(c, None, cid)
    c.execute("DELETE FROM posizioni WHERE id = ?", (pos,))
    c.commit()
    assert ct.dipendenze_catalogo(c, cid) == []
    c.close()


def test_elimina_con_gli_articoli(tmp_path):
    c = connetti(tmp_path / "t.db")
    archivio = tmp_path / "archivio"
    f1 = c.execute("INSERT INTO fornitori (nome) VALUES ('Cerbone S.p.A.')").lastrowid
    c.commit()
    cid = ct.importa_dati(c, json.loads(PE75.read_text(encoding="utf-8")), fornitore_id=f1)["catalogo_id"]
    arts = sorted(ct.articoli_del_catalogo(c, cid))
    usato, condiviso = arts[0], arts[1]
    # uno e' in una voce di preventivo (si disattiva), uno e' anche in un altro catalogo (resta attivo)
    pid = pv.crea(c, cliente="Bianchi")
    c.execute("INSERT INTO righe_preventivo (preventivo_id, articolo_id, descrizione) VALUES (?, ?, 'x')", (pid, usato))
    altro = ct.salva_catalogo(c, {"nome": "Accessori Rossi", "tipo": "accessori", "fornitore_id": f1})
    k = c.execute("INSERT INTO kit (catalogo_id, nome, apertura) VALUES (?, 'Kit', 'anta')", (altro,)).lastrowid
    c.execute("INSERT INTO righe_kit (kit_id, articolo_id) VALUES (?, ?)", (k, condiviso))
    c.commit()
    # il PDF allegato va via con il catalogo
    from test_catalogo_pdf import ROTO
    did = cp.carica(c, cid, ROTO, "pe75.pdf", archivio)["documento_id"]
    pdf = archivio / cp.documento(c, did)["file"]
    assert pdf.exists()
    ct.imposta_attivo(c, "cataloghi", cid, False)
    an = ct.anteprima_elimina_catalogo(c, cid)
    assert [r["a"]["id"] for r in an["disattivati"]] == [usato]
    assert an["disattivati"][0]["dove"] == "1 voce di preventivo"
    assert [r["a"]["id"] for r in an["restano"]] == [condiviso] and an["restano"][0]["altri"] == ["Accessori Rossi"]
    eliminati = [r["a"]["id"] for r in an["eliminati"]]
    assert len(eliminati) == len(arts) - 2
    ct.elimina_catalogo(c, archivio, cid, anche_articoli=True)
    assert ct.catalogo(c, cid) is None
    assert c.execute("SELECT COUNT(*) FROM cataloghi_fornitori WHERE catalogo_id = ?", (cid,)).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM fornitori WHERE id = ?", (f1,)).fetchone()[0] == 1
    assert c.execute("SELECT attivo FROM articoli WHERE id = ?", (usato,)).fetchone()[0] == 0
    assert c.execute("SELECT attivo FROM articoli WHERE id = ?", (condiviso,)).fetchone()[0] == 1
    q = ",".join("?" * len(eliminati))
    assert c.execute(f"SELECT COUNT(*) FROM articoli WHERE id IN ({q})", eliminati).fetchone()[0] == 0
    assert c.execute(f"SELECT COUNT(*) FROM prezzi WHERE articolo_id IN ({q})", eliminati).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM serie").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM documenti_catalogo").fetchone()[0] == 0
    assert not pdf.exists() and not (archivio / cp.CARTELLA / str(cid)).exists()
    assert not c.execute("PRAGMA foreign_key_check").fetchall()
    c.close()


def test_elimina_senza_articoli_e_fornitore_eliminato(tmp_path):
    c = connetti(tmp_path / "t.db")
    f1 = c.execute("INSERT INTO fornitori (nome) VALUES ('Cerbone S.p.A.')").lastrowid
    c.commit()
    cid = ct.importa_dati(c, json.loads(PE75.read_text(encoding="utf-8")), fornitore_id=f1)["catalogo_id"]
    n_art = c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0]
    # eliminare il fornitore scollega i cataloghi (che restano)
    an = m.anteprima_elimina_fornitore(c, f1)
    assert an["cataloghi"] == ["PE75TT HI"]
    m.elimina_fornitore(c, f1)
    assert ct.catalogo(c, cid) is not None and ct.fornitori_di(c, cid) == []
    ct.imposta_attivo(c, "cataloghi", cid, False)
    ct.elimina_catalogo(c, None, cid)
    assert c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0] == n_art
    assert not c.execute("PRAGMA foreign_key_check").fetchall()
    c.close()


def test_pagine_web_elenco_unisci_elimina(tmp_path):
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    c = connetti(app.config["DB"])
    a, b, f1, f2 = _due_copie(c)
    c.close()
    cl = app.test_client()
    t = cl.get("/cataloghi").get_data(as_text=True)
    assert "Cataloghi caricati più volte" in t and t.count('href="/cataloghi/%d"' % a) == 1
    r = cl.post("/cataloghi", data={"azione": "unisci", "copia": [a, b], "tieni": a}, follow_redirects=True)
    t = r.get_data(as_text=True)
    assert "ora è un catalogo solo, con 2 fornitori" in t and "Cataloghi caricati più volte" not in t
    assert "Cerbone S.p.A." in t and "PRIMA FERRAMENTA S.R.L." in t
    # togli e rimetti un fornitore dall'elenco
    cl.post(f"/cataloghi/{a}", data={"azione": "fornitore_scollega", "fornitore_id": f2, "ritorno": "/cataloghi"})
    c = connetti(app.config["DB"])
    assert [f["nome"] for f in ct.fornitori_di(c, a)] == ["Cerbone S.p.A."]
    c.close()
    r = cl.post(f"/cataloghi/{a}", data={"azione": "fornitore_collega", "fornitore_nome": "PRIMA FERRAMENTA S.R.L.",
                                         "ritorno": "/cataloghi"})
    assert r.headers["Location"].endswith("/cataloghi")
    # elimina: prima disattiva
    t = cl.get(f"/cataloghi/{a}").get_data(as_text=True)
    assert "Prima disattiva il catalogo" in t and "dlg_elimina" not in t
    cl.post(f"/cataloghi/{a}", data={"azione": "disattiva"})
    t = cl.get(f"/cataloghi/{a}").get_data(as_text=True)
    assert "dlg_elimina" in t and "Elimina anche gli articoli del catalogo" in t
    r = cl.post(f"/cataloghi/{a}", data={"azione": "elimina"}, follow_redirects=True)
    t = r.get_data(as_text=True)
    assert "Catalogo PE75TT HI eliminato" in t and "gli articoli restano in Articoli" in t
