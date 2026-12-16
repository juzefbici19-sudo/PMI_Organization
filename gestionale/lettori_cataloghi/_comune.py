"""Cose in comune ai lettori: le conversioni gia' pronte in cataloghi_dati/."""
from __future__ import annotations

import json
from pathlib import Path

CARTELLA_DATI = Path(__file__).resolve().parent.parent / "cataloghi_dati"


def conversione(nome_file: str) -> dict:
    """Dati di un catalogo gia' convertito (cataloghi_dati/<nome_file>)."""
    f = CARTELLA_DATI / Path(nome_file).name
    return json.loads(f.read_text(encoding="utf-8"))
