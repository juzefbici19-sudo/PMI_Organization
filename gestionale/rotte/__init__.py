"""Le pagine del gestionale divise per area. Ogni modulo ha registra(app, h): h porta gli aiuti comuni
definiti in web.crea_app (db, _ditta, _scarica...)."""
from __future__ import annotations

from importlib import import_module

MODULI = [          # nell'ordine del menu
    "riepilogo", "bilancio", "fatture", "clienti", "dipendenti", "articoli", "fornitori",
    "magazzino", "preventivi", "commesse", "importa", "impostazioni", "cataloghi", "configuratore",
]


def registra_tutte(app, h) -> None:
    for nome in MODULI:
        import_module(f"{__name__}.{nome}").registra(app, h)
