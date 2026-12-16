"""Cataloghi in PDF: riconoscimento, anteprima senza salvare, allegato, codici, immagini; fornitori molti a molti."""
import sqlite3

import pytest

from gestionale import catalogo_pdf as cp
from gestionale import cataloghi as ct
from gestionale import lettori_cataloghi as lc
from gestionale.db import connetti
from gestionale.web import crea_app


def _pdf(pagine: list[str]) -> bytes:
    """Un PDF minimo con una pagina di testo per ogni stringa (righe separate da a capo)."""
    oggetti = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    figli = []
    for testo in pagine:
        righe = []
        for i, r in enumerate(testo.split("\n")):
            r = r.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            righe.append(f"BT /F1 11 Tf 50 {780 - 16 * i} Td ({r}) Tj ET")
        flusso = "\n".join(righe).encode("cp1252")
        oggetti.append(b"<< /Length %d >>\nstream\n" % len(flusso) + flusso + b"\nendstream")
        n_flusso = len(oggetti)
        oggetti.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {n_flusso} 0 R "
                       f"/Resources << /Font << /F1 3 0 R >> >> >>")
        figli.append(len(oggetti))
    oggetti[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in figli)}] /Count {len(figli)} >>"
    out, pos = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(oggetti, 1):
        pos.append(len(out))
        corpo = o if isinstance(o, bytes) else o.encode("latin-1")
        out += f"{i} 0 obj\n".encode() + corpo + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(oggetti) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{p:010d} 00000 n \n" for p in pos).encode()
    out += f"trailer\n<< /Size {len(oggetti) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


ROTO = _pdf(["Roto NX - Catalogo per profili in alluminio\nCTL_107_IT_v0 \xb7 02 / 2024 \xb7 1",
             "7.1.2 Sicurezza\nN 200 1 P - Roto Sil 742199\n400 1 P - Roto Sil 255285\nCTL_107_IT_v0 \xb7 02 / 2024 \xb7 2"])
ROTO_NUOVO = _pdf(["Roto NX - Catalogo\nCTL_107_IT_v1 \xb7 03 / 2026 \xb7 1", "4.1 Cremonese\nCremonese AR 999001"])
IGNOTO = _pdf(["Listino Rossi Accessori 2026\n3.1 Cerniere\nABC12345 Cerniera a scomparsa",
               "3.2 Maniglie\nMAN-2001 Maniglia DK argento"])


@pytest.fixture
def app(tmp_path):
    a = crea_app(tmp_path / "t.db")
    a.config["TESTING"] = True
    return a


def _testo(r):
    assert r.status_code == 200, r.status_code
    return r.get_data(as_text=True)


def _aggiungi(client, dati: bytes, nome="catalogo.pdf", fornitore=None):
    """Si carica solo il file (il fornitore lo propone il programma nell'anteprima)."""
    import io
    return _testo(client.post("/cataloghi", data={"azione": "aggiungi", "file": (io.BytesIO(dati), nome)},
                              content_type="multipart/form-data", follow_redirects=True))


def _conta(app, sql):
    c = connetti(app.config["DB"])
    try:
        return c.execute(sql).fetchone()[0]
    finally:
        c.close()


def test_lettori_riconoscono_edizione_e_produttore(tmp_path):
    info = lc.riconosci(["x\nCTL_107_IT_v0 · 02 / 2024 · 12"])
    assert info["lettore"] == "roto" and info["conosciuta"] and info["edizione"] == "CTL_107_IT v0 02/2024"
    assert lc.leggi(info, [])["nome"] == "Roto NX pista 16"
    nuova = lc.riconosci(["CTL_107_IT_v1 · 03 / 2026"])
    assert nuova["lettore"] == "roto" and not nuova["conosciuta"] and lc.leggi(nuova, []) is None
    assert lc.riconosci(["GIESSE istruzioni I0374005"])["conosciuta"]
    assert not lc.riconosci(["Giesse scheda I0374006"])["conosciuta"]          # revisione nuova della scheda
    assert lc.riconosci(["catalogo qualsiasi"]) is None


