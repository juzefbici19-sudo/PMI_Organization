"""Ottimizzazione del taglio delle barre (profili) con lama, intestatura e spezzoni riutilizzabili.

Regole:
- ogni pezzo consuma la sua lunghezza piu' lo spessore della lama;
- una barra nuova perde l'intestatura (su uno o su tutti e due i lati) prima del primo taglio;
- gli spezzoni gia' in magazzino si usano per primi e non hanno intestatura (sono gia' tagliati);
- quello che avanza alla fine di una barra e' uno spezzone riutilizzabile se e' lungo almeno lo sfrido
  minimo, altrimenti e' scarto.
Il metodo e' "best fit decreasing" (pezzi dal piu' lungo, ognuno nella barra dove avanza meno) piu' un
passaggio che prova a svuotare la barra meno piena spostando i suoi pezzi negli avanzi delle altre.
"""
from __future__ import annotations

from dataclasses import dataclass, field

EPS = 1e-6


@dataclass
class Pezzo:
    lunghezza: float                 # mm
    etichetta: str = ""              # es. "Pos. 1 · Montante telaio"
    rif: object = None               # qualsiasi riferimento (posizione, riga...)


@dataclass
class Barra:
    tipo: str                        # "barra" (nuova) o "spezzone" (dal magazzino)
    lunghezza: float                 # lunghezza totale
    utile: float                     # lunghezza tagliabile (senza intestature)
    spezzone_id: int | None = None
    pezzi: list[Pezzo] = field(default_factory=list)

    def usato(self, lama: float) -> float:
        return sum(p.lunghezza + lama for p in self.pezzi)

    def residuo(self, lama: float) -> float:
        return self.utile - self.usato(lama)


def ottimizza(pezzi: list[Pezzo], barra_mm: float, *, lama: float = 5, intestatura: float = 50,
              lati_intestatura: int = 1, sfrido_min: float = 800,
              spezzoni: list[tuple[int, float]] | None = None) -> dict:
    """Distribuisce i pezzi sulle barre. spezzoni = [(id, lunghezza_mm)] disponibili in magazzino.
    Restituisce barre usate, pezzi troppo lunghi, numero di barre nuove, spezzoni usati, avanzi e scarto."""
    if not barra_mm or barra_mm <= 0:
        raise ValueError("Manca la lunghezza della barra.")
    utile_nuova = barra_mm - intestatura * max(0, min(2, int(lati_intestatura)))
    if utile_nuova <= 0:
        raise ValueError("L'intestatura è più lunga della barra.")
    troppo_lunghi = [p for p in pezzi if p.lunghezza + lama > utile_nuova + EPS
                     and not any(p.lunghezza + lama <= s[1] + EPS for s in (spezzoni or []))]
    da_tagliare = sorted((p for p in pezzi if p not in troppo_lunghi), key=lambda p: -p.lunghezza)
    # spezzoni disponibili: si aprono solo se servono, dal piu' corto (cosi' si consumano gli avanzi)
    liberi = [Barra("spezzone", lung, lung, sid) for sid, lung in sorted(spezzoni or [], key=lambda s: s[1])]
    aperte: list[Barra] = []
    for p in da_tagliare:
        serve = p.lunghezza + lama
        # 1) la barra gia' aperta dove avanza meno
        candidate = [b for b in aperte if b.residuo(lama) + EPS >= serve]
        if candidate:
            min(candidate, key=lambda b: b.residuo(lama) - serve).pezzi.append(p)
            continue
        # 2) lo spezzone piu' corto che basta
        sp = next((b for b in liberi if b.utile + EPS >= serve), None)
        if sp is not None:
            liberi.remove(sp)
            sp.pezzi.append(p)
            aperte.append(sp)
            continue
        # 3) una barra nuova
        b = Barra("barra", barra_mm, utile_nuova)
        b.pezzi.append(p)
        aperte.append(b)
    _svuota_la_meno_piena(aperte, lama)
    for b in aperte:
        b.pezzi.sort(key=lambda p: -p.lunghezza)
    aperte.sort(key=lambda b: (b.tipo != "spezzone", -b.usato(lama)))
    return _riepilogo(aperte, troppo_lunghi, barra_mm, lama, sfrido_min)


def _svuota_la_meno_piena(barre: list[Barra], lama: float) -> None:
    """Prova a spostare tutti i pezzi della barra nuova meno piena negli avanzi delle altre."""
    nuove = [b for b in barre if b.tipo == "barra"]
    if len(barre) < 2 or not nuove:
        return
    meno = min(nuove, key=lambda b: b.usato(lama))
    altre = [b for b in barre if b is not meno]
    residui = {id(b): b.residuo(lama) for b in altre}
    piano = []
    for p in sorted(meno.pezzi, key=lambda p: -p.lunghezza):
        serve = p.lunghezza + lama
        cand = [b for b in altre if residui[id(b)] + EPS >= serve]
        if not cand:
            return
        dest = min(cand, key=lambda b: residui[id(b)] - serve)
        residui[id(dest)] -= serve
        piano.append((p, dest))
    for p, dest in piano:
        dest.pezzi.append(p)
    barre.remove(meno)


def _riepilogo(barre: list[Barra], troppo_lunghi: list[Pezzo], barra_mm: float, lama: float,
               sfrido_min: float) -> dict:
    righe, avanzi, scarto = [], [], 0.0
    for b in barre:
        res = max(0.0, b.residuo(lama))
        riutilizzabile = res + EPS >= sfrido_min and res > 0
        if riutilizzabile:
            avanzi.append(round(res, 1))
        else:
            scarto += res
        scarto += b.lunghezza - b.utile           # intestature
        righe.append({"tipo": b.tipo, "spezzone_id": b.spezzone_id, "lunghezza": b.lunghezza,
                      "utile": b.utile, "pezzi": [{"lunghezza": p.lunghezza, "etichetta": p.etichetta,
                                                    "rif": p.rif} for p in b.pezzi],
                      "usato": round(b.usato(lama), 1), "residuo": round(res, 1),
                      "riutilizzabile": riutilizzabile})
    netto = sum(p["lunghezza"] for r in righe for p in r["pezzi"])
    lame = sum(lama for r in righe for _ in r["pezzi"])
    lordo = sum(r["lunghezza"] for r in righe)
    # lunghezza "pagata": tutto tranne gli avanzi riutilizzabili, che restano in magazzino
    pagata = netto + lame + scarto
    return {"barre": righe, "troppo_lunghi": [{"lunghezza": p.lunghezza, "etichetta": p.etichetta,
                                               "rif": p.rif} for p in troppo_lunghi],
            "n_barre": sum(1 for r in righe if r["tipo"] == "barra"),
            "spezzoni_usati": [r["spezzone_id"] for r in righe if r["tipo"] == "spezzone"],
            "netto_mm": round(netto, 1), "lordo_mm": round(lordo, 1), "lama_mm": round(lame, 1),
            "scarto_mm": round(scarto, 1), "avanzi_mm": avanzi, "pagata_mm": round(pagata, 1),
            "sfrido_pct": round((lordo - netto) / lordo * 100, 1) if lordo else 0.0,
            "scarto_pct": round(scarto / lordo * 100, 1) if lordo else 0.0}
