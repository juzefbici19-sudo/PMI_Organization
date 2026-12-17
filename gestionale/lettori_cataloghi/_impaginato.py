"""Testo delle pagine con la sua posizione, per leggere le tabelle dei cataloghi.

Il testo semplice di un PDF attacca le colonne ("LT-122" e "2" diventano "LT-1222"): qui ogni carattere ha il
suo riquadro, e una riga si divide in celle dove lo stacco tra due caratteri e' largo (una colonna nuova).
Le distinte di taglio spesso sono stampate in orizzontale su una pagina verticale: si guarda la direzione di
scrittura di ogni riga e si ragiona in coordinate "lungo la riga" (u) e "da una riga all'altra" (v), cosi'
una pagina girata si legge come una dritta. Ogni cella tiene anche il suo centro sulla pagina (x, y), per
mettere insieme testi scritti in direzioni diverse (es. la colonna delle confezioni scritta in verticale).
"""
from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Iterable

STACCO_PAROLA = 0.2       # in altezze del carattere: piu' di cosi' tra due pezzi della stessa riga e' uno spazio
STACCO_COLONNA = 1.3      # piu' di cosi' e' un'altra colonna
STESSA_RIGA = 0.45        # due pezzi con le righe piu' vicine di cosi' (in altezze) stanno sulla stessa riga


@dataclass
class Cella:
    testo: str
    u0: float             # inizio e fine lungo la riga (punti)
    u1: float
    v: float              # posizione della riga: cresce andando verso il basso della tabella
    h: float              # altezza dei caratteri
    x: float = 0.0        # centro sulla pagina, in punti dall'angolo in basso a sinistra
    y: float = 0.0
    grigio: bool = False  # testo grigio: nelle distinte sono le righe alternative

    @property
    def uc(self) -> float:
        return (self.u0 + self.u1) / 2


@dataclass
class Riga:
    celle: list[Cella] = field(default_factory=list)
    v: float = 0.0
    ruotata: bool = False

    @property
    def testo(self) -> str:
        return " ".join(c.testo for c in self.celle)

    def __repr__(self) -> str:                      # comodo nei test e nelle prove
        return " | ".join(c.testo for c in self.celle)


def _pdfium():
    try:
        import pypdfium2 as pdfium
        import pypdfium2.raw as raw
    except ImportError as e:                       # pragma: no cover
        raise RuntimeError("manca la libreria pypdfium2 per leggere i PDF.") from e
    return pdfium, raw


def _grigio(raw, tp, i) -> bool:
    try:
        r, g, b, a = (ctypes.c_uint() for _ in range(4))
        if not raw.FPDFText_GetFillColor(tp, i, *(ctypes.byref(x) for x in (r, g, b, a))):
            return False
        r, g, b = r.value, g.value, b.value
        return max(r, g, b) - min(r, g, b) < 25 and 60 <= (r + g + b) / 3 <= 215
    except Exception:                              # versioni vecchie di pdfium: niente colore
        return False


def _caratteri(raw, tp) -> list[list[tuple]]:
    """Le righe di pdfium, ognuna come elenco di (carattere, sinistra, basso, destra, alto, grigio, spazio prima)."""
    righe, cur, spazio = [], [], False
    for i in range(tp.count_chars()):
        cod = raw.FPDFText_GetUnicode(tp.raw, i)
        ch = chr(cod) if cod else ""
        if ch in ("\r", "\n"):
            if cur:
                righe.append(cur)
            cur, spazio = [], False
            continue
        if ch in ("", "\ufffe", "\x02"):
            continue
        if ch.isspace():
            spazio = True
            continue
        try:                               # riquadro "largo" (avanzamento del carattere): lettere vicine si toccano
            l, b, r, t = tp.get_charbox(i, loose=True)
        except Exception:
            try:
                l, b, r, t = tp.get_charbox(i)
            except Exception:
                continue
        if r - l <= 0 and t - b <= 0:
            continue
        cur.append((ch, l, b, r, t, _grigio(raw, tp.raw, i), spazio))
        spazio = False
    if cur:
        righe.append(cur)
    return righe


def _direzione(car: list[tuple]) -> tuple[int, int] | None:
    """(asse, verso) della scrittura dai passi tra un carattere e il successivo: asse 0 = orizzontale,
    1 = verticale. None se la riga ha un carattere solo."""
    voti: dict[tuple[int, int], float] = {}
    for a, z in zip(car, car[1:]):
        dx = (z[1] + z[3]) / 2 - (a[1] + a[3]) / 2
        dy = (z[2] + z[4]) / 2 - (a[2] + a[4]) / 2
        if abs(dx) < 0.3 and abs(dy) < 0.3:
            continue
        d = (0, 1 if dx > 0 else -1) if abs(dx) >= abs(dy) else (1, 1 if dy > 0 else -1)
        voti[d] = voti.get(d, 0) + 1
    return max(voti, key=voti.get) if voti else None


def _uv(c: tuple, direzione: tuple[int, int]) -> tuple[float, float, float, float]:
    """Riquadro del carattere in coordinate della riga: u0, u1 (lungo la riga), v (centro), h (altezza)."""
    l, b, r, t = c[1:5]
    asse, verso = direzione
    if asse == 0:
        u0, u1 = (l, r) if verso > 0 else (-r, -l)
        v = -(b + t) / 2 if verso > 0 else (b + t) / 2           # dall'alto in basso
        return u0, u1, v, t - b
    u0, u1 = (b, t) if verso > 0 else (-t, -b)
    v = (l + r) / 2 if verso > 0 else -(l + r) / 2               # righe successive verso destra o sinistra
    return u0, u1, v, r - l


