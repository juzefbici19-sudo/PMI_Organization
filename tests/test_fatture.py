import io
import re

import pytest

from gestionale import fatture as fa
from gestionale.db import connetti
from gestionale.web import crea_app

XML = """<?xml version="1.0" encoding="UTF-8"?>
<p:FatturaElettronica versione="FPR12" xmlns:p="http://ivaservizi.agenziaentrate.gov.it/docs/xsd/fatture/v1.2">
<FatturaElettronicaHeader>
 <CedentePrestatore><DatiAnagrafici><IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>01234567890</IdCodice></IdFiscaleIVA>
  <Anagrafica><Denominazione>Alluminio Test Srl</Denominazione></Anagrafica></DatiAnagrafici>
  <Sede><Indirizzo>Via Roma</Indirizzo><NumeroCivico>1</NumeroCivico><CAP>00100</CAP><Comune>Roma</Comune><Provincia>RM</Provincia></Sede></CedentePrestatore>
 <CessionarioCommittente><DatiAnagrafici><IdFiscaleIVA><IdPaese>IT</IdPaese><IdCodice>09876543210</IdCodice></IdFiscaleIVA>
  <Anagrafica><Denominazione>Ditta Prova</Denominazione></Anagrafica></DatiAnagrafici></CessionarioCommittente>
</FatturaElettronicaHeader>
<FatturaElettronicaBody>
 <DatiGenerali><DatiGeneraliDocumento><TipoDocumento>TD01</TipoDocumento><Data>2026-11-30</Data><Numero>A/15</Numero>
  <ImportoTotaleDocumento>134.20</ImportoTotaleDocumento></DatiGeneraliDocumento></DatiGenerali>
 <DatiBeniServizi>
  <DettaglioLinee><NumeroLinea>1</NumeroLinea><CodiceArticolo><CodiceTipo>Art</CodiceTipo><CodiceValore>PRF-1</CodiceValore></CodiceArticolo>
   <Descrizione>Profilo telaio</Descrizione><Quantita>10.00</Quantita><UnitaMisura>Kilogrammi</UnitaMisura>
   <PrezzoUnitario>10.00</PrezzoUnitario><PrezzoTotale>100.00</PrezzoTotale><AliquotaIVA>22.00</AliquotaIVA></DettaglioLinee>
  <DettaglioLinee><NumeroLinea>1</NumeroLinea><TipoCessionePrestazione>SC</TipoCessionePrestazione><Descrizione>Profilo telaio - sconto</Descrizione>
   <PrezzoUnitario>-10.00</PrezzoUnitario><PrezzoTotale>-10.00</PrezzoTotale><AliquotaIVA>22.00</AliquotaIVA></DettaglioLinee>
  <DettaglioLinee><NumeroLinea>2</NumeroLinea><CodiceArticolo><CodiceTipo>Art</CodiceTipo><CodiceValore>ACC-9</CodiceValore></CodiceArticolo>
   <Descrizione>Maniglia</Descrizione><Quantita>4.00</Quantita><UnitaMisura>Pezzi</UnitaMisura>
   <PrezzoUnitario>5.00</PrezzoUnitario><PrezzoTotale>20.00</PrezzoTotale><AliquotaIVA>22.00</AliquotaIVA></DettaglioLinee>
  <DatiRiepilogo><AliquotaIVA>22.00</AliquotaIVA><ImponibileImporto>110.00</ImponibileImporto><Imposta>24.20</Imposta></DatiRiepilogo>
 </DatiBeniServizi>
 <DatiPagamento><CondizioniPagamento>TP01</CondizioniPagamento>
  <DettaglioPagamento><ModalitaPagamento>MP05</ModalitaPagamento><DataScadenzaPagamento>2026-12-31</DataScadenzaPagamento><ImportoPagamento>67.10</ImportoPagamento></DettaglioPagamento>
  <DettaglioPagamento><ModalitaPagamento>MP05</ModalitaPagamento><DataScadenzaPagamento>2027-01-31</DataScadenzaPagamento><ImportoPagamento>67.10</ImportoPagamento></DettaglioPagamento>
 </DatiPagamento>
</FatturaElettronicaBody>
</p:FatturaElettronica>""".encode()


