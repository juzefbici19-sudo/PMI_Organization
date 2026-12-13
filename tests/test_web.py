import io
from pathlib import Path

import pytest

from gestionale.web import crea_app


@pytest.fixture
def client(tmp_path):
    app = crea_app(tmp_path / "t.db")
    app.config["TESTING"] = True
    return app.test_client()


def test_pagine_vuote(client):
    for url in ("/", "/importa", "/articoli", "/magazzino", "/commesse"):
        assert client.get(url).status_code == 200, url


def test_flusso_completo(client):
    pdf = Path("/mnt/user-data/uploads/InventarioPMI/input/Distinta materiale.pdf")
    if not pdf.exists():
        pytest.skip("PDF di esempio non disponibile")
    r = client.post("/importa", data={"tipo": "distinta", "file": (io.BytesIO(pdf.read_bytes()), pdf.name)},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "36 righe" in r.get_data(as_text=True)
    listino = b"codice;prezzo;um\n402.001.01;0,55;pz\nR72C758;9,80;kg\n"
    r = client.post("/importa", data={"tipo": "listino", "valido_dal": "2026-01-01", "fornitore": "OS",
                                      "file": (io.BytesIO(listino), "listino.csv")},
                    content_type="multipart/form-data", follow_redirects=True)
    assert "2 prezzi importati" in r.get_data(as_text=True)
    client.post("/magazzino/nuovo", data={"codice": "SEDE"})
    r = client.post("/magazzino/movimento", data={"tipo": "carico", "codice": "402.001.01",
                    "quantita": "200", "magazzino": "SEDE", "data": "2026-02-01"}, follow_redirects=True)
    assert "Movimento registrato" in r.get_data(as_text=True)
    r = client.get("/magazzino?data=2026-12-31")
    assert "110,00" in r.get_data(as_text=True)
    r = client.get("/commesse/1?data=2026-09-24")
    testo = r.get_data(as_text=True)
    assert "Commessa 2421/2026" in testo and "1.048,98" in testo   # 107,039 kg * 9,80
    assert client.get("/commesse/1/excel").status_code == 200
    assert client.get("/articoli/1").status_code == 200