def test_pdf_riconosciuto_anteprima_poi_conferma(app):
    client = app.test_client()
    t = _aggiungi(client, ROTO)
    assert "Riconosciuto" in t and "CTL_107_IT v0 02/2024" in t and "Conferma e carica" in t
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi") == 0        # niente salvato prima della conferma
    impronta = t.split('name="impronta" value="')[1].split('"')[0]
    t = _testo(client.post("/cataloghi", data={"azione": "importa", "impronta": impronta, "file_nome": "roto.pdf",
                                               "fornitore_nome": "Cerbone S.p.A."}, follow_redirects=True))
    assert "Catalogo caricato" in t and "PDF allegato" in t
    assert _conta(app, "SELECT COUNT(*) FROM documenti_catalogo WHERE edizione = 'CTL_107_IT v0 02/2024'") == 1
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi_fornitori") == 1
    # in arrivo non resta niente
    archivio = app.config["DB"].rsplit("/", 1)[0] + "/archivio_file/cataloghi/_in_arrivo"
    import os
    assert not os.listdir(archivio)
    # il visore mostra la pagina e i codici; l'immagine della pagina si genera
    t = _testo(client.get("/cataloghi/pdf/1?p=2"))
    assert "742199" in t and "Collega a una voce" in t
    r = client.get("/cataloghi/pdf/1/pagina/2.png")
    assert r.status_code == 200 and r.data[:4] == b"\x89PNG"
    # riquadro collegato al kit: compare nella scheda Kit
    t = _testo(client.post("/cataloghi/pdf/1", data={"p": "2", "voce": "kit:1", "x0": "0.05", "y0": "0.05",
                                                     "x1": "0.6", "y1": "0.3", "descrizione": "Chiusura"},
                           follow_redirects=True))
    assert "Collegata" in t
    assert client.get("/cataloghi/immagine/1.png").data[:4] == b"\x89PNG"
    assert "Chiusura" in _testo(client.get("/cataloghi/1?scheda=kit"))
    t = _testo(client.get("/cataloghi/1?scheda=documento&q=Sicurezza"))
    assert "pagina 2" in t
    # il PDF originale resta salvato: si vede accanto ai dati (pannello come per le fatture) e si scarica uguale
    t = _testo(client.get("/cataloghi/1"))
    assert "Vedi il PDF" in t and "data-apri-doc" in t and "Scarica" in t
    r = client.get("/cataloghi/pdf/1/file?scarica=1")
    assert r.data == ROTO and "attachment" in r.headers["Content-Disposition"]
    assert "inline" in client.get("/cataloghi/pdf/1/file").headers.get("Content-Disposition", "inline")
    # nel file da condividere c'e' il PDF ma non le immagini delle pagine (si rifanno da sole)
    import zipfile
    from pathlib import Path
    from gestionale import archivio_db as adb
    c = connetti(app.config["DB"])
    z = adb.esporta(c, Path(app.config["DB"]).parent, con_file=Path(app.config["DB"]).parent / "archivio_file")
    c.close()
    nomi = zipfile.ZipFile(z).namelist()
    assert any(n.endswith(".pdf") for n in nomi) and not any("/pagine_" in n for n in nomi)
    assert any("/ritagli/" in n for n in nomi)