def _der(tag, contenuto):
    n = len(contenuto)
    lun = bytes([n]) if n < 128 else bytes([0x80 | ((n.bit_length() + 7) // 8)]) + n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + lun + contenuto


def p7m(xml):
    oid_data = bytes.fromhex("06092a864886f70d010701")
    oid_signed = bytes.fromhex("06092a864886f70d010702")
    encap = _der(0x30, oid_data + _der(0xA0, _der(0x04, xml)))
    signed = _der(0x30, _der(0x02, b"\x01") + _der(0x31, b"") + encap + _der(0x31, b""))
    return _der(0x30, oid_signed + _der(0xA0, signed))


def test_xml_righe_sconti_scadenze():
    f = fa.leggi_file("fattura.xml", XML)[0]
    assert (f["numero"], f["data"], f["totale"]) == ("A/15", "2026-11-30", 134.2)
    assert f["cedente"]["nome"] == "Alluminio Test Srl" and f["cedente"]["piva"] == "IT01234567890"
    assert len(f["righe"]) == 2
    prf = f["righe"][0]
    assert prf["codice"] == "PRF-1" and prf["importo"] == 90 and prf["prezzo"] == 9 and prf["sconto"] == 10
    assert [s["data"] for s in f["scadenze"]] == ["2026-12-31", "2027-01-31"]
    assert f["scadenze"][0]["modalita"] == "Bonifico" and not f["avvisi"]


def test_p7m_e_base64_e_zip():
    import base64, zipfile
    assert fa.leggi_file("f.xml.p7m", p7m(XML))[0]["numero"] == "A/15"
    assert fa.leggi_file("f.xml.p7m", base64.b64encode(p7m(XML)))[0]["formato"] == "XML firmato (p7m)"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.xml", XML)
        z.writestr("b.xml.p7m", p7m(XML.replace(b"A/15", b"A/16")))
    assert sorted(f["numero"] for f in fa.leggi_file("x.zip", buf.getvalue())) == ["A/15", "A/16"]


PDF_TESTO = ["""FATTURA
nr. 26-V2/00001 del 11/12/2026
PRODOTTI E SERVIZI
NR DESCRIZIONE QUANTITA' PREZZO IMPORTO IVA NATURA IVA
1 Nr. spedizione DDT1: del 02/12/26 0,00 € 0,00 € 22 % -
2 CERNIERA R40 12,00000000 Coppi 2,86 € 34,32 € 22 % -
e
Cod.tipo: Articolo, Cod.valore: LA9616E
2 CERNIERA R40 - sconto -17,16 € -17,16 € 22 % -
Tipo cess. prestazione: sconto
3 R40 ASTINE 2,00000000 Kilogr 19,80 € 39,60 € 22 % -
ammi
Fattura Nr. 26-V2/00001 del 11/12/2026 Pag.1/2""", """PRODOTTI E SERVIZI
NR DESCRIZIONE QUANTITA' PREZZO IMPORTO IVA NATURA IVA
Cod.tipo: Articolo, Cod.valore: 900221
METODO DI PAGAMENTO
1 Bonifico Pagamento in IT84X0538739800000042974497 31/12/2026 69,32 €
unica soluzione
RIEPILOGO IVA CALCOLO FATTURA
Totale imponibile 56,76 €
22% Iva 22% Immediata 56,76 € 12,49 € Totale IVA 12,49 €
Totale documento 69,25 €"""]


def test_pdf_copia_analogica():
    f = fa.leggi_testo_pdf(PDF_TESTO, (["Forn Srl", "P.IVA: IT01234567890", "Via A 1"],
                                       ["Ditta Prova", "P.IVA: IT09876543210"]))
    assert f["numero"] == "26-V2/00001" and f["data"] == "2026-12-11"
    assert f["cedente"]["nome"] == "Forn Srl" and f["cessionario"]["piva"] == "IT09876543210"
    cern, ast = f["righe"][1], f["righe"][2]
    assert cern["codice"] == "LA9616E" and cern["um"] == "Coppie" and cern["prezzo"] == 1.43
    assert ast["codice"] == "900221" and ast["um"] == "Kilogrammi" and ast["prezzo"] == 19.8
    assert f["scadenze"][0]["data"] == "2026-12-31" and f["scadenze"][0]["iban"].startswith("IT84")
    assert f["totale"] == 69.25


def test_salva_collega_tutto():
    c = connetti(":memory:")
    c.execute("INSERT INTO articoli (codice, descrizione, famiglia, um, lunghezza_barra_m, peso_kg_m) "
              "VALUES ('PRF-1', 'Profilo', 'profilo', 'barre', 6, 1.0)")
    f = fa.leggi_file("f.xml", XML)[0]
    an = fa.analizza(c, f)
    assert an["tipo"] == "acquisto" and an["anagrafica"]["nuovo"]
    assert {p["codice"] for p in an["prezzi"]} == {"PRF-1", "ACC-9"}
    f["righe"][1]["prezzo_db"] = 4.5           # a mano
    esito = fa.salva(c, f, tipo="acquisto", categoria_id=an["categoria_id"], commessa="C-1",
                     carico_magazzino="SEDE")
    assert esito["prezzi"] == 2 and esito["articoli_creati"] == 1 and esito["carichi"] == 2
    assert c.execute("SELECT prezzo FROM prezzi p JOIN articoli a ON a.id = p.articolo_id "
                     "WHERE codice = 'ACC-9'").fetchone()[0] == 4.5
    q = c.execute("SELECT quantita FROM movimenti m JOIN articoli a ON a.id = m.articolo_id "
                  "WHERE codice = 'PRF-1'").fetchone()[0]
    assert round(q, 4) == round(10 / 6, 4)        # 10 kg -> barre
    mov = c.execute("SELECT data, tipo, importo, pagato FROM movimenti_bilancio ORDER BY data").fetchall()
    assert [tuple(m) for m in mov] == [("2026-12-31", "uscita", 67.1, 0), ("2027-01-31", "uscita", 67.1, 0)]
    assert fa.impostazione(c, "ditta_piva") == "IT09876543210"
    with pytest.raises(fa.FatturaDuplicata):
        fa.salva(c, fa.leggi_file("f.xml", XML)[0], tipo="acquisto", categoria_id=an["categoria_id"])
    # stesso fornitore, dati cambiati -> differenze nel popup
    f2 = fa.leggi_file("f.xml", XML.replace(b"Via Roma", b"Via Milano").replace(b"A/15", b"A/17"))[0]
    an2 = fa.analizza(c, f2)
    assert not an2["anagrafica"]["nuovo"] and [x["campo"] for x in an2["anagrafica"]["campi"]] == ["indirizzo"]
    assert an2["prezzi"] and all(p["attuale"] is not None for p in an2["prezzi"])
    fa.elimina(c, esito["id"])
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM prezzi").fetchone()[0] == 0


def _campi(html):
    d = {}
    for m in re.finditer(r'<input([^>]*)>', html):
        a = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1)))
        if "name" in a and (a.get("type") not in ("checkbox", "radio") or "checked" in m.group(1)):
            d[a["name"]] = a.get("value", "")
    for m in re.finditer(r'<select name="(\w+)"[^>]*>(.*?)</select>', html, re.S):
        opts = re.findall(r'<option([^>]*)>', m.group(2))
        sel = next((o for o in opts if "selected" in o), opts[0] if opts else "")
        v = re.search(r'value="([^"]*)"', sel)
        d[m.group(1)] = v.group(1) if v else ""
    return d


