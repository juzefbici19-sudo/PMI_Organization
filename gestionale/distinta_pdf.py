"""Lettura della "Distinta materiale" in PDF prodotta dal software serramenti.

Il PDF contiene testo vero (non scansione), quindi lo leggiamo riga per riga
e riconosciamo le quattro sezioni: profili, accessori, guarnizioni, riempimenti.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path


def _num(s: str) -> float:
    """Converte un numero in formato italiano ("1.234,5") in float."""
    return float(s.replace(".", "").replace(",", "."))


@dataclass
class RigaDistinta:
    famiglia: str                 # profilo, accessorio, guarnizione, riempimento
    codice: str
    descrizione: str = ""
    sistema: str | None = None
    serie: str | None = None
    quantita: float = 0.0         # nell'unita' indicata da `um`
    um: str = "pz"
    lunghezza_barra_m: float | None = None
    n_barre: int | None = None
    peso_kg: float | None = None
    lunghezza_utilizzata_m: float | None = None
    sfrido_pct: float | None = None
    larghezza_mm: int | None = None
    altezza_mm: int | None = None
    n_pezzi: int | None = None
    codice_ident: str | None = None

    @property
    def peso_kg_m(self) -> float | None:
        if self.peso_kg and self.n_barre and self.lunghezza_barra_m:
            return round(self.peso_kg / (self.n_barre * self.lunghezza_barra_m), 4)
        return None


@dataclass
class Distinta:
    riferimento: str | None = None          # "Ns. rif." = numero commessa
    data_documento: date | None = None
    righe: list[RigaDistinta] = field(default_factory=list)
    righe_non_riconosciute: list[str] = field(default_factory=list)

    def per_famiglia(self, famiglia: str) -> list[RigaDistinta]:
        return [r for r in self.righe if r.famiglia == famiglia]


RE_PAGINA = re.compile(r"^pag\.\s*\d+\s+(\d{2}/\d{2}/\d{4})$")
RE_RIF = re.compile(r"^Ns\. rif\.:\s*(\S+)")
RE_SEZIONE = re.compile(r"^Distinta (profili|accessori|guarnizioni|riempimenti)$")
RE_SISTEMA = re.compile(r"^Sistema:\s*(.+?)(?:\s+-\s+Serie:\s*(.+))?$")
RE_PROFILO = re.compile(
    r"^(?P<codice>\S+)\s+(?P<lung>[\d.,]+) m\s+(?P<n>\d+)\s+(?P<peso>[\d.,]+) kg\s+"
    r"(?P<usata>[\d.,]+) m\s+(?P<sfrido>[\d.,]+)%$"
)
RE_QTA = re.compile(r"^(?P<codice>.+?)\s+(?P<qta>[\d.,]+)\s*(?P<um>pz|m)$")
RE_VETRO = re.compile(
    r"^(?P<prefisso>.*?)\s*(?P<l>\d+) mm × (?P<h>\d+) mm\s+(?P<n>\d+)\s*pz\s+(?P<ident>\S+)$"
)

# Righe di intestazione/totali da ignorare.
IGNORA = (
    # intestazioni di colonna (righe intere, per non scartare descrizioni
    # come "Guarnizione vetro esterna")
    re.compile(r"^Lunghezza N° Lunghezza$"),
    re.compile(r"^Profilo Finitura Peso barre Sfrido$"),
    re.compile(r"^barra barre utilizzata$"),
    re.compile(r"^(Accessorio|Guarnizione) Finitura Quantità$"),
    re.compile(r"^Misure Codice$"),
    re.compile(r"^Riempimento N° pezzi$"),
    re.compile(r"^LxH ident\.$"),
    re.compile(r"^Totale"),
    re.compile(r"^\d+\s+[\d.,]+ kg$"),          # subtotale profili
    re.compile(r"^\d+\s*pz$"),                  # subtotale riempimenti
    re.compile(r"^(Nessun fornitore|Materiale senza un fornitore specifico)$"),
)

SEZIONE_FAMIGLIA = {
    "profili": "profilo",
    "accessori": "accessorio",
    "guarnizioni": "guarnizione",
    "riempimenti": "riempimento",
}


def estrai_testo(percorso: str | Path) -> str:
    import pdfplumber

    with pdfplumber.open(str(percorso)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages)


def leggi_pdf(percorso: str | Path) -> Distinta:
    return analizza_testo(estrai_testo(percorso))


def analizza_testo(testo: str) -> Distinta:
    d = Distinta()
    sezione: str | None = None
    sistema = serie = None
    ultima: RigaDistinta | None = None
    intestazione_pagina = 0      # le 2 righe dopo "pag.N" sono intestazione ditta
    vetro_codice: str | None = None
    vetro_descr: list[str] = []
    vetri: list[RigaDistinta] = []

    for grezza in testo.splitlines():
        riga = grezza.strip()
        if not riga:
            continue

        m = RE_PAGINA.match(riga)
        if m:
            if d.data_documento is None:
                g, mm, a = m.group(1).split("/")
                d.data_documento = date(int(a), int(mm), int(g))
            intestazione_pagina = 1
            ultima = None
            continue
        if intestazione_pagina == 1:          # nome ditta / associazione
            intestazione_pagina = 0
            continue
        m = RE_RIF.match(riga)
        if m:
            d.riferimento = d.riferimento or m.group(1)
            continue
        m = RE_SEZIONE.match(riga)
        if m:
            sezione = SEZIONE_FAMIGLIA[m.group(1)]
            sistema = serie = None
            ultima = None
            continue
        m = RE_SISTEMA.match(riga)
        if m:
            sistema, serie = m.group(1).strip(), (m.group(2) or "").strip() or None
            ultima = None
            continue
        if any(p.match(riga) for p in IGNORA):
            continue
        if sezione is None:
            d.righe_non_riconosciute.append(riga)
            continue

        if sezione == "profilo":
            m = RE_PROFILO.match(riga)
            if m:
                ultima = RigaDistinta(
                    famiglia="profilo", codice=m["codice"], sistema=sistema, serie=serie,
                    lunghezza_barra_m=_num(m["lung"]), n_barre=int(m["n"]),
                    peso_kg=_num(m["peso"]), lunghezza_utilizzata_m=_num(m["usata"]),
                    sfrido_pct=_num(m["sfrido"]), quantita=int(m["n"]), um="barre",
                )
                d.righe.append(ultima)
                continue
        elif sezione in ("accessorio", "guarnizione"):
            m = RE_QTA.match(riga)
            if m:
                ultima = RigaDistinta(
                    famiglia=sezione, codice=m["codice"].strip(), sistema=sistema, serie=serie,
                    quantita=_num(m["qta"]), um=m["um"],
                )
                d.righe.append(ultima)
                continue
        elif sezione == "riempimento":
            m = RE_VETRO.match(riga)
            if m:
                if m["prefisso"]:
                    vetro_codice = m["prefisso"].strip()
                l_mm, h_mm, n = int(m["l"]), int(m["h"]), int(m["n"])
                r = RigaDistinta(
                    famiglia="riempimento", codice=vetro_codice or "VETRO", sistema=sistema,
                    larghezza_mm=l_mm, altezza_mm=h_mm, n_pezzi=n, codice_ident=m["ident"],
                    quantita=round(l_mm * h_mm * n / 1_000_000, 3), um="m2",
                )
                d.righe.append(r)
                vetri.append(r)
                continue
            # riga di descrizione del vetro (puo' stare tra le righe misure)
            if vetro_codice is None and not vetri:
                vetro_codice = riga
            else:
                vetro_descr.append(riga)
            continue

        # Riga di descrizione (anche su piu' righe) dell'ultimo articolo.
        if ultima is not None:
            ultima.descrizione = (ultima.descrizione + " " + riga).strip()
        else:
            d.righe_non_riconosciute.append(riga)

    descr_vetro = " ".join(vetro_descr).strip()
    for r in vetri:
        r.descrizione = descr_vetro
    return d
