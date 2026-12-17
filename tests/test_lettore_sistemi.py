"""Lettore generico dei cataloghi di sistema (Cerbone e simili): tabelle lette dalla posizione del testo.

I PDF delle prove sono fatti qui, con il testo messo dove lo mette un catalogo vero: elenco profili, elenco
accessori a due colonne con la confezione scritta in verticale, distinta di taglio anche ruotata di 90°.
"""
import io
import re

import pytest

from gestionale import catalogo_pdf as cp
from gestionale import configuratore as cf
from gestionale import lettori_cataloghi as lc
from gestionale.db import connetti
from gestionale.lettori_cataloghi import sistemi as si
from gestionale.web import crea_app


def _pdf(pagine: list[list[tuple]], ruotate=()) -> bytes:
    """PDF A4 con testo posizionato: ogni pagina e' una lista di (x, y, testo[, grigio[, verticale]]).
    Le pagine in 'ruotate' sono impaginate in orizzontale (842 x 595) e girate di 90° come nei cataloghi:
    il testo va dal basso verso l'alto. 'verticale' gira una scritta sola (le confezioni negli elenchi)."""
    oggetti = ["<< /Type /Catalog /Pages 2 0 R >>", None,
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"]
    figli = []
    for n, voci in enumerate(pagine):
        righe = []
        for v in voci:
            x, y, testo = v[:3]
            colore = "0.34 0.35 0.35 rg" if len(v) > 3 and v[3] else "0 0 0 rg"
            t = testo.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            if len(v) > 4 and v[4]:
                righe.append(f"BT {colore} /F1 8 Tf 0 1 -1 0 {x} {y} Tm ({t}) Tj ET")
            elif n in ruotate:
                righe.append(f"BT {colore} /F1 8 Tf 0 1 -1 0 {595 - y} {x} Tm ({t}) Tj ET")
            else:
                righe.append(f"BT {colore} /F1 8 Tf 1 0 0 1 {x} {y} Tm ({t}) Tj ET")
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


COPERTINA = [(60, 760, "SERIE PROVA 70"), (60, 740, "EDIZIONE MARZO 2025"),
             (60, 700, "Il telaio fisso avra' un'aletta di battuta sul muro di 20mm."),
             (60, 680, "1,6 W/m2q VALORE DI TRASMITTANZA TERMICA nodo laterale"),
             (60, 660, "Profilati in alluminio a taglio termico, barre da 6,5 m."),
             (60, 80, "Cerbone S.p.A. si riserva il diritto di modificare i prodotti senza preavviso.")]

PROFILI = [(60, 780, "CODICE"), (150, 780, "DESCRIZIONE"), (450, 780, "PESO"), (450, 768, "Kg/m"),
           (60, 740, "PR7001"), (150, 740, "TELAIO A L"), (450, 740, "1,138"),
           (60, 700, "PR8052"), (150, 700, "ANTA (camera europea)"), (450, 700, "1,415"),
           (60, 660, "PR1301"), (150, 660, "RIPORTO ANTA CENTRALE"), (450, 660, "0,512"),
           (60, 620, "PR2018"), (150, 620, "FERMAVETRO 18"), (450, 620, "0,210"),
           (60, 580, "PR2023"), (150, 580, "FERMAVETRO 23"), (450, 580, "0,230")]

ACCESSORI = [(40, 790, "ACCESSORI CODICE DESCRIZIONE"), (320, 790, "ACCESSORI CODICE DESCRIZIONE"),
             (110, 740, "MX1080"), (170, 745, "Squadra a cianfrinare"), (170, 735, "(19,2 x 9,5)"),
             (110, 680, "MX0192"), (170, 680, "Spina con manico"),
             (390, 740, "GU8308"), (450, 740, "Guarnizione centrale"),
             (390, 680, "GU2355"), (450, 680, "Guarnizione battuta anta")]
# confezioni scritte in verticale a destra di ogni meta', all'altezza del loro codice
CONF = [(300, 728, "100 pz.", False, True), (300, 668, "250 pz.", False, True),
        (580, 731, "300 m", False, True), (580, 671, "150 m", False, True)]


def _distinta(due_ante=False):
    """Distinta impaginata in orizzontale (842 x 595): vetri a sinistra, poi profili e accessori."""
    t = [(40, 560, "FINESTRA 2 ANTE" if due_ante else "FINESTRA 1 ANTA"),
         (220, 520, "CODICE"), (270, 520, "DESCRIZIONE"), (390, 520, "QUOTE DI TAGLIO N\xb0 PZ."),
         (520, 520, "CODICE"), (570, 520, "DESCRIZIONE"), (760, 520, "N\xb0 PZ."),
         (220, 510, "code"), (270, 510, "description"), (390, 510, "cutting size"), (460, 510, "part."),
         (520, 510, "code"), (570, 510, "description"), (760, 510, "part.")]
    profili = [("PR7001 Traverso telaio", "LT", "2"), ("PR7001 Montante telaio", "HT", "2"),
               ("PR8052 Traverso anta", "LT/2-7,7 (=LAP)" if due_ante else "LT-34", "4" if due_ante else "2"),
               ("PR8052 Montante anta", "HT-34 (=HA)", "4" if due_ante else "2"),
               ("PR20XX Traverso fermavetro", "LT-106,6", "2"), ("PR20XX Montante fermavetro", "HT-106,6", "2")]
    accessori = [("MX1080 Squadra giunzione telaio e anta", "8"), ("MX0192 Spina con manico", "*"),
                 ("SP1205 Supporto vetro", "8+(2L+2H/800)"), ("GU8308 Guarnizione centrale", "2L+2H")]
    y = 495
    for i in range(max(len(profili), len(accessori))):
        if i < len(profili):
            cod, quota, pz = profili[i]
            t += [(220, y, cod), (390, y, quota), (462, y, pz)]
        if i < len(accessori):
            cod, q = accessori[i]
            t += [(520, y, cod), (762, y, q)]
        y -= 12
    t += [(220, y, "PR40XX Traverso fermavetro", True), (390, y, "LT-122", True), (462, y, "2", True)]
    t += [(30, 420, "LARGHEZZA VETRO"), (110, 420, "LT-126"), (100, 408, "1"),
          (30, 396, "ALTEZZA VETRO"), (110, 396, "HT-126"),
          (520, 380, "ESCLUSE FERRAMENTA DI MOVIMENTAZIONE"),
          (220, 360, "GIOCO PERIMETRALE TRA PROFILATO E VETRO 5 MM. MINIMO"),
          (220, 348, "* VEDI TAVOLE DI LAVORAZIONE")]
    return t


def _catalogo(ruota=True) -> bytes:
    pagine = [COPERTINA, PROFILI, ACCESSORI + CONF, _distinta(), _distinta(True)]
    return _pdf(pagine, {3, 4} if ruota else set())


def _salva(tmp_path, dati: bytes, nome="Catalogo SERIE PROVA 70.pdf"):
    p = tmp_path / nome
    p.write_bytes(dati)
    return p


def test_elenco_accessori_a_due_colonne_con_confezioni_in_verticale(tmp_path):
    from gestionale.lettori_cataloghi import _impaginato as im
    pdf = _salva(tmp_path, _pdf([ACCESSORI + CONF]))
    acc = si.leggi_elenco_accessori(im.leggi(pdf, [1]))
    assert set(acc) == {"MX1080", "MX0192", "GU8308", "GU2355"}
    assert acc["MX1080"]["descrizione"] == "Squadra a cianfrinare (19,2 x 9,5)"
    assert acc["MX1080"]["confezione"] == "100 pz." and acc["MX0192"]["confezione"] == "250 pz."
    assert acc["GU8308"]["um"] == "m" and acc["GU2355"]["confezione"] == "150 m"


# ------------------------------------------------------------------ formule

@pytest.mark.parametrize("testo, aletta, attesa, dubbio", [
    ("LT", 22, "L+44", False),
    ("LT-34", 22, "L+10", False),
    ("HT-34 (=HA)", 22, "H+10", False),
    ("LT/2-7,7 (=LAP)", 22, "L/2+14,3", False),
    ("HT-59 sp12,5* (=HAC)", 22, "H-15", True),
    ("LT/2-74*", 22, "L/2-52", True),
    ("LT-34", None, "L-34", False),
])
def test_converti_formula_dal_telaio_alla_luce(testo, aletta, attesa, dubbio):
    formula, note, d = si.converti_formula(testo, aletta)
    assert formula == attesa
    assert d is dubbio
    if dubbio:
        assert note


def test_formula_non_leggibile():
    formula, note, d = si.converti_formula("vedi tavola", 22)
    assert formula is None and d and note


# ------------------------------------------------------------------ riconoscimento e lettura

@pytest.mark.parametrize("ruota", [True, False])
def test_legge_elenchi_e_distinte(tmp_path, ruota):
    pdf = _salva(tmp_path, _catalogo(ruota))
    t, info, dati = cp.riconosci(pdf, pdf.name)
    assert info["lettore"] == "sistemi" and info["conosciuta"] and info["automatico"]
    assert info["marca"] == "Cerbone"
    assert info["nome"] == "Prova 70"
    assert info["edizione"] == "marzo 2025" and info["anno"] == 2025
    assert info["pagine"]["distinte"] == [4, 5]
    assert dati is not None
    se = dati["serie"][0]
    assert se["aletta_mm"] == 20 and se["uf"] == 1.6 and se["barra_m"] == 6.5
    art = {a["codice"]: a for a in dati["articoli"]}
    assert art["PR7001"]["famiglia"] == "profilo" and art["PR7001"]["kg_m"] == 1.138
    # nell'elenco accessori la descrizione era "Squadra a cianfrinare": quella della distinta e' piu' chiara
    assert art["MX1080"]["famiglia"] == "accessorio"
    assert art["GU8308"]["famiglia"] == "guarnizione" and art["GU8308"]["um"] == "m"
    assert {v["codice"] for v in se["varianti"]} == {"PR2018", "PR2023"}

    sc = {s["nome"]: s for s in se["schemi"]}
    uno = sc["Finestra 1 anta (camera europea)"]
    assert uno["ferramenta"] == "camera_europea"
    assert uno["prodotto"] == "finestra" and uno["n_ante"] == 1 and uno["pagina"] == "4"
    righe = {(r["descrizione"]): r for r in uno["righe"]}
    assert righe["Traverso telaio"]["misura"] == "L+40" and righe["Traverso telaio"]["pezzi"] == "2"
    assert righe["Traverso telaio"]["gruppo"] == "telaio" and righe["Traverso telaio"]["direzione"] == "O"
    assert righe["Montante anta"]["misura"] == "H+6" and righe["Montante anta"]["direzione"] == "V"
    assert righe["Traverso fermavetro"]["variante"] == "fermavetro"
    assert righe["Vetro"]["misura"] == "L-86" and righe["Vetro"]["misura2"] == "H-86"
    assert righe["Vetro"]["pezzi"] == "1"
    assert righe["Spina con manico"]["da_verificare"]            # quantita' "*": da vedere sul catalogo
    assert righe["Supporto vetro"]["pezzi"] == "8+((2L+2H)/800)" and righe["Supporto vetro"]["da_verificare"]
    assert righe["Guarnizione centrale"]["tipo"] == "guarnizione"
    assert righe["Guarnizione centrale"]["misura"] == "2L+2H"
    kit = [r for r in uno["righe"] if r["tipo"] == "kit"]
    assert {r["variante"] for r in kit} == {"anta_ribalta", "anta", "ribalta"}
    assert "Hm" in uno["variabili"]
    # la riga in grigio e' un'alternativa: nelle note, non nella distinta
    assert "PR40XX" in uno["note"] and not any(r.get("codice") == "PR40XX" for r in uno["righe"])

    due = sc["Finestra 2 ante (camera europea)"]
    righe = {(r["descrizione"]): r for r in due["righe"]}
    assert righe["Traverso anta"]["misura"] == "L/2+12,3" and righe["Traverso anta"]["pezzi"] == "4"


def test_catalogo_cerbone_con_distinte_disegnate():
    """Come la persiana Shadow: catalogo Cerbone riconosciuto, ma le distinte sono disegni: niente dati,
    il PDF si allega con l'avviso."""
    testi = ["CATALOGO SISTEMI\nPERSIANA SHADOW\nedizione gennaio 2020",
             "CE-031 Peso 1.106 gr/ml",
             "CERBONE S.p.A. si riserva la facolta' di apportare modifiche"]
    info = lc.riconosci(testi, nome_file="CATALOG-LAVORAZIONI PERSIANA SHADOW.pdf")
    assert info["lettore"] == "sistemi" and info["marca"] == "Cerbone"
    assert info["conosciuta"] is False and "disegni" in info["avviso"]
    assert info["edizione"] == "gennaio 2020"
    assert lc.leggi(info, testi) is None


def test_altri_pdf_non_sono_cataloghi_di_sistema():
    assert si.riconosci(["Listino Rossi Accessori 2026\n3.1 Cerniere\nABC12345 Cerniera a scomparsa"]) is None
    assert lc.riconosci(["Fattura n. 12 del 3/2/2026\nTotale 1.200,00"]) is None


def test_i_lettori_specifici_vengono_prima():
    """Roto e Giesse restano ai loro lettori anche se nel testo ci sono tabelle simili."""
    testi = ["Roto NX - Catalogo per profili in alluminio\nCTL_107_IT_v0 \xb7 02 / 2024 \xb7 1",
             "CODICE PESO Kg/m\nAB1234 1,2"]
    assert lc.riconosci(testi)["lettore"] == "roto"


# ------------------------------------------------------------------ dal popup Aggiungi al configuratore

@pytest.fixture
def app(tmp_path):
    a = crea_app(tmp_path / "t.db")
    a.config["TESTING"] = True
    return a


def test_aggiungi_anteprima_correggi_importa_e_calcola(app):
    cl = app.test_client()
    r = cl.post("/cataloghi", data={"azione": "aggiungi",
                                    "file": (io.BytesIO(_catalogo()), "Catalogo SERIE PROVA 70.pdf")},
                content_type="multipart/form-data")
    t = r.get_data(as_text=True)
    assert r.status_code == 200 and "Anteprima" in t
    assert "lettore dei cataloghi di sistema" in t and "Tabelle lette in automatico" in t
    assert 'name="nome" value="Prova 70"' in t                     # proposta modificabile
    assert 'name="versione" value="marzo 2025"' in t
    assert "Fermavetri e guarnizioni del vetro" in t                # avviso del lettore
    impronta = re.search(r'name="impronta" value="([^"]+)"', t).group(1)

    r = cl.post("/cataloghi", data={"azione": "importa", "impronta": impronta,
                                    "file_nome": "Catalogo SERIE PROVA 70.pdf", "nome": "Prova 70 CE",
                                    "versione": "03/2025", "anno": "2025", "tipo": "sistema", "marca": "Cerbone",
                                    "fornitore_nome": "Alluminio Sud", "ritorno": "/cataloghi"},
                follow_redirects=True)
    t = r.get_data(as_text=True)
    assert r.status_code == 200 and "Catalogo caricato: 2 tipologie" in t

    c = connetti(app.config["DB"])
    try:
        cat = c.execute("SELECT * FROM cataloghi").fetchone()
        assert (cat["nome"], cat["versione"], cat["marca"]) == ("Prova 70 CE", "03/2025", "Cerbone")
        assert c.execute("SELECT nome FROM serie").fetchone()["nome"] == "Prova 70 CE"
        assert c.execute("SELECT COUNT(*) FROM documenti_catalogo").fetchone()[0] == 1
        sc = c.execute("SELECT id FROM schemi WHERE nome LIKE 'Finestra 1 anta%'").fetchone()
        calc = cf.calcola(c, {"schema_id": sc["id"], "larghezza_mm": 800, "altezza_mm": 1200,
                              "tipo_misura": "luce", "quantita": 1})
    finally:
        c.close()
    per = {r["descrizione"]: r for r in calc["righe"]}
    assert per["Traverso telaio"]["misura"] == 840 and per["Traverso telaio"]["codice"] == "PR7001"
    assert per["Montante anta"]["misura"] == 1206
    # 8 supporti + uno ogni 800 mm di perimetro (4000 mm): 13 pezzi, interi
    assert per["Supporto vetro"]["pezzi"] == 13