def test_web_flusso_con_popup_e_annulla(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    r = cl.post("/fatture/importa", data={"file": (io.BytesIO(XML), "f.xml")}, content_type="multipart/form-data")
    url = r.location
    h = cl.get(url).get_data(as_text=True)
    assert "Passo 1" in h and "ancora</b> in anagrafica" in h
    d = _campi(h)
    d["azione"] = "verifica"
    h2 = cl.post(url, data=d).get_data(as_text=True)
    assert "Passo 2" in h2 and "nuovo fornitore" in h2 and "pz0_scelta" in h2
    d = _campi(h2)
    d.update(azione="salva", pz0_scelta="no", pz1_scelta="mano", pz1_valore="4,75")
    h3 = cl.post(url, data=d, follow_redirects=True).get_data(as_text=True)
    assert "salvata" in h3 and "1 prezzi fornitore aggiornati" in h3
    assert "A/15" in cl.get("/fatture").get_data(as_text=True)
    # Annulla: nulla viene salvato
    r = cl.post("/fatture/importa", data={"file": (io.BytesIO(XML.replace(b"A/15", b"A/99")), "g.xml")},
                content_type="multipart/form-data")
    token = r.location.split("/")[-2]
    cl.post(f"/fatture/anteprima/{token}/annulla")
    assert "A/99" not in cl.get("/fatture").get_data(as_text=True)
    for u in ("/fatture/1", "/clienti", "/fatture/excel", "/fatture/nuova?tipo=vendita"):
        assert cl.get(u).status_code in (200, 302), u


def test_aggiorna_fattura_esistente(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()

    def importa(xml):
        r = cl.post("/fatture/importa", data={"file": (io.BytesIO(xml), "f.xml")}, content_type="multipart/form-data")
        return r.location

    url = importa(XML)
    d = _campi(cl.get(url).get_data(as_text=True)); d["azione"] = "salva"
    cl.post(url, data=d)
    c = connetti(tmp_path / "t.db")
    primo = c.execute("SELECT movimento_id FROM scadenze_fattura ORDER BY data").fetchone()[0]
    c.execute("UPDATE movimenti_bilancio SET pagato = 1, data_pagamento = '2026-12-30' WHERE id = ?", (primo,))
    c.commit()
    url = importa(XML.replace(b"<Quantita>4.00</Quantita>", b"<Quantita>5.00</Quantita>"))
    h = cl.get(url).get_data(as_text=True)
    assert 'name="aggiorna_esistente"' in h and 'id="avanti" disabled' in h
    d = _campi(h); d.update(azione="verifica", aggiorna_esistente="1")
    h2 = cl.post(url, data=d).get_data(as_text=True)
    assert "Verrà <b>aggiornata</b>" in h2 and "OK, aggiorna" in h2
    d = _campi(h2); d.update(azione="salva", aggiorna_esistente="1")
    r = cl.post(url, data=d, follow_redirects=True)
    assert "aggiornata" in r.get_data(as_text=True)
    assert c.execute("SELECT COUNT(*) FROM fatture").fetchone()[0] == 1
    assert c.execute("SELECT quantita FROM righe_fattura WHERE codice = 'ACC-9'").fetchone()[0] == 5
    assert [tuple(x) for x in c.execute("SELECT data, pagato FROM movimenti_bilancio ORDER BY data")] == \
        [("2026-12-31", 1), ("2027-01-31", 0)]


def test_precompila_ditta(tmp_path):
    import json
    c = connetti(":memory:")
    f = tmp_path / "ditta.json"
    f.write_text(json.dumps({"ditta_nome": "Ditta Srl", "ditta_telefono": "123"}), encoding="utf-8")
    fa.imposta(c, "ditta_nome", "Gia' scritta")
    fa.precompila_ditta(c, f)
    assert fa.impostazione(c, "ditta_nome") == "Gia' scritta" and fa.impostazione(c, "ditta_telefono") == "123"


def test_articolo_elimina_disattiva_e_riattiva_da_fattura(tmp_path):
    from gestionale import materiali as m
    from gestionale import preventivi as pv
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    # articolo mai usato: si elimina
    m.nuovo_articolo(c, codice="LIBERO", descrizione="Mai usato")
    libero = c.execute("SELECT id FROM articoli WHERE codice = 'LIBERO'").fetchone()[0]
    assert m.dipendenze_articolo(c, libero) == []
    cl.post(f"/articoli/{libero}", data={"azione": "elimina"})
    assert c.execute("SELECT COUNT(*) FROM articoli WHERE codice = 'LIBERO'").fetchone()[0] == 0
    # articolo arrivato con una fattura: si puo' solo disattivare
    url = cl.post("/fatture/importa", data={"file": (io.BytesIO(XML), "f.xml")},
                  content_type="multipart/form-data").location
    d = _campi(cl.get(url).get_data(as_text=True)); d["azione"] = "salva"
    cl.post(url, data=d)
    acc = c.execute("SELECT id FROM articoli WHERE codice = 'ACC-9'").fetchone()[0]
    assert "riga di fattura" in [x["cosa"] for x in m.dipendenze_articolo(c, acc)]
    assert "Disattiva…" in cl.get(f"/articoli/{acc}").get_data(as_text=True)
    cl.post(f"/articoli/{acc}", data={"azione": "elimina"})
    assert c.execute("SELECT COUNT(*) FROM articoli WHERE id = ?", (acc,)).fetchone()[0] == 1   # non eliminato
    cl.post(f"/articoli/{acc}", data={"azione": "disattiva"})
    assert c.execute("SELECT attivo FROM articoli WHERE id = ?", (acc,)).fetchone()[0] == 0
    assert "ACC-9" not in cl.get("/articoli").get_data(as_text=True).split("<tbody>")[1]
    assert "ACC-9" in cl.get("/articoli?disattivati=1").get_data(as_text=True)
    # non si usa nei nuovi preventivi
    pid = pv.crea(c, cliente="Rossi")
    h = cl.post(f"/preventivi/{pid}", data={"azione": "aggiungi", "n_codice": "ACC-9"}, follow_redirects=True)
    assert "disattivato" in h.get_data(as_text=True) and not pv.righe(c, pid)
    # torna in una nuova fattura: avviso sulla riga e Riattiva (spenta finche' non la spunti)
    url = cl.post("/fatture/importa", data={"file": (io.BytesIO(XML.replace(b"A/15", b"A/30")), "g.xml")},
                  content_type="multipart/form-data").location
    h = cl.get(url).get_data(as_text=True)
    assert "articolo disattivato" in h and 'name="riattiva" value="ACC-9"' in h
    d = _campi(h); assert "riattiva" not in d
    d.update(azione="salva", riattiva="ACC-9")
    r = cl.post(url, data=d, follow_redirects=True).get_data(as_text=True)
    assert "riattivato ACC-9" in r
    assert c.execute("SELECT attivo FROM articoli WHERE id = ?", (acc,)).fetchone()[0] == 1


def test_fatture_collegate_catena_e_commessa(tmp_path):
    conn = connetti(":memory:")
    cid = conn.execute("INSERT INTO commesse (numero, cliente) VALUES ('C1', 'Rossi')").lastrowid
    def nuova(num, data, tot, td="TD01", comm=None):
        return conn.execute("INSERT INTO fatture (tipo, tipo_documento, numero, data, controparte, imponibile, totale, commessa_id) "
                            "VALUES ('vendita', ?, ?, ?, 'Rossi', ?, ?, ?)", (td, num, data, tot, tot, comm)).lastrowid
    a = nuova("1", "2026-01-10", 1000, comm=cid)
    b = nuova("2", "2026-03-10", 400)
    n = nuova("3", "2026-04-10", 100, td="TD04")
    fa.collega_fattura(conn, b, a, "integrazione")
    fa.collega_fattura(conn, n, b, "nota_credito")
    assert conn.execute("SELECT commessa_id FROM fatture WHERE id = ?", (b,)).fetchone()[0] == cid
    assert conn.execute("SELECT commessa_id FROM fatture WHERE id = ?", (n,)).fetchone()[0] == cid
    cat = fa.catena(conn, a)
    assert [x["id"] for x in cat] == [a, b, n]
    assert sum(fa.segno(x) * x["imponibile"] for x in cat) == 1300
    assert len(fa.collegamenti(conn, b)["precedenti"]) == 1 and len(fa.collegamenti(conn, b)["successive"]) == 1
    import pytest
    with pytest.raises(ValueError):
        fa.collega_fattura(conn, a, b)          # verso opposto
    with pytest.raises(ValueError):
        fa.collega_fattura(conn, a, a)
    fa.scollega_fattura(conn, fa.collegamenti(conn, n)["precedenti"][0]["link_id"])
    assert fa.catena(conn, n) == []
    fa.elimina(conn, b)
    assert conn.execute("SELECT COUNT(*) FROM fatture_collegate").fetchone()[0] == 0


def test_xml_cita_fattura_e_propone_collegamento():
    c = connetti(":memory:")
    f = fa.leggi_file("f.xml", XML)[0]
    an = fa.analizza(c, f)
    madre = fa.salva(c, f, tipo="acquisto", categoria_id=an["categoria_id"], commessa="C-9")
    madre = c.execute("SELECT id FROM fatture WHERE numero = 'A/15'").fetchone()[0]
    nc = XML.decode().replace("<TipoDocumento>TD01</TipoDocumento>", "<TipoDocumento>TD04</TipoDocumento>") \
            .replace("<Numero>A/15</Numero>", "<Numero>NC/2</Numero>") \
            .replace("</DatiGeneraliDocumento>", "</DatiGeneraliDocumento><DatiFattureCollegate><IdDocumento>A/15</IdDocumento>"
                     "<Data>2026-11-30</Data></DatiFattureCollegate>")
    f2 = fa.leggi_file("nc.xml", nc.encode())[0]
    assert f2["cita"] == [{"numero": "A/15", "data": "2026-11-30"}]
    an2 = fa.analizza(c, f2)
    assert an2["citata"]["id"] == madre
    esito = fa.salva(c, f2, tipo="acquisto", categoria_id=an2["categoria_id"],
                     collega={"collegata_id": madre, "tipo": "nota_credito"})
    assert esito["collegata"]
    figlia = c.execute("SELECT id FROM fatture WHERE numero = 'NC/2'").fetchone()[0]
    assert [x["id"] for x in fa.catena(c, madre)] == [madre, figlia]
    assert c.execute("SELECT commessa_id FROM fatture WHERE id = ?", (figlia,)).fetchone()[0] == \
        c.execute("SELECT commessa_id FROM fatture WHERE id = ?", (madre,)).fetchone()[0]


def test_pdf_con_colonna_sconto_percentuale():
    testo = """FATTURA
nr. 1658 del 31/08/2026
PRODOTTI E SERVIZI
NR DESCRIZIONE QUANTITA' PREZZO SC/MG IMPORTO IVA NATURA IVA
1 BRACCIO EASY BLOCK LIMITAORE 2,0 paia 13,21320 € - 26,43 € 22 % -
R40
Cod.tipo: AswArtFor, Cod.valore: MSA1212, Tipo dato: AswTRiga, Riferimento testo: Normale #NO#, Tipo dato:
AswConCont, Riferimento testo: 06010101001
4 TAPPARELLA ALLUMINIO TERM. IN 19,6 m2 36,60000 € - 5,00 % 681,49 € 22 % -
ALLUMINIO
Cod.tipo: AswArtFor, Cod.valore: AS-55 ALL G2, Tipo dato: AswTRiga, Riferimento testo: Normale #NO#, Tipo dato:
13 Riga ausiliaria contenente 0,00000 € - 0,00 € 22 % -
RIEPILOGO IVA CALCOLO FATTURA
Totale imponibile 707,92 €
Totale documento 863,66 €"""
    f = fa.leggi_testo_pdf([testo])
    r1, r4 = f["righe"][0], f["righe"][1]
    assert r1["codice"] == "MSA1212" and r1["um"] == "paia" and r1["descrizione"] == "BRACCIO EASY BLOCK LIMITAORE R40"
    assert r4["codice"] == "AS-55 ALL G2" and r4["um"] == "m2" and r4["importo"] == 681.49
    assert r4["prezzo_listino"] == 36.6 and abs(r4["prezzo"] - 34.7699) < 0.001 and r4["sconto"] == 35.87
    assert round(sum(r["importo"] for r in f["righe"]), 2) == 707.92


BOLLETTA = (XML.replace(b"Alluminio Test Srl", b"Luce Facile S.p.A.").replace(b"01234567890", b"05555555555")
            .replace(b"<CodiceArticolo><CodiceTipo>Art</CodiceTipo><CodiceValore>PRF-1</CodiceValore></CodiceArticolo>", b"")
            .replace(b"<CodiceArticolo><CodiceTipo>Art</CodiceTipo><CodiceValore>ACC-9</CodiceValore></CodiceArticolo>", b"")
            .replace(b"<Descrizione>Profilo telaio</Descrizione><Quantita>10.00</Quantita><UnitaMisura>Kilogrammi</UnitaMisura>",
                     b"<Descrizione>Spesa per la vendita di energia elettrica Data inizio: 01/09/2026, Data fine: 31/10/2026</Descrizione>")
            .replace(b"<Descrizione>Maniglia</Descrizione><Quantita>4.00</Quantita><UnitaMisura>Pezzi</UnitaMisura>",
                     b"<Descrizione>Oneri di sistema energia - quota potenza</Descrizione>")
            .replace(b"<ImportoPagamento>67.10</ImportoPagamento></DettaglioPagamento>\n  <DettaglioPagamento><ModalitaPagamento>MP05</ModalitaPagamento><DataScadenzaPagamento>2027-01-31</DataScadenzaPagamento><ImportoPagamento>67.10</ImportoPagamento>",
                     b"<ImportoPagamento>134.20</ImportoPagamento>"))


def test_bolletta_spesa_generale_crea_e_conferma_ricorrente():
    from gestionale import bilancio as b
    c = connetti(":memory:")
    f = fa.leggi_file("b.xml", BOLLETTA)[0]
    an = fa.analizza(c, f)
    assert an["spesa"]["tipo"] == "generale" and an["spesa"]["categoria"] == "Energia elettrica"
    assert an["spesa"]["frequenza"] == 2 and not an["spesa"]["ricordato"] and an["ricorrente"] is None
    cat = c.execute("SELECT nome FROM categorie_bilancio WHERE id = ?", (an["categoria_id"],)).fetchone()[0]
    assert cat == "Energia elettrica"
    e = fa.salva(c, f, tipo="acquisto", categoria_id=an["categoria_id"], carico_magazzino="SEDE",
                 tipo_spesa="generale", ricorrente={"nuova": True, "frequenza": 2})
    assert e["prezzi"] == 0 and e["carichi"] == 0 and e["ricorrente"]
    assert c.execute("SELECT COUNT(*) FROM articoli").fetchone()[0] == 0
    v = c.execute("SELECT * FROM voci_ricorrenti").fetchone()
    assert v["frequenza"] == 2 and v["variabile"] == 1 and v["controparte"] == "Luce Facile S.p.A."
    # il mese della bolletta vera non riceve una stima doppia
    assert b.genera_ricorrenti(c, 2026, 12) == 0
    # la prossima stima arriva fra due mesi: poi la bolletta vera la sostituisce
    assert b.genera_ricorrenti(c, 2027, 2) == 1
    f2 = fa.leggi_file("b2.xml", BOLLETTA.replace(b"A/15", b"A/16").replace(b"2026-11-30", b"2027-01-30")
                       .replace(b"2026-12-31", b"2027-02-26"))[0]
    an2 = fa.analizza(c, f2)
    assert an2["spesa"]["ricordato"] and an2["ricorrente"]["id"] == v["id"] and len(an2["stime"]) == 1
    fa.salva(c, f2, tipo="acquisto", categoria_id=an2["categoria_id"], tipo_spesa="generale",
             ricorrente={"id": v["id"]}, sostituisci_movimenti=[s["id"] for s in an2["stime"]])
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE da_confermare = 1").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM voci_ricorrenti").fetchone()[0] == 1


def test_materiale_non_scambiato_per_bolletta():
    c = connetti(":memory:")
    f = fa.leggi_file("f.xml", XML.replace(b"Maniglia", b"Vetro con gas argon"))[0]
    assert fa.analizza(c, f)["spesa"]["tipo"] == "materiale"


def test_riclassifica_fattura_gia_caricata(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    f = fa.leggi_file("f.xml", XML)[0]
    fid = fa.salva(c, f, tipo="acquisto", categoria_id=fa.analizza(c, f)["categoria_id"], carico_magazzino="SEDE")["id"]
    assert c.execute("SELECT COUNT(*) FROM movimenti").fetchone()[0] == 2
    h = cl.get(f"/fatture/{fid}").get_data(as_text=True)
    assert "Tipo di spesa" in h and "2 carichi di magazzino" in h
    r = cl.post(f"/fatture/{fid}/tipo-spesa", data={"tipo_spesa": "generale", "ricorrente": "nuova", "ric_frequenza": "1"},
                follow_redirects=True).get_data(as_text=True)
    assert "spesa generale" in r and "spesa ricorrente creata" in r
    assert c.execute("SELECT COUNT(*) FROM movimenti").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM prezzi").fetchone()[0] == 0
    assert c.execute("SELECT tipo_spesa FROM fornitori").fetchone()[0] == "generale"
    assert "Profili" in cl.get("/fatture?categoria=g:Materiali").get_data(as_text=True)
    assert "A/15" not in cl.get("/fatture?categoria=g:Servizi").get_data(as_text=True)


def test_web_import_bolletta(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    url = cl.post("/fatture/importa", data={"file": (io.BytesIO(BOLLETTA), "b.xml")},
                  content_type="multipart/form-data").location
    h = cl.get(url).get_data(as_text=True)
    assert "Riconosciuta: energia elettrica, bimestrale" in h
    d = _campi(h)
    assert d["tipo_spesa"] == "generale" and d["ricorrente"] == "nuova"
    d["azione"] = "verifica"
    h2 = cl.post(url, data=d).get_data(as_text=True)
    assert "Non tocca magazzino" in h2 and "Prezzi d&#39;acquisto" not in h2
    d = _campi(h2)
    d["azione"] = "salva"
    h3 = cl.post(url, data=d, follow_redirects=True).get_data(as_text=True)
    assert "spesa ricorrente creata" in h3


def test_categoria_nuova_per_il_fornitore_chiede_conferma(tmp_path):
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    f = fa.leggi_file("f.xml", XML)[0]
    fa.salva(c, f, tipo="acquisto", categoria_id=fa.analizza(c, f)["categoria_id"])
    url = cl.post("/fatture/importa", data={"file": (io.BytesIO(XML.replace(b"A/15", b"A/20")), "g.xml")},
                  content_type="multipart/form-data").location
    h = cl.get(url).get_data(as_text=True)
    assert "Già usate con Alluminio Test Srl" in h
    d = _campi(h)
    d.update(azione="verifica", categoria_id="nuova", nuova_cat_nome="Noleggio gru", nuova_cat_gruppo="Godimento beni di terzi")
    h2 = cl.post(url, data=d).get_data(as_text=True)
    assert "Verrà creata la categoria <b>Noleggio gru</b>" in h2 and "anche la categoria <b>Noleggio gru</b>" in h2
    d = _campi(h2)
    d.update(azione="salva", categoria_id="nuova", nuova_cat_nome="Noleggio gru", nuova_cat_gruppo="Godimento beni di terzi")
    d.pop("conferma_categoria", None)
    cl.post(url, data=d)
    assert c.execute("SELECT COUNT(*) FROM fatture").fetchone()[0] == 1       # senza conferma non salva
    d["conferma_categoria"] = "1"
    assert "salvata" in cl.post(url, data=d, follow_redirects=True).get_data(as_text=True)
    ab = fa.categorie_abituali(c, "acquisto", {"nome": "Alluminio Test Srl", "piva": "01234567890"})
    assert {r["nome"] for r in ab} >= {"Noleggio gru"} and len(ab) == 2


def test_ditte_riconosciute_dalla_partita_iva(tmp_path):
    from gestionale import materiali as m
    app = crea_app(tmp_path / "t.db")
    cl = app.test_client()
    c = connetti(tmp_path / "t.db")
    a = fa.salva(c, fa.leggi_file("f.xml", XML)[0], tipo="acquisto", categoria_id=None)
    # stesso nome, partita IVA diversa: e' un'altra ditta
    f2 = fa.leggi_file("g.xml", XML.replace(b"01234567890", b"05555555555").replace(b"A/15", b"A/15"))[0]
    an = fa.analizza(c, f2)
    assert an["anagrafica"]["nuovo"] and an["duplicata"] is None
    b2 = fa.salva(c, f2, tipo="acquisto", categoria_id=None)
    assert c.execute("SELECT COUNT(*) FROM fornitori WHERE nome = 'Alluminio Test Srl'").fetchone()[0] == 2
    assert a["id"] != b2["id"]
    # fornitore a mano con lo stesso nome: avviso; con una P.IVA gia' presente: porta alla scheda esistente
    r = cl.post("/fornitori", data={"nome": "Alluminio Test Srl", "piva": "IT 01234567890"}, follow_redirects=True)
    assert "già Alluminio Test Srl" in r.get_data(as_text=True)
    assert c.execute("SELECT COUNT(*) FROM fornitori").fetchone()[0] == 2
    with pytest.raises(ValueError):
        m.salva_fornitore(c, {"nome": "Altro nome", "piva": "05555555555"})
    # fornitore inserito col solo nome: la prima fattura gli da' la partita IVA (niente doppione)
    c.execute("INSERT INTO fornitori (nome) VALUES ('Vetri Nuovi Srl')")
    f3 = fa.leggi_file("h.xml", XML.replace(b"Alluminio Test Srl", b"Vetri Nuovi Srl").replace(b"01234567890", b"07777777777"))[0]
    assert not fa.analizza(c, f3)["anagrafica"]["nuovo"]


def test_elimina_fattura_toglie_anche_i_pagamenti_salvo_scelta():
    c = connetti(":memory:")
    for num, tieni in (("A/15", False), ("A/16", True)):
        f = fa.leggi_file("f.xml", XML.replace(b"A/15", num.encode()))[0]
        fid = fa.salva(c, f, tipo="acquisto", categoria_id=fa.analizza(c, f)["categoria_id"])["id"]
        c.execute("UPDATE movimenti_bilancio SET pagato = 1 WHERE fattura_id = ? AND data = '2026-12-31'", (fid,))
        fa.elimina(c, fid, tieni_pagati=tieni)
        assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE fattura_id = ?", (fid,)).fetchone()[0] == 0
    # solo il pagamento tenuto apposta resta, come voce a mano
    assert c.execute("SELECT COUNT(*), MAX(fattura_id) FROM movimenti_bilancio").fetchone()[:] == (1, None)
    # resti di versioni vecchie (voce con una fattura che non c'e' piu') vengono puliti
    c.execute("INSERT INTO movimenti_bilancio (data, tipo, categoria_id, importo, fattura_id) VALUES ('2026-11-30','uscita',1,10,999)")
    c.commit()
    fa.migra(c)
    assert c.execute("SELECT COUNT(*) FROM movimenti_bilancio WHERE fattura_id = 999").fetchone()[0] == 0


def test_controllo_dati_della_ditta_in_fattura(tmp_path):
    c = connetti(":memory:")
    fa.imposta(c, "ditta_piva", "IT09876543210")
    fa.imposta(c, "ditta_nome", "Prova Ditta Srl")
    x = XML.replace(b"<FatturaElettronicaHeader>", b"<FatturaElettronicaHeader><DatiTrasmissione><CodiceDestinatario>ABC1234</CodiceDestinatario></DatiTrasmissione>")
    f = fa.leggi_file("f.xml", x)[0]
    an = fa.analizza(c, f)
    stati = {d["campo"]: d["stato"] for d in an["ditta"]}
    assert stati == {"sdi": "vuoto"}            # P.IVA e nome coincidono (forma societaria a parte)
    f2 = fa.leggi_file("f.xml", x.replace(b"Ditta Prova", b"Mario Verdi"))[0]
    d = {d["campo"]: d for d in fa.analizza(c, f2)["ditta"]}
    assert d["nome"]["stato"] == "diverso" and d["nome"]["salvato"] == "Prova Ditta Srl"
    # salvataggio: solo i campi vuoti spuntati, mai sovrascritti quelli salvati
    fa.salva(c, f2, tipo="acquisto", categoria_id=None,
             dati_ditta={"ditta_sdi": "ABC1234", "ditta_nome": "Mario Verdi"})
    assert fa.impostazione(c, "ditta_sdi") == "ABC1234" and fa.impostazione(c, "ditta_nome") == "Prova Ditta Srl"
    # nella pagina dell'anteprima: avviso col valore salvato e link a Impostazioni
    app = crea_app(tmp_path / "t.db")
    cc = connetti(tmp_path / "t.db")
    fa.imposta(cc, "ditta_piva", "IT11111111111")
    cl = app.test_client()
    url = cl.post("/fatture/importa", data={"file": (io.BytesIO(x), "f.xml")}, content_type="multipart/form-data").location
    h = cl.get(url).get_data(as_text=True)
    assert "non coincidono" in h and "IT11111111111" in h and 'name="salva_ditta_ditta_sdi"' in h
