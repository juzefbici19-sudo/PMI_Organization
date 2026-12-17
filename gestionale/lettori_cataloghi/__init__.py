"""Lettori dei cataloghi in PDF: uno per produttore e formato.

Ogni produttore impagina a modo suo, ma tra un'edizione e la successiva lo schema di solito resta quello:
Roto numera i cataloghi (CTL_107_IT_v0 · 02/2024), Giesse le schede (I0374 revisione 005). Per questo
quando arriva un catalogo in un formato nuovo si scrive qui un lettore (un modulo con riconosci() e
leggi()) e lo si riusa per gli aggiornamenti.

riconosci(testi) guarda il testo delle pagine e dice che documento e' e che edizione; leggi() da' i dati
del catalogo (serie, distinte, kit, articoli) nello stesso formato dell'Excel e di cataloghi_dati/.
Un'edizione che il lettore non conosce NON si importa alla cieca: il PDF si allega lo stesso (pagine,
codici, immagini) e si avvisa che la conversione va aggiornata.

Se nessun lettore specifico (ne' una conversione gia' pronta) lo riconosce, prova il lettore generico dei
cataloghi di sistema (sistemi.py: elenco profili, elenco accessori e distinte di taglio come quelli Cerbone):
legge le tabelle dalla posizione del testo nella pagina e segna con ⚠ quello che e' da controllare.
"""
from __future__ import annotations

import json
import re

from . import giesse, roto, sistemi
from ._comune import CARTELLA_DATI, conversione

LETTORI = [roto, giesse]          # lettori di un formato preciso: si provano per primi
GENERICI = [sistemi]              # lettori di un tipo di catalogo: dopo le conversioni gia' pronte
SOGLIA_CODICI = 0.6          # quota dei codici di una conversione che devono esserci nel PDF


def _per_codici(testi: list[str]) -> dict | None:
    """Ultima prova: un catalogo convertito i cui codici articolo sono quasi tutti nel PDF (es. il PE75,
    convertito da un testo senza il codice dell'edizione). L'edizione resta da confermare a occhio."""
    tutto = "\n".join(testi)
    trovati = set(re.findall(r"[A-Z0-9][A-Z0-9.\-]{3,}", tutto))
    migliore = None
    for f in sorted(CARTELLA_DATI.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        codici = {str(a["codice"]).strip() for a in d.get("articoli", []) if a.get("codice")}
        if len(codici) < 10:
            continue
        quota = len(codici & trovati) / len(codici)
        if quota >= SOGLIA_CODICI and (migliore is None or quota > migliore[0]):
            migliore = (quota, f.name, d)
    if migliore is None:
        return None
    quota, nome_file, d = migliore
    return {"lettore": "codici", "nome": d["nome"], "marca": d.get("marca"), "tipo": d.get("tipo"),
            "documento": d["nome"], "edizione": None, "conosciuta": True, "dati_file": nome_file,
            "avviso": f"Riconosciuto dai codici articolo ({quota:.0%} di quelli convertiti sono nel PDF), non dal "
                      f"codice dell'edizione: controlla che sia la stessa edizione ({d.get('versione') or d.get('anno')})."}


def riconosci(testi: list[str], nome_file: str | None = None) -> dict | None:
    """Che catalogo e': nome, marca, documento, edizione, se l'edizione e' gia' convertita (dati_file).
    nome_file serve ai lettori generici quando il nome del catalogo non e' scritto nel testo."""
    for lettore in LETTORI:
        info = lettore.riconosci(testi)
        if info:
            return {"lettore": _nome(lettore), "avviso": None, **info}
    info = _per_codici(testi)
    if info:
        return info
    for lettore in GENERICI:
        info = lettore.riconosci(testi, nome_file=nome_file)
        if info:
            return {"lettore": _nome(lettore), "avviso": None, **info}
    return None


def _nome(lettore) -> str:
    return lettore.__name__.rsplit(".", 1)[-1]


def leggi(info: dict | None, testi: list[str], pdf=None) -> dict | None:
    """Dati del catalogo, solo per un'edizione conosciuta; None = si allega il PDF senza importare dati.
    pdf (il percorso del file) serve ai lettori che guardano dove sta il testo nella pagina."""
    if not info or not info.get("conosciuta"):
        return None
    lettore = next((x for x in LETTORI + GENERICI if _nome(x) == info["lettore"]), None)
    if lettore in GENERICI:
        return lettore.leggi(testi, info, pdf)
    if lettore is not None and hasattr(lettore, "leggi"):
        return lettore.leggi(testi, info)
    return conversione(info["dati_file"]) if info.get("dati_file") else None