class _Pezzo:
    """Caratteri vicini, nello stesso ordine e sulla stessa riga."""

    def __init__(self, c, uv, alt):
        self.testo, self.u0, self.u1, self.vs, self.alt = c[0], uv[0], uv[1], [uv[2]], alt
        self.box = list(c[1:5])
        self.grigi = [c[5]]

    def aggiungi(self, c, uv, spazio):
        self.testo += (" " if spazio else "") + c[0]
        self.u1 = max(self.u1, uv[1])
        self.vs.append(uv[2])
        self.box = [min(self.box[0], c[1]), min(self.box[1], c[2]), max(self.box[2], c[3]), max(self.box[3], c[4])]
        self.grigi.append(c[5])

    @property
    def v(self):
        return median(self.vs)


def _pezzi(car: list[tuple], direzione) -> list[_Pezzo]:
    alt = median(max(_uv(c, direzione)[3], 0.5) for c in car)
    out: list[_Pezzo] = []
    cur = None
    for c in car:
        uv = _uv(c, direzione)
        if cur is not None:
            stacco = uv[0] - cur.u1
            if abs(uv[2] - cur.vs[-1]) > 0.5 * alt or stacco > STACCO_COLONNA * alt or stacco < -0.5 * alt:
                out.append(cur)
                cur = None
            else:
                cur.aggiungi(c, uv, c[6] or stacco > STACCO_PAROLA * alt)
                continue
        cur = _Pezzo(c, uv, alt)
    if cur is not None:
        out.append(cur)
    return out


def _cella(pezzi: list[_Pezzo]) -> Cella:
    testo = pezzi[0].testo
    for a, z in zip(pezzi, pezzi[1:]):
        testo += (" " if z.u0 - a.u1 > STACCO_PAROLA * a.alt else "") + z.testo
    l = min(p.box[0] for p in pezzi)
    b = min(p.box[1] for p in pezzi)
    r = max(p.box[2] for p in pezzi)
    t = max(p.box[3] for p in pezzi)
    grigi = [g for p in pezzi for g in p.grigi]
    return Cella(testo.strip(), pezzi[0].u0, max(p.u1 for p in pezzi), median(v for p in pezzi for v in p.vs),
                 median(p.alt for p in pezzi), (l + r) / 2, (b + t) / 2, sum(grigi) > len(grigi) / 2)


def righe_pagina(tp, raw) -> list[Riga]:
    """Le righe della pagina: pezzi con la stessa posizione v uniti in una riga e ordinati lungo la riga;
    pezzi vicini diventano una cella, uno stacco largo apre una cella nuova."""
    gruppi = [(car, _direzione(car)) for car in _caratteri(raw, tp)]
    conta: dict = {}
    for car, d in gruppi:
        if d:
            conta[d] = conta.get(d, 0) + len(car)
    principale = max(conta, key=conta.get) if conta else (0, 1)
    per_dir: dict[tuple, list[_Pezzo]] = {}
    for car, d in gruppi:          # una riga di un carattere prende la direzione piu' usata nella pagina
        per_dir.setdefault(d or principale, []).extend(_pezzi(car, d or principale))
    out: list[Riga] = []
    for d, pezzi in per_dir.items():
        pezzi.sort(key=lambda p: p.v)
        file: list[list[_Pezzo]] = []
        for p in pezzi:
            if file and abs(median(x.v for x in file[-1]) - p.v) <= STESSA_RIGA * max(p.alt, file[-1][0].alt):
                file[-1].append(p)
            else:
                file.append([p])
        for fila in file:
            fila.sort(key=lambda p: p.u0)
            visti, unici = set(), []
            for p in fila:                 # stesso testo nello stesso punto due volte (livelli doppi del PDF)
                k = (p.testo, round(p.u0))
                if k not in visti:
                    visti.add(k)
                    unici.append(p)
            celle, cur = [], [unici[0]]
            for p in unici[1:]:
                if p.u0 - max(x.u1 for x in cur) > STACCO_COLONNA * p.alt:
                    celle.append(_cella(cur))
                    cur = [p]
                else:
                    cur.append(p)
            celle.append(_cella(cur))
            celle = [c for c in celle if c.testo]
            if celle:
                out.append(Riga(celle, median(c.v for c in celle), d[0] == 1))
    out.sort(key=lambda r: (r.ruotata, r.v))
    return out


def leggi(percorso: Path | str, numeri: Iterable[int]) -> dict[int, list[Riga]]:
    """Le righe con le celle delle pagine indicate (numerate da 1)."""
    pdfium, raw = _pdfium()
    pdf = pdfium.PdfDocument(str(percorso))
    out: dict[int, list[Riga]] = {}
    try:
        for n in sorted(set(numeri)):
            if not 1 <= n <= len(pdf):
                continue
            page = pdf[n - 1]
            tp = page.get_textpage()
            try:
                out[n] = righe_pagina(tp, raw)
            finally:
                tp.close()
                page.close()
    finally:
        pdf.close()
    return out