def test_pdf_ignoto_prova_poi_prosegui_o_fermati(app):
    client = app.test_client()
    t = _aggiungi(client, IGNOTO, "listino_rossi.pdf")
    assert "Formato non riconosciuto" in t and "ABC12345" in t and "Cerniere" in t
    assert "Prosegui" in t and "Fermati" in t
    impronta = t.split('name="impronta" value="')[1].split('"')[0]
    # fermati: niente salvato, il file in arrivo si toglie
    t = _testo(client.post("/cataloghi", data={"azione": "fermati", "impronta": impronta}, follow_redirects=True))
    assert "Non ho salvato niente" in t
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi") == 0
    # di nuovo, e questa volta prosegui con un catalogo nuovo
    t = _aggiungi(client, IGNOTO, "listino_rossi.pdf")
    impronta = t.split('name="impronta" value="')[1].split('"')[0]
    t = _testo(client.post("/cataloghi", data={"azione": "allega", "impronta": impronta, "file_nome": "listino_rossi.pdf",
                                               "fornitore_nome": "Rossi", "catalogo_id": "", "nome": "Accessori Rossi",
                                               "marca": "Rossi", "tipo": "accessori", "anno": "2026"},
                           follow_redirects=True))
    assert "PDF allegato" in t and "Codici trovati nel PDF" in t and "ABC12345" in t
    assert _conta(app, "SELECT COUNT(*) FROM articoli") == 0          # i codici si aggiungono solo se spuntati
    t = _testo(client.post("/cataloghi/1", data={"azione": "codici", "scheda": "articoli", "codice": "ABC12345",
                                                 "descr_ABC12345": "Cerniera a scomparsa", "famiglia": "accessorio"},
                           follow_redirects=True))
    assert "Aggiunti ad Articoli: 1" in t
    assert _conta(app, "SELECT COUNT(*) FROM articoli WHERE codice = 'ABC12345' AND descrizione = 'Cerniera a scomparsa' "
                       "AND fornitore_id IS NOT NULL") == 1
    # lo stesso PDF una seconda volta: si avvisa che e' gia' allegato
    t = _aggiungi(client, IGNOTO, "listino_rossi.pdf")
    assert "già allegato" in t


def test_edizione_nuova_mostra_le_differenze(app):
    client = app.test_client()
    c = connetti(app.config["DB"])
    ct.carica_incluso(c, "roto_nx_pista16.json", c.execute("INSERT INTO fornitori (nome) VALUES ('Roto')").lastrowid)
    c.commit()
    c.close()
    t = _aggiungi(client, ROTO_NUOVO)
    assert "non è ancora convertita" in t and "CTL_107_IT v1 03/2026" in t
    assert "non sono in questo PDF" in t            # codici del catalogo che hai e che mancano nel PDF nuovo
    # edizione nuova: va in un catalogo a parte (consigliato), il fornitore e' quello che vende la vecchia
    assert "Nuovo catalogo (consigliato)" in t and "questa è nuova e va in un catalogo a parte" in t
    assert 'selected>Consigliato: Roto (vende già Roto NX pista 16' in t


def test_riconosce_il_fornitore_senza_sceglierlo_prima(app):
    """Si carica solo il file: il fornitore lo propone il programma (qui: ha gia' un prezzo su un codice del PDF)."""
    client = app.test_client()
    c = connetti(app.config["DB"])
    fid = c.execute("INSERT INTO fornitori (nome) VALUES ('PRIMA FERRAMENTA S.R.L.')").lastrowid
    c.execute("INSERT INTO fornitori (nome) VALUES ('Cerbone S.p.A.')")
    aid = c.execute("INSERT INTO articoli (codice, descrizione, um) VALUES ('742199', 'Roto Sil', 'pz')").lastrowid
    c.execute("INSERT INTO prezzi (articolo_id, fornitore_id, prezzo, um_prezzo, valido_dal) VALUES (?, ?, 3.5, 'pz', '2026-01-01')",
              (aid, fid))
    c.commit()
    c.close()
    t = _aggiungi(client, ROTO, fornitore="")
    assert "Cosa ho riconosciuto" in t and "Roto Frank" in t
    assert 'selected>Consigliato: PRIMA FERRAMENTA S.R.L. (1 codice del catalogo ha già un suo prezzo)' in t
    assert "Proposta debole" not in t.split("Consigliato:")[0]
    # senza fornitore si puo' caricare lo stesso: si collega dopo
    impronta = t.split('name="impronta" value="')[1].split('"')[0]
    t = _testo(client.post("/cataloghi", data={"azione": "importa", "impronta": impronta, "file_nome": "roto.pdf",
                                               "fornitore_id": "", "marca": "Roto Frank AG"}, follow_redirects=True))
    assert "Nessun fornitore collegato" in t
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi_fornitori") == 0
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi WHERE marca = 'Roto Frank AG'") == 1
    # un catalogo gia' convertito passa anche lui dall'anteprima
    t = _testo(client.post("/cataloghi", data={"azione": "aggiungi", "incluso": "giesse_futura_3d.json"}))
    assert "Conferma e carica" in t and "conversione già pronta" in t
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi WHERE nome = 'Giesse Futura 3D'") == 0
    t = _testo(client.post("/cataloghi", data={"azione": "importa", "incluso": "giesse_futura_3d.json",
                                               "fornitore_id": str(fid)}, follow_redirects=True))
    assert "Catalogo caricato" in t
    assert _conta(app, "SELECT COUNT(*) FROM cataloghi c JOIN cataloghi_fornitori cf ON cf.catalogo_id = c.id "
                       "WHERE c.nome = 'Giesse Futura 3D'") == 1


