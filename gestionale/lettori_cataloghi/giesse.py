"""Giesse (gruppo Tyman): schede di istruzione per il montaggio della ferramenta.

Ogni scheda ha un codice fisso piu' tre cifre di revisione, es. I0374005 = scheda I0374, revisione 005:
una revisione nuova aggiorna la stessa scheda con la stessa impaginazione.
"""
from __future__ import annotations

import re

from ._comune import conversione

CODICE = re.compile(r"\b(I\d{4})(\d{3})[A-Z0-9]{0,4}\b")
# schede gia' convertite: (scheda, revisione) -> file in cataloghi_dati/
CONVERTITE = {("I0180", "005"): "giesse_futura_3d.json", ("I0374", "005"): "giesse_futura_3d.json"}
NOMI = {"I0180": "Giesse Futura 3D", "I0374": "Giesse Futura 3D"}


def riconosci(testi: list[str]) -> dict | None:
    testo = "\n".join(testi[:4] + testi[-2:])
    if "giesse" not in testo.lower():
        return None
    trovati = CODICE.findall(testo)
    if not trovati:
        return None
    noti = [k for k in trovati if k in CONVERTITE]
    scheda, rev = noti[0] if noti else trovati[0]
    dati_file = CONVERTITE.get((scheda, rev))
    return {"nome": conversione(dati_file)["nome"] if dati_file else NOMI.get(scheda, f"Giesse {scheda}"),
            "marca": "Giesse", "tipo": "accessori", "documento": scheda, "edizione": f"{scheda} rev. {rev}",
            "conosciuta": dati_file is not None, "dati_file": dati_file}
