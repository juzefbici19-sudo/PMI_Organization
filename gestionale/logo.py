"""Logo dell'azienda nella barra in alto: ritaglio, sfondo trasparente e versione chiara per la barra scura."""
from __future__ import annotations

import io

from PIL import Image


def prepara(dati: bytes, max_altezza: int = 96, per_fondo_scuro: bool = True) -> bytes:
    """Da un'immagine con sfondo chiaro: ritaglia i margini, toglie lo sfondo e rende chiari i tratti scuri
    (cosi' si legge sulla barra blu); i colori accesi restano colorati, un po' schiariti."""
    img = Image.open(io.BytesIO(dati)).convert("RGBA")
    px = img.load()
    w, h = img.size
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    po = out.load()
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            luce = (r + g + b) / 3
            alfa = int(max(0, min(255, (245 - luce) * 255 / 165)) * a / 255)   # sfondo chiaro -> trasparente
            if alfa < 8:
                continue
            satur = max(r, g, b) - min(r, g, b)
            if not per_fondo_scuro:           # colori originali, solo sfondo tolto
                po[x, y] = (r, g, b, alfa)
            elif satur > 60:                    # colore (es. il blu): schiarito per il fondo scuro
                po[x, y] = (min(255, r + 70), min(255, g + 90), min(255, b + 40), alfa)
            else:                             # nero/grigio -> bianco
                po[x, y] = (255, 255, 255, alfa)
    box = out.getbbox()
    if box:
        out = out.crop(box)
    if out.height > max_altezza:
        out = out.resize((round(out.width * max_altezza / out.height), max_altezza), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    return buf.getvalue()
