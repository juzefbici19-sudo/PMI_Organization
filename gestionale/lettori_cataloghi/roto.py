"""Roto Frank: cataloghi tecnici "CTL".

A pie' di pagina c'e' sempre il codice del catalogo con lingua, versione e mese/anno, es.
"CTL_107_IT_v0 · 02 / 2024". Lo stesso numero di catalogo con versione o data diverse e' un'edizione nuova.
"""
from __future__ import annotations

import re

from ._comune import conversione

CODICE = re.compile(r"\b(CTL_\d+)_([A-Z]{2})_v(\d+)\W{1,6}(\d{2})\s*/\s*(\d{4})")
# edizioni gia' convertite: (catalogo, lingua, versione, mese, anno) -> file in cataloghi_dati/
CONVERTITE = {("CTL_107", "IT", "0", "02", "2024"): "roto_nx_pista16.json"}
NOMI = {"CTL_107": "Roto NX pista 16"}


def riconosci(testi: list[str]) -> dict | None:
    for t in testi[:12] + testi[-3:]:
        m = CODICE.search(t or "")
        if m:
            break
    else:
        return None
    chiave = m.groups()
    cat, lingua, ver, mese, anno = chiave
    dati_file = CONVERTITE.get(chiave)
    return {"nome": conversione(dati_file)["nome"] if dati_file else NOMI.get(cat, f"Roto {cat}"),
            "marca": "Roto Frank", "tipo": "accessori", "documento": cat,
            "edizione": f"{cat}_{lingua} v{ver} {mese}/{anno}", "anno": int(anno),
            "conosciuta": dati_file is not None, "dati_file": dati_file}
