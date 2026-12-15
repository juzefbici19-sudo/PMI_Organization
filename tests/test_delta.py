import sqlite3
from gestionale.db import connetti
from gestionale import archivio_db as adb, delta


def _base(tmp_path):
    c = connetti(tmp_path / "g.db")
    c.execute("INSERT INTO fornitori (nome) VALUES ('Vecchio Srl')")
    c.execute("INSERT INTO articoli (codice, descrizione, famiglia, um) VALUES ('A1', 'Profilo', 'profilo', 'pz')")
    c.execute("INSERT INTO commesse (numero, cliente) VALUES ('C-1', 'Rossi')")
    c.commit()
    file = adb.copia(c, tmp_path / "backup.db")
    c.execute("UPDATE articoli SET descrizione = 'Profilo nuovo' WHERE codice = 'A1'")
    c.execute("DELETE FROM commesse WHERE numero = 'C-1'")
    fid = c.execute("INSERT INTO fornitori (nome) VALUES ('Nuovo Spa')").lastrowid
    fa = c.execute("INSERT INTO fatture (tipo, numero, data, controparte, totale, fornitore_id) "
                   "VALUES ('acquisto', 'F-9', '2026-12-14', 'Nuovo Spa', 50, ?)", (fid,)).lastrowid
    c.execute("INSERT INTO righe_fattura (fattura_id, descrizione, importo) VALUES (?, 'riga', 50)", (fa,))
    c.commit()
    return c, file


def test_confronta_raggruppa(tmp_path):
    c, file = _base(tmp_path)
    gruppi = {g["gruppo"]: g["voci"] for g in delta.confronta(c, file)}
    assert {v["azione"] for v in gruppi["Commesse"]} == {"eliminato"}
    fat = gruppi["Fatture"][0]
    assert fat["azione"] == "nuovo" and fat["dettagli"] == 1          # la riga segue la fattura
    art = gruppi["Articoli e prezzi"][0]
    assert art["azione"] == "modificato" and ("Descrizione", "Profilo", "Profilo nuovo") in art["campi"]
    assert [v["etichetta"] for v in gruppi["Fornitori e clienti"]] == ["Fornitore · Nuovo Spa"]


def test_unisci_tiene_scelte_e_dipendenze(tmp_path):
    c, file = _base(tmp_path)
    chiavi = {v["chiave"]: v for g in delta.confronta(c, file) for v in g["voci"]}
    fattura = next(k for k in chiavi if k.startswith("fatture:"))
    esito = delta.unisci(c, file, {fattura}, tmp_path / "unito.db")     # solo la fattura
    assert esito["aggiunte_per_dipendenza"] == 1                           # il fornitore nuovo
    u = connetti(tmp_path / "unito.db")
    f = u.execute("SELECT f.id, fo.nome FROM fatture f JOIN fornitori fo ON fo.id = f.fornitore_id").fetchone()
    assert f["nome"] == "Nuovo Spa"
    assert u.execute("SELECT COUNT(*) FROM righe_fattura WHERE fattura_id = ?", (f["id"],)).fetchone()[0] == 1
    assert u.execute("SELECT descrizione FROM articoli").fetchone()[0] == "Profilo"     # scartata
    assert u.execute("SELECT COUNT(*) FROM commesse").fetchone()[0] == 1              # scartata
    # i trigger tornano all'apertura
    u.execute("UPDATE articoli SET descrizione = 'x'")
    assert u.execute("SELECT COUNT(*) FROM storico WHERE tabella = 'articoli' AND azione = 'U'").fetchone()[0] >= 1


def test_unisci_tutto_e_id_occupato(tmp_path):
    c, file = _base(tmp_path)
    # nel file c'e' gia' un'altra fattura con lo stesso id di quella nuova
    fid = c.execute("SELECT id FROM fatture").fetchone()[0]
    f = sqlite3.connect(str(file))
    f.execute("INSERT INTO fatture (id, tipo, numero, data, totale, uid) VALUES (?, 'vendita', 'V-1', '2026-12-01', 10, 'altro')", (fid,))
    f.commit(); f.close()
    tutte = {v["chiave"] for g in delta.confronta(c, file) for v in g["voci"]}
    delta.unisci(c, file, tutte, tmp_path / "unito.db")
    u = connetti(tmp_path / "unito.db")
    assert u.execute("SELECT COUNT(*) FROM fatture").fetchone()[0] == 2
    nuova = u.execute("SELECT id FROM fatture WHERE numero = 'F-9'").fetchone()[0]
    assert nuova != fid
    assert u.execute("SELECT fattura_id FROM righe_fattura").fetchone()[0] == nuova
    assert u.execute("SELECT descrizione FROM articoli").fetchone()[0] == "Profilo nuovo"
    assert u.execute("SELECT COUNT(*) FROM commesse").fetchone()[0] == 0
