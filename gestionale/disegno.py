"""Disegno del serramento in SVG, visto dall'interno, con i simboli di apertura e le quote.

Simboli (tratteggiati, convenzione europea): il vertice del triangolo indica il lato delle cerniere.
- anta a battente: vertice a metà del lato delle cerniere;
- ribalta (vasistas): vertice in basso, al centro;
- anta-ribalta: tutti e due.
Le quote sono le misure di luce (o la punta lunga, se le misure sono state date cosi').
Il disegno si genera dai numeri del calcolo: nessun testo scritto dall'utente finisce nell'SVG.
"""
from __future__ import annotations

from html import escape

TRATTEGGIO = "6 4"


def _n(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _quota(x1, y1, x2, y2, testo, verticale=False, a_sinistra=False) -> str:
    """Linea di quota con le frecce e il valore al centro."""
    out = [f'<line x1="{_n(x1)}" y1="{_n(y1)}" x2="{_n(x2)}" y2="{_n(y2)}" class="q"/>']
    if verticale:
        out += [f'<path d="M{_n(x1 - 3)},{_n(y1 + 6)} L{_n(x1)},{_n(y1)} L{_n(x1 + 3)},{_n(y1 + 6)}" class="q"/>',
                f'<path d="M{_n(x2 - 3)},{_n(y2 - 6)} L{_n(x2)},{_n(y2)} L{_n(x2 + 3)},{_n(y2 - 6)}" class="q"/>']
        cx, cy = (x1 - 4, (y1 + y2) / 2) if a_sinistra else (x1 + 4, (y1 + y2) / 2)
        out.append(f'<text x="{_n(cx)}" y="{_n(cy)}" class="t" transform="rotate(-90 {_n(cx)} {_n(cy)})" '
                   f'text-anchor="middle" dy="{-2 if a_sinistra else 10}">{escape(testo)}</text>')
    else:
        out += [f'<path d="M{_n(x1 + 6)},{_n(y1 - 3)} L{_n(x1)},{_n(y1)} L{_n(x1 + 6)},{_n(y1 + 3)}" class="q"/>',
                f'<path d="M{_n(x2 - 6)},{_n(y2 - 3)} L{_n(x2)},{_n(y2)} L{_n(x2 - 6)},{_n(y2 + 3)}" class="q"/>']
        out.append(f'<text x="{_n((x1 + x2) / 2)}" y="{_n(y1 + 14)}" class="t" text-anchor="middle">'
                   f'{escape(testo)}</text>')
    return "\n".join(out)


def svg(calc: dict, larghezza: int = 260, altezza: int = 300, quote: bool | None = None) -> str:
    """SVG del serramento dal calcolo della posizione (configuratore.calcola).

    quote=None: le quote si disegnano solo se il disegno e' abbastanza grande (miniature senza quote).
    """
    if quote is None:
        quote = min(larghezza, altezza) >= 150
    L, H = calc.get("L"), calc.get("H")
    if not L or not H:
        return ""
    est_l = calc.get("esterno_l") or L
    est_h = calc.get("esterno_h") or H
    margine_q = 34 if quote else 3                # spazio per le quote (sotto e a destra; a sinistra per Ht)
    var = calc.get("variabili") or {}
    ht = var.get("Ht")
    sinistra = margine_q if ht and quote else (8 if quote else 3)
    alto = 8 if quote else 3
    k = min((larghezza - sinistra - margine_q) / est_l, (altezza - alto - margine_q) / est_h)
    if k <= 0:
        return ""
    w, h = est_l * k, est_h * k
    x0, y0 = sinistra, alto
    ale_x, ale_y = (est_l - L) / 2 * k, (est_h - H) / 2 * k
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {larghezza} {altezza}" width="{larghezza}" '
           f'height="{altezza}" class="disegno-serramento" role="img" aria-label="Disegno del serramento">',
           "<style>.f{fill:#f4f6f8;stroke:#1f2a33;stroke-width:1.4}.a{fill:#e6eef6;stroke:#1f2a33;stroke-width:1.1}"
           ".v{fill:#d9ecf7;stroke:#7d98ab;stroke-width:.6}.s{fill:none;stroke:#1f2a33;stroke-width:.9;"
           f"stroke-dasharray:{TRATTEGGIO}}}.q{{fill:none;stroke:#6b7680;stroke-width:.8}}"
           ".t{font:11px system-ui,sans-serif;fill:#1f2a33}.m{fill:#1f2a33}</style>",
           f'<rect x="{_n(x0)}" y="{_n(y0)}" width="{_n(w)}" height="{_n(h)}" class="f"/>']
    # luce (dentro il telaio)
    lx, ly = x0 + ale_x, y0 + ale_y
    lw, lh = L * k, H * k
    ante = calc.get("ante") or []
    n = max(1, len(ante))
    if not ante:                                  # fisso o senza ante indicate
        out.append(f'<rect x="{_n(lx)}" y="{_n(ly)}" width="{_n(lw)}" height="{_n(lh)}" class="v"/>')
    bordo = max(3.0 if quote else 1.5, 45 * k)    # profilo dell'anta in vista
    mw, ml = (3.2, 14) if quote else (1.6, 7)     # maniglia: spessore e lunghezza
    for i, a in enumerate(ante):
        ax, aw = lx + lw * i / n, lw / n
        out.append(f'<rect x="{_n(ax + 1)}" y="{_n(ly + 1)}" width="{_n(max(0, aw - 2))}" '
                   f'height="{_n(max(0, lh - 2))}" class="a"/>')
        vx, vy, vw, vh = ax + bordo, ly + bordo, aw - 2 * bordo, lh - 2 * bordo
        if vw <= 0 or vh <= 0:
            continue
        if ht:                                    # traverso: due vetri
            yt = ly + lh - ht * k
            out.append(f'<rect x="{_n(vx)}" y="{_n(vy)}" width="{_n(vw)}" height="{_n(max(0, yt - bordo / 2 - vy))}" '
                       'class="v"/>')
            out.append(f'<rect x="{_n(vx)}" y="{_n(yt + bordo / 2)}" width="{_n(vw)}" '
                       f'height="{_n(max(0, vy + vh - yt - bordo / 2))}" class="v"/>')
        else:
            out.append(f'<rect x="{_n(vx)}" y="{_n(vy)}" width="{_n(vw)}" height="{_n(vh)}" class="v"/>')
        ap = a.get("apertura")
        cern_sx = (a.get("cerniere") or "sx") == "sx"
        x_c, x_m = (ax + 3, ax + aw - 3) if cern_sx else (ax + aw - 3, ax + 3)
        top, bot, mid = ly + 3, ly + lh - 3, ly + lh / 2
        if ap in ("anta", "anta_ribalta"):        # vertice sul lato delle cerniere
            out.append(f'<path d="M{_n(x_m)},{_n(top)} L{_n(x_c)},{_n(mid)} L{_n(x_m)},{_n(bot)}" class="s"/>')
        if ap in ("ribalta", "anta_ribalta"):     # vertice in basso
            out.append(f'<path d="M{_n(ax + 3)},{_n(top)} L{_n(ax + aw / 2)},{_n(bot)} L{_n(ax + aw - 3)},{_n(top)}" '
                       'class="s"/>')
        maniglia = ap != "anta" or n == 1
        if maniglia and ap != "ribalta":          # maniglia sul lato opposto alle cerniere
            hm = var.get("Hm")
            ym = (ly + lh - hm * k) if hm and hm * k < lh else mid
            xm = ax + aw - bordo / 2 if cern_sx else ax + bordo / 2
            out.append(f'<rect x="{_n(xm - mw / 2)}" y="{_n(ym - ml / 2)}" width="{_n(mw)}" height="{_n(ml)}" '
                       'rx="1.5" class="m"/>')
        elif ap == "ribalta":
            out.append(f'<rect x="{_n(ax + aw / 2 - ml / 2)}" y="{_n(ly + bordo / 2 - mw / 2)}" width="{_n(ml)}" '
                       f'height="{_n(mw)}" rx="1.5" class="m"/>')
    if not quote:
        out.append("</svg>")
        return "\n".join(out)
    # quote
    punta = calc.get("tipo_misura") == "punta_lunga"
    ql, qh = (est_l, est_h) if punta else (L, H)
    qx1, qx2 = (x0, x0 + w) if punta else (lx, lx + lw)
    qy1, qy2 = (y0, y0 + h) if punta else (ly, ly + lh)
    out.append(_quota(qx1, y0 + h + 12, qx2, y0 + h + 12, _n(ql)))
    out.append(_quota(x0 + w + 12, qy1, x0 + w + 12, qy2, _n(qh), verticale=True))
    if ht:
        out.append(_quota(x0 - 12, ly + lh - ht * k, x0 - 12, ly + lh, _n(ht), verticale=True, a_sinistra=True))
    out.append("</svg>")
    return "\n".join(out)