def test_fornitore_cataloghi_molti_a_molti(app):
    client = app.test_client()
    c = connetti(app.config["DB"])
    a = c.execute("INSERT INTO fornitori (nome) VALUES ('Cerbone')").lastrowid
    b = c.execute("INSERT INTO fornitori (nome) VALUES ('Altro distributore')").lastrowid
    c.commit()
    cid = ct.carica_incluso(c, "giesse_futura_3d.json", a)["catalogo_id"]
    c.close()
    t = _testo(client.get(f"/fornitori/{a}?vista=cataloghi"))
    assert "Giesse Futura 3D" in t and "Aggiungi un catalogo" in t
    t = _testo(client.post(f"/fornitori/{b}", data={"vista": "cataloghi", "azione": "catalogo_collega",
                                                    "catalogo_id": str(cid)}, follow_redirects=True))
    assert "Giesse Futura 3D" in t and "Cerbone" in t                 # "anche da"
    c = connetti(app.config["DB"])
    assert [f["nome"] for f in ct.fornitori_di(c, cid)] == ["Cerbone", "Altro distributore"]
    assert len(ct.elenco(c, fornitore_id=b)) == 1
    ct.scollega_fornitore(c, cid, a)
    assert [f["nome"] for f in ct.fornitori_di(c, cid)] == ["Altro distributore"]
    c.close()
    # la vista prodotti resta quella di sempre
    assert "Aumenta il listino" in _testo(client.get(f"/fornitori/{a}"))


def test_migrazione_del_fornitore_unico(tmp_path):
    """Database di prima: cataloghi.fornitore_id diventa il collegamento e la marca; la colonna sparisce."""
    vecchio = tmp_path / "vecchio.db"
    s = sqlite3.connect(vecchio)
    s.executescript("""
        CREATE TABLE fornitori (id INTEGER PRIMARY KEY, nome TEXT NOT NULL);
        CREATE TABLE cataloghi (id INTEGER PRIMARY KEY, fornitore_id INTEGER REFERENCES fornitori(id),
            nome TEXT NOT NULL, anno INTEGER, versione TEXT, tipo TEXT NOT NULL DEFAULT 'sistema', file_nome TEXT,
            caricamento_id INTEGER, note TEXT, attivo INTEGER NOT NULL DEFAULT 1,
            inserito_il TEXT NOT NULL DEFAULT (datetime('now','localtime')));
        INSERT INTO fornitori VALUES (1, 'PR Building');
        INSERT INTO cataloghi (id, fornitore_id, nome, versione) VALUES (7, 1, 'PE75TT HI', '2025');
        INSERT INTO cataloghi (id, nome) VALUES (8, 'Senza fornitore');""")
    s.commit()
    s.close()
    c = connetti(vecchio)
    assert "fornitore_id" not in [r[1] for r in c.execute("PRAGMA table_info(cataloghi)")]
    assert c.execute("SELECT marca FROM cataloghi WHERE id = 7").fetchone()[0] == "PR Building"
    assert [tuple(r) for r in c.execute("SELECT catalogo_id, fornitore_id FROM cataloghi_fornitori")] == [(7, 1)]
    assert not c.execute("PRAGMA foreign_key_check").fetchall()
    c.close()
    connetti(vecchio).close()            # riaprire non rifà niente


def test_descrizione_proposta_dal_titolo_di_sezione():
    testo = "7.1.2 Sicurezza\nAgganciabile su un lato\nN 200 1 P – Roto Sil 255284"
    assert cp.descrizione_proposta(testo, "255284") == "Sicurezza · N P Roto Sil"
    assert cp.codici_nel_testo("N 200 1 P – Roto Sil 255284\nPR50553 Fermavetro\nalto 1400 mm", set()) \
        == ["PR50553", "255284"]
