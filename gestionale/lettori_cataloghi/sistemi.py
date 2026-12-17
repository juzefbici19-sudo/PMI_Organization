"""Cataloghi di sistema con elenco profili e distinte di taglio (Cerbone e cataloghi fatti allo stesso modo).

A differenza di Roto e Giesse, qui non serve una conversione preparata a mano: il lettore legge da solo
- l'ELENCO PROFILI (codice, descrizione, peso al metro),
- l'ELENCO ACCESSORI (codice, descrizione, confezione: pezzi o metri),
- le DISTINTE DI TAGLIO: profili con quota di taglio e pezzi, accessori con le quantita', misure del vetro.
Le tabelle si leggono con la posizione del testo (vedi _impaginato), anche quando sono girate.

Le formule restano quelle del catalogo; le misure del telaio LT e HT diventano L e H di luce piu' le due alette
(punta lunga = luce + 2 x aletta, come nel resto del programma), con la formula del catalogo nella nota.
Tutto quello che il catalogo lascia in sospeso ha il ⚠ da verificare: quantita' "*" (vedi tavole di
lavorazione), lavorazioni come "sp25*", codici da scegliere (SL20XX = fermavetro secondo il vetro), righe in
grigio (alternative), formule che a occhio non tornano. Niente si inventa: si segnala.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from statistics import median

from .. import formule as fo
from . import _impaginato as im

NOME = "dei cataloghi di sistema (Cerbone e simili)"

# produttori di sistemi che si riconoscono dal nome scritto nel PDF
MARCHE = {"cerbone": "Cerbone", "metra": "Metra", "alsistem": "Alsistem", "aluk": "AluK", "domal": "Domal",
          "schuco": "Schüco", "schüco": "Schüco", "reynaers": "Reynaers", "indinvest": "Indinvest",
          "pr building system": "PR Building System", "wicona": "Wicona", "technal": "Technal",
          "metalprogetti": "Metalprogetti", "allmetal": "Allmetal", "alcom": "Alcom"}
FORME = r"S\.?\s?p\.?\s?A\.?|S\.?\s?r\.?\s?l\.?|S\.?\s?n\.?\s?c\.?"
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]
PAROLE_DA_TOGLIERE = {"catalogo", "catalog", "cataloghi", "serie", "lavorazioni", "listino", "edizione", "rev",
                      "tecnico", "sistemi", "sistema", "pdf"}
NON_CODICE = {"A", "E", "DI", "DA", "IN", "CON", "PER", "IL", "LA", "LE", "AL", "KIT", "SET", "PZ", "MM", "N", "NR",
              "PU", "PE", "PVC", "TPE", "ML", "CP", "M"}

CODICE = re.compile(r"^(?=[A-Za-z0-9./+\-]*\d)[A-Z0-9][A-Za-z0-9./+\-]*$")
NUMERO = re.compile(r"^\d+(?:[.,]\d+)?$")
PESO = re.compile(r"^\d+[.,]\d{1,4}$")
CONFEZIONE = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(pz|pezzi|cp|coppie|m|ml|mt|kg|rotolo)?\.?$", re.I)
FAMIGLIA = re.compile(r"^(.*\d.*?)(X{1,3}|x{1,3})$")          # SL20XX, 028XX, SL18046x: codice da scegliere
TITOLO = re.compile(r"^(PORTA\s*FINESTRA|PORTAFINESTRA|FINESTRA|PORTA|SCORREVOLE|ALZANTE|VASISTAS|FISSO|"
                    r"PERSIANA|SPORTELLO|ANTA)\b[A-Z0-9 °.,/'()\-]*$")


# ------------------------------------------------------------------ riconoscimento (solo testo)

def _distinta(t: str) -> bool:
    t = (t or "").upper()
    return "CODICE" in t and bool(re.search(r"QUOTE?\s+DI\s+TAGLIO|MISURA\s+DI\s+TAGLIO|CUTTING\s+SIZE", t))


def _elenco_profili(t: str) -> bool:
    t = (t or "").upper()
    return "CODICE" in t and "PESO" in t and bool(re.search(r"KG\s*/\s*M", t)) and not _distinta(t)


def _elenco_accessori(t: str) -> bool:
    t = (t or "").upper()
    return "CODICE" in t and "ACCESSORI" in t and bool(re.search(r"\bCONF\b|\bPACK\b", t)) and not _distinta(t)


def _marca(testi: list[str]) -> str | None:
    tutto = "\n".join(testi)
    basso = " " + re.sub(r"\s+", " ", tutto.lower()) + " "
    for k, v in MARCHE.items():
        if re.search(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])", basso):
            return v
    m = Counter()
    for x in re.finditer(r"\b([A-Z][A-Za-z&]{2,}(?:\s[A-Z][A-Za-z&]{2,})?)\s+(?:" + FORME + r")", tutto):
        intorno = tutto[max(0, x.start() - 200): x.end() + 200].lower()
        if re.search(r"riserva|propriet|vietata|riproduzione|copyright|©|impegnano", intorno):
            m[x.group(1).strip()] += 1
    if m:
        nome = m.most_common(1)[0][0]
        return nome.title() if nome.isupper() else nome
    return None


def _bello(nome: str) -> str:
    """SINERGY LINEA -> Sinergy Linea (le sigle corte come CE o FP restano maiuscole)."""
    parole = []
    for p in nome.split():
        parole.append(p if (len(p) <= 3 and p.isupper()) or any(ch.isdigit() for ch in p) else p.capitalize())
    return " ".join(parole)


def _nome(testi: list[str], nome_file: str | None) -> str | None:
    """Nome della serie: 'Denominazione:' dei rapporti di prova, la descrizione per capitolato, 'SERIE X',
    altrimenti il nome del file senza le parole di contorno (catalogo, lavorazioni...)."""
    tutto = "\n".join(testi)
    trovati = Counter()
    for m in re.finditer(r"Denominazione\s*:\s*([A-Z][A-Z0-9 ]{2,40}?)(?:\s+-\s+|\s*$|\s{2,})", tutto, re.M):
        trovati[m.group(1).strip()] += 1
    for m in re.finditer(r"DESCRIZIONE PER CAPITOLATO\s+([A-Z][A-Z0-9 ]{2,40}?)\s*$", tutto, re.M):
        trovati[m.group(1).strip()] += 1
    if trovati:
        return _bello(trovati.most_common(1)[0][0])
    m = re.search(r"\bSERIE\s+([A-Z][A-Z0-9\- ]{2,30}?)\s*$", "\n".join(testi[:3]), re.M)
    if m:
        return _bello(m.group(1))
    if nome_file:
        base = re.sub(r"[_\s]+", " ", Path(nome_file).stem.replace("-", " - "))
        parole = [p for p in base.split() if p.lower().strip(".") not in PAROLE_DA_TOGLIERE and p != "-"]
        if parole:
            return _bello(" ".join(parole))
    return None


def _edizione(testi: list[str]) -> tuple[str | None, int | None]:
    tutto = "\n".join(testi[:6] + testi[-2:])
    m = re.search(r"EDIZIONE\s+(" + "|".join(MESI) + r")\s+(\d{4})", tutto, re.I)
    if m:
        return f"{m.group(1).lower()} {m.group(2)}", int(m.group(2))
    m = re.search(r"EDIZIONE\s+(?:DEL\s+)?(\d{1,2})\s*[/.\-]\s*(\d{4})", tutto, re.I)
    if m:
        return f"{int(m.group(1)):02d}/{m.group(2)}", int(m.group(2))
    m = re.search(r"EDIZIONE\s+(\d{4})", tutto, re.I)
    if m:
        return m.group(1), int(m.group(1))
    return None, None


def riconosci(testi: list[str], nome_file: str | None = None, **_) -> dict | None:
    distinte = [n for n, t in enumerate(testi, 1) if _distinta(t)]
    profili = [n for n, t in enumerate(testi, 1) if _elenco_profili(t)]
    accessori = [n for n, t in enumerate(testi, 1) if _elenco_accessori(t)]
    marca = _marca(testi)
    if not distinte and not profili and marca not in MARCHE.values():
        return None
    nome = _nome(testi, nome_file)
    versione, anno = _edizione(testi)
    info = {"nome": nome, "marca": marca, "tipo": "sistema", "documento": nome, "edizione": versione,
            "anno": anno, "conosciuta": bool(distinte or profili), "dati_file": None, "automatico": True,
            "lettore_nome": NOME, "pagine": {"distinte": distinte, "profili": profili, "accessori": accessori},
            "nome_file": Path(nome_file).name if nome_file else None}
    if not distinte and not profili:
        vuote = sum(1 for t in testi if len((t or "").split()) < 8)
        quante = f" ({vuote} pagine su {len(testi)} sono solo disegni)" if vuote else ""
        info["avviso"] = (f"Le distinte di taglio di questo catalogo non sono scritte come testo{quante}: stanno nei "
                          "disegni e il programma non le può leggere da solo. Il PDF si allega lo stesso (pagine, "
                          "codici e immagini da collegare); per avere le distinte nel configuratore manda il PDF a "
                          "Claude, che le converte a mano.")
    return info


# ------------------------------------------------------------------ aiuti sulle tabelle

def _codice_e_resto(testo: str) -> tuple[str | None, str]:
    """'SL73001 Traverso telaio' -> ('SL73001', 'Traverso telaio'); 'SV-9 NE BC Valvola' -> ('SV-9 NE BC', ...)."""
    parti = testo.split()
    if not parti or not CODICE.match(parti[0]):
        return None, testo
    n = 1
    while n < len(parti) - 1 and re.fullmatch(r"[A-Z0-9]{1,3}", parti[n]) and parti[n] not in NON_CODICE:
        n += 1
    return " ".join(parti[:n]), " ".join(parti[n:])


def _vicino(v: float, ancore: list, chiave=lambda a: a["v"], massimo: float = 1e9):
    migliore, dist = None, massimo
    for a in ancore:
        d = abs(chiave(a) - v)
        if d < dist:
            migliore, dist = a, d
    return migliore


def _passo(valori: list[float], predefinito: float) -> float:
    vv = sorted(valori)
    d = [b - a for a, b in zip(vv, vv[1:]) if b - a > 0.5]
    return median(d) if d else predefinito


def _unisci_descrizione(pezzi: list) -> str:
    return re.sub(r"\s+", " ", " ".join(c.testo for c in sorted(pezzi, key=lambda c: (round(c.v), c.u0)))).strip()


# ------------------------------------------------------------------ elenco profili

def leggi_elenco_profili(righe_pag: dict[int, list]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for n, righe in righe_pag.items():
        testa = next((r for r in righe if any(re.match(r"^COD", c.testo, re.I) for c in r.celle)
                      and any("PESO" in c.testo.upper() for c in r.celle)), None)
        if testa is None:
            continue
        c_cod = next(c for c in testa.celle if re.match(r"^COD", c.testo, re.I))
        c_peso = next(c for c in testa.celle if "PESO" in c.testo.upper())
        sotto = [r for r in righe if r.ruotata == testa.ruotata and r.v > testa.v + 0.5 * c_cod.h]
        ancore, resto = [], []
        for r in sotto:
            for c in r.celle:
                if c.u0 <= c_cod.u1 + 15 and c.u1 < c_peso.u0:
                    cod, desc = _codice_e_resto(c.testo)
                    if cod and c.u0 >= c_cod.u0 - 40:
                        ancore.append({"codice": cod, "v": c.v, "desc": [], "peso": None})
                        if desc:
                            resto.append(im.Cella(desc, c.u1, c.u1, c.v, c.h))
                        continue
                resto.append(c)
        if not ancore:
            continue
        massimo = 0.6 * _passo([a["v"] for a in ancore], 50)
        for c in resto:
            if re.fullmatch(r"(?i)code|profile|description|weight|kg\s*/\s*m|\(mm\)", c.testo):
                continue
            a = _vicino(c.v, ancore, massimo=massimo)
            if a is None:
                continue
            if PESO.match(c.testo) and abs(c.uc - c_peso.uc) < 60:
                a["peso"] = a["peso"] or fo.numero(c.testo)
            elif c.u0 > c_cod.u1 and c.u1 < c_peso.u0 + 5 and not NUMERO.match(c.testo):
                a["desc"].append(c)
        for a in ancore:
            prima = out.get(a["codice"])
            desc = _unisci_descrizione(a["desc"])
            if prima is None or len(desc) > len(prima["descrizione"]):
                out[a["codice"]] = {"descrizione": desc, "kg_m": a["peso"] or (prima or {}).get("kg_m"), "pagina": n}
    return out


# ------------------------------------------------------------------ elenco accessori

_PAROLE_ACCESSORI = [("accessori", r"\bACCESSOR\w*"), ("codice", r"\bCODICE\b|\bCOD\.?(?=\s|$)"),
                     ("descrizione", r"\bDESCRIZION\w*")]


def leggi_elenco_accessori(righe_pag: dict[int, list]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for n, righe in righe_pag.items():
        testa, parti = None, []
        for r in righe:
            if r.ruotata:
                continue
            parti = [x for c in r.celle for x in _colonne(c, _PAROLE_ACCESSORI)]
            tipi = [t for _, _, t in parti]
            if "codice" in tipi and "descrizione" in tipi:
                testa = r
                break
        if testa is None:
            continue
        codici = [(a, z) for a, z, t in parti if t == "codice"]
        descr = [(a, z) for a, z, t in parti if t == "descrizione"]
        inizi = [a for a, z, t in parti if t == "accessori"]
        if len(inizi) != len(codici):
            inizi = [a - 80 for a, z in codici]
        metà = []
        for i, (ca, cz) in enumerate(codici):
            da = next((a for a, z in descr if a > ca), cz + 20)
            fine = inizi[i + 1] if i + 1 < len(inizi) else 1e9
            metà.append({"cod_u0": ca, "desc_u0": da, "inizio": inizi[i], "fine": fine, "ancore": [], "frammenti": []})
        alt_testa = testa.celle[0].h
        sotto = [r for r in righe if not r.ruotata and r.v > testa.v + 2 * alt_testa]
        for r in sotto:
            for c in r.celle:
                m = next((x for x in reversed(metà) if c.u0 >= x["inizio"] - 5), None)
                if m is None or c.u0 >= m["fine"]:
                    continue
                if CONFEZIONE.match(c.testo):
                    continue
                if c.u0 < m["desc_u0"] - 3 and c.u0 >= m["cod_u0"] - 30:
                    cod, desc = _codice_e_resto(c.testo)
                    if cod:
                        m["ancore"].append({"codice": cod, "v": c.v, "y": c.y, "desc": [], "conf": None, "h": c.h})
                        if desc:
                            m["frammenti"].append(im.Cella(desc, c.u1, c.u1, c.v, c.h, c.x, c.y))
                    continue
                if c.u0 >= m["desc_u0"] - 3:
                    m["frammenti"].append(c)
        # confezioni: anche scritte in verticale; vanno all'accessorio piu' vicino della stessa meta'
        conf = [c for r in righe for c in r.celle if CONFEZIONE.match(c.testo)]
        for m in metà:
            ancore = m["ancore"]
            if not ancore:
                continue
            passo = _passo([a["v"] for a in ancore], 40)
            alt = median(a["h"] for a in ancore)
            # codici uno sotto l'altro (00UP2/Z, 00UP3/Z...): stessa descrizione per tutto il gruppo
            gruppi, cur = [], [ancore[0]]
            for a in sorted(ancore, key=lambda a: a["v"])[1:]:
                if a["v"] - cur[-1]["v"] < 1.6 * alt:
                    cur.append(a)
                else:
                    gruppi.append(cur)
                    cur = [a]
            gruppi.append(cur)
            for f in m["frammenti"]:
                if re.fullmatch(r"(?i)code|description|accessories|pack\.?|conf\.?", f.testo):
                    continue
                g = _vicino(f.v, gruppi, chiave=lambda g: min(max(f.v, g[0]["v"]), g[-1]["v"]),
                            massimo=max(0.6 * passo, 2 * alt))
                if g is not None:
                    for a in g:
                        a["desc"].append(f)
            x0 = m["inizio"] - 5
            for c in conf:
                if not (x0 <= c.x < m["fine"] - 5):
                    continue
                a = _vicino(c.y, ancore, chiave=lambda a: a["y"], massimo=max(0.6 * passo, 2 * alt))
                if a is not None and a["conf"] is None:
                    a["conf"] = c.testo
            for a in ancore:
                desc = re.sub(r"\s+", " ", re.sub(r"(?i)(?<!\w)(pz|cp|pack|conf)\.", " ", _unisci_descrizione(a["desc"])))
                desc = desc.strip()
                um = "pz"
                mm = CONFEZIONE.match(a["conf"] or "")
                if mm and (mm.group(2) or "").lower() in ("m", "ml", "mt"):
                    um = "m"
                prima = out.get(a["codice"])
                if prima is None or len(desc) > len(prima["descrizione"]):
                    out[a["codice"]] = {"descrizione": desc, "confezione": a["conf"], "um": um, "pagina": n}
    return out


# ------------------------------------------------------------------ distinte di taglio

def _tipo_colonna(testo: str) -> str | None:
    t = testo.upper()
    if re.match(r"^COD", t):
        return "codice"
    if re.match(r"^DESCR", t):
        return "descrizione"
    if re.search(r"QUOT|TAGLIO|MISUR", t):
        return "quota"
    if re.search(r"N\W*\s*PZ|^PZ|Q\.?\s*T|QUANT|PEZZI", t):
        return "pezzi"
    return None


def _separa_quota(testo: str) -> tuple[str, str | None]:
    """'Traverso anta secondaria LT/2-7,7 sp25* (=LAS)' -> descrizione e quota attaccate nella stessa cella."""
    m = re.search(r"\s((?:[LH][A-Z]{0,2}|\d|\()[^\s]*(?:\s+sp[\d,.]+\*?)?(?:\s*\(=\s*\w+\))?)\s*$", testo)
    if m and re.search(r"[LH]", m.group(1)) and re.search(r"[\d+\-/*]|^[LH]T?$", m.group(1)):
        return testo[:m.start()].strip(), m.group(1).strip()
    return testo, None


def converti_formula(testo: str, aletta: float | None) -> tuple[str | None, list[str], bool]:
    """Formula del catalogo -> formula del programma (L e H di luce). Torna formula, note, da verificare."""
    note, dubbio = [], False
    t = (testo or "").strip()
    if not t:
        return None, note, True
    t = re.sub(r"\(\s*=\s*\w+\s*\)", "", t).strip()                   # (=HA): solo il nome della misura
    sp = re.findall(r"\bsp\s*([\d,.]+)\s*\*?", t)
    if sp:
        t = re.sub(r"\bsp\s*[\d,.]+\s*\*?", "", t).strip()
        note.append(f"lavorazione sp{sp[0]}* (vedi tavole di lavorazione del catalogo)")
        dubbio = True
    if t.endswith("*"):
        t = t.rstrip("*").strip()
        note.append("con * nel catalogo: vedi tavole di lavorazione")
        dubbio = True
    t = t.replace("x", "*").replace("×", "*")
    usa_telaio = bool(re.search(r"\b(LT|HT)\b|(?<=[\d)])(LT|HT)\b", t))
    if usa_telaio:
        a = aletta or 0
        t = re.sub(r"LT", f"(L+{2 * a:g})" if a else "L", t)
        t = re.sub(r"HT", f"(H+{2 * a:g})" if a else "H", t)
    base = {"L": 1000.0, "H": 1500.0, "N": 1, "NA": 0, "NAR": 1, "NR": 0}
    if fo.valida(t, set(base)):
        return None, note + [f"formula del catalogo non letta: {testo}"], True
    return _semplifica(t), note, dubbio


def _semplifica(t: str) -> str:
    """Formula lineare in L e H scritta corta: (L+44)/2-7,7 -> L/2+14,3. Se non e' lineare resta com'e'."""
    def f(l, h):
        return fo.calcola(t, {"L": l, "H": h, "N": 1, "NA": 0, "NAR": 1, "NR": 0})
    try:
        k = f(0, 0)
        cl, ch = f(1, 0) - k, f(0, 1) - k
        if abs(f(2, 3) - (k + 2 * cl + 3 * ch)) > 1e-6 or abs(f(7, 5) - (k + 7 * cl + 5 * ch)) > 1e-6:
            return t
    except fo.ErroreFormula:
        return t

    def termine(c, var):
        if abs(c) < 1e-9:
            return ""
        segno = "-" if c < 0 else "+"
        c = abs(c)
        if abs(c - 1) < 1e-9:
            corpo = var
        elif abs(1 / c - round(1 / c)) < 1e-9:
            corpo = f"{var}/{round(1 / c)}"
        else:
            corpo = f"{_num(c)}{var}"
        return segno + corpo
    s = termine(cl, "L") + termine(ch, "H")
    if abs(k) > 1e-9 or not s:
        s += ("-" if k < 0 else "+") + _num(abs(k))
    return s.lstrip("+")


def _num(x: float) -> str:
    return f"{round(x, 2):g}".replace(".", ",")


def _gruppo(desc: str) -> tuple[str, str | None]:
    d = desc.lower()
    direzione = "V" if "montante" in d else "O" if re.search(r"travers|soglia|grond|rompigoccia|copricava|zoccolo", d) \
        else None
    if "fermavetr" in d:
        return "fermavetro", direzione
    if "riporto" in d:
        return "riporto", direzione
    if "zoccolo" in d:
        return "zoccolo", direzione
    if "telaio" in d or re.search(r"soglia|grond|copricava", d):
        return "telaio", direzione
    if "anta" in d:
        return "anta", direzione
    if "travers" in d:
        return "traverso", direzione
    return "altro", direzione


def _prodotto(titolo: str) -> tuple[str, int]:
    t = titolo.upper()
    m = re.search(r"(\d+)\s*ANT[AE]", t)
    n = int(m.group(1)) if m else 1
    if re.search(r"PORTA\s*FINESTRA|PORTAFINESTRA", t):
        return "portafinestra", n
    for k, v in (("SCORREVOLE", "scorrevole"), ("ALZANTE", "scorrevole"), ("PERSIANA", "persiana"),
                 ("PORTA", "porta"), ("FINESTRA", "finestra")):
        if k in t:
            return v, n
    return "altro", n


_PAROLE_COLONNA = [("codice", r"\bCOD(?:ICE|E)?\b"), ("descrizione", r"\bDESCRI\w*"),
                   ("quota", r"\bQUOTE?\s+DI\s+TAGLIO|\bMISURA\s+DI\s+TAGLIO|\bCUTTING\s+SIZE"),
                   ("pezzi", r"\bN\W{0,2}\s*PZ\.?|\bPZ\.|\bQ\.?\s*T[AÀ]\.?|\bQUANTIT\w*|\bPART\.")]


def _colonne(cella, parole=None) -> list[tuple[float, float, str]]:
    """Le colonne in una cella della testata: anche piu' di una se sono attaccate ("QUOTE DI TAGLIO N° PZ.")."""
    trovate = []
    for tipo, schema in parole or _PAROLE_COLONNA:
        for m in re.finditer(schema, cella.testo, re.I):
            trovate.append((m.start(), m.end(), tipo))
    trovate.sort()
    out, n = [], max(len(cella.testo), 1)
    larghezza = cella.u1 - cella.u0
    for a, z, tipo in trovate:
        out.append((cella.u0 + larghezza * a / n, cella.u0 + larghezza * z / n, tipo))
    return out


def _testata(righe: list):
    """La riga di testata della distinta e le sue colonne (con la riga in inglese sotto, se c'e')."""
    for i, r in enumerate(righe):
        col = [x for c in r.celle for x in _colonne(c)]
        tipi = [t for _, _, t in col]
        if "codice" in tipi and "quota" in tipi and ("pezzi" in tipi or i + 1 < len(righe)):
            sotto = next((x for x in righe[i + 1:i + 3] if x.ruotata == r.ruotata
                          and 0 < x.v - r.v < 3 * r.celle[0].h), None)
            if sotto is not None:
                col += [x for c in sotto.celle for x in _colonne(c)]
            col.sort()
            unite = []
            for x in col:                  # stessa colonna in italiano e in inglese: una sola
                if unite and unite[-1][2] == x[2] and x[0] - unite[-1][1] < 25:
                    unite[-1] = (min(unite[-1][0], x[0]), max(unite[-1][1], x[1]), x[2])
                else:
                    unite.append(x)
            if "pezzi" in [t for _, _, t in unite]:
                return r, (sotto.v if sotto is not None else r.v), unite
    return None, None, None


def leggi_distinta(righe: list, n: int) -> dict | None:
    """La tabella di una pagina: titolo, profili, accessori, vetri e note, come li scrive il catalogo."""
    testa, v_testa, colonne = _testata(righe)
    if testa is None:
        return None
    # due gruppi: profili (codice..pezzi con la quota) e accessori (dal secondo "codice")
    cod_idx = [i for i, (_, _, t) in enumerate(colonne) if t == "codice"]
    nomi = [("p_" if len(cod_idx) < 2 or i < cod_idx[1] else "a_") + t for i, (_, _, t) in enumerate(colonne)]
    confini = [-1e9] + [(colonne[i][1] + colonne[i + 1][0]) / 2 for i in range(len(colonne) - 1)] + [1e9]
    u_inizio = colonne[0][0] - 25
    alt = testa.celle[0].h
    stesse = [r for r in righe if r.ruotata == testa.ruotata and r.v > v_testa + 0.5 * alt]

    def colonna(c):
        punto = c.uc if c.u1 - c.u0 < 45 else c.u0 + 2
        if c.u0 < u_inizio and punto < colonne[0][0] - 10:
            # a sinistra della tabella: solo un codice lungo che sborda (SL2204+SL3688+SL18046x ...)
            if not (c.u1 > colonne[0][1] and CODICE.match(c.testo.split()[0])):
                return None
            return nomi[0]
        if c.u0 > colonne[-1][1] + 40:    # oltre l'ultima colonna: scritte dei disegni
            return None
        for i in range(len(colonne)):
            if confini[i] <= punto < confini[i + 1]:
                return nomi[i]
        return None

    profili, accessori, orfani_p, orfani_a, alternative, note = [], [], [], [], [], []
    orfane_q = []
    esclusa = False
    ultima_v = v_testa
    for r in stesse:
        if r.v - ultima_v > 6 * alt and (profili or accessori):
            break                          # fine della tabella: dopo vengono i disegni
        riga_p, riga_a, grigia = {}, {}, False
        for c in r.celle:
            k = colonna(c)
            if k is None:
                continue
            (riga_p if k.startswith("p_") else riga_a).setdefault(k[2:], []).append(c)
            grigia = grigia or (c.grigio and k.startswith("p_"))
        testo_riga = r.testo.upper()
        if "ESCLUS" in testo_riga and "FERRAMENTA" in testo_riga:
            esclusa = True
        if re.match(r"^(N\.?\s?B\.?|GIOCO|NOTA)", r.testo.strip(), re.I) and len(note) < 4:
            note.append(r.testo.strip())
        if re.fullmatch(r"(?i)\s*(code|description|cutting size|part\.?)(\s+(code|description|cutting size|part\.?))*",
                        " ".join(c.testo for c in r.celle)):
            continue
        usata = False
        cc = riga_p.get("codice") or []
        if cc:
            testo = " ".join(c.testo for c in cc + (riga_p.get("descrizione") or []))
            cod, desc = _codice_e_resto(testo)
            if cod:
                quota = " ".join(c.testo for c in riga_p.get("quota") or []) or None
                if quota is None:
                    desc, quota = _separa_quota(desc)
                pz = " ".join(c.testo for c in riga_p.get("pezzi") or []) or None
                if quota and not pz:               # "HT-60 sp12,5* (=HAC) 1": i pezzi attaccati alla quota
                    m = re.match(r"^(.*\S)\s+(\d{1,2})$", quota)
                    if m and re.search(r"[LH]", m.group(1)):
                        quota, pz = m.group(1), m.group(2)
                if quota and not re.search(r"(?<![A-Za-z])[LH]T?(?![A-Za-z])", quota) and not NUMERO.match(quota):
                    quota = None                   # al posto della quota c'e' il codice di un disegno
                if (desc and not CODICE.match(desc.split()[0])) or quota or pz:
                    # un codice da solo (o due codici) e' l'etichetta di un disegno
                    voce = {"codice": cod, "descrizione": desc, "quota": quota, "pezzi": pz, "v": r.v,
                            "grigia": grigia, "extra": []}
                    (alternative if grigia else profili).append(voce)
                    usata = True
        if not usata and riga_p.get("quota") and not cc:
            q = " ".join(c.testo for c in riga_p["quota"])
            if re.search(r"\b[LH]T?\b|^[LH]T?[-+/*]", q):
                pz = " ".join(c.testo for c in riga_p.get("pezzi") or []) or None
                orfane_q.append((r.v, q, pz, grigia))
        if not usata and riga_p.get("pezzi") and not riga_p.get("quota"):
            for c in riga_p["pezzi"]:
                if NUMERO.match(c.testo):
                    orfani_p.append((r.v, c.testo, grigia))
        ca = riga_a.get("codice") or []
        if ca:
            testo = " ".join(c.testo for c in ca + (riga_a.get("descrizione") or []))
            cod, desc = _codice_e_resto(testo)
            q = " ".join(c.testo for c in riga_a.get("pezzi") or []) or None
            if cod and (desc or q):
                accessori.append({"codice": cod, "descrizione": desc, "quantita": q, "v": r.v})
            elif q and not re.search(r"[A-Za-z]{4}", testo):
                orfani_a.append((r.v, q))
            elif accessori and not q and testo and accessori[-1]["quantita"] and \
                    re.search(r"[a-z]", accessori[-1]["quantita"]) and r.v - accessori[-1]["v"] < 2 * alt:
                accessori[-1]["quantita"] += " " + testo           # "tagliare insieme" / "all'anta"
        elif riga_a.get("pezzi"):
            for c in riga_a["pezzi"]:
                if accessori and re.search(r"[a-z]", accessori[-1]["quantita"] or "") and \
                        r.v - accessori[-1]["v"] < 2 * alt:
                    accessori[-1]["quantita"] += " " + c.testo
                else:
                    orfani_a.append((r.v, c.testo))
        ultima_v = r.v
    if not profili and not accessori:
        return None
    # pezzi scritti su piu' righe (es. due simboli di taglio diversi per i due montanti): vanno alla riga vicina
    passo = _passo([p["v"] for p in profili], 2 * alt)
    for v, q, pz, grigia in orfane_q:      # quota (e pezzi) andati a capo, su una riga loro
        gruppo = alternative if grigia else profili
        p = _vicino(v, [p for p in gruppo if not p["quota"]], massimo=1.2 * passo)
        if p is not None:
            p["quota"] = q
            if pz and not p["pezzi"]:
                p["pezzi"] = pz
    for v, t, grigia in orfani_p:
        gruppo = alternative if grigia else profili
        senza = [p for p in gruppo if not p["pezzi"] or p["extra"]]
        p = _vicino(v, senza, massimo=1.2 * passo) or _vicino(v, gruppo, massimo=1.2 * passo)
        if p is not None:
            p["extra"].append(t)
    for p in profili + alternative:
        valori = ([p["pezzi"]] if p["pezzi"] else []) + p["extra"]
        if valori and all(NUMERO.match(x) for x in valori):
            p["pezzi"] = _num(sum(fo.numero(x) for x in valori))
    for v, t in orfani_a:
        senza = [a for a in accessori if not a["quantita"]]
        a = _vicino(v, senza, massimo=1.2 * passo)
        if a is not None:
            a["quantita"] = t
    # vetri: "LARGHEZZA VETRO  LT-126" e "ALTEZZA VETRO  HT-126", con i pezzi in mezzo
    larghezze, altezze, numeri = [], [], []
    for r in righe:
        if r.ruotata != testa.ruotata:
            continue
        for i, c in enumerate(r.celle):
            m = re.match(r"^(LARGHEZZA|ALTEZZA)\s+VETRO\b\s*(.*)$", c.testo, re.I)
            if m:
                f = m.group(2).strip() or (r.celle[i + 1].testo if i + 1 < len(r.celle) else "")
                (larghezze if m.group(1).upper() == "LARGHEZZA" else altezze).append({"v": r.v, "u": c.u1, "f": f})
            elif re.fullmatch(r"\d{1,2}", c.testo):
                numeri.append((r.v, c.u0, c.testo))
    vetri = []
    for lg, hg in zip(larghezze, altezze):
        pz = next((t for v, u, t in numeri if min(lg["v"], hg["v"]) - alt <= v <= max(lg["v"], hg["v"]) + alt
                   and u > lg["u"] and u < u_inizio), None)
        vetri.append({"larghezza": lg["f"], "altezza": hg["f"], "pezzi": pz})
    titolo = None
    for r in sorted(righe, key=lambda r: (r.ruotata != testa.ruotata, r.v)):
        for c in r.celle:
            if TITOLO.match(c.testo.strip()) and len(c.testo) <= 60:
                titolo = c.testo.strip()
                break
        if titolo:
            break
    intestazione = " ".join(c.testo for r in righe for c in r.celle if re.match(r"^LINEA\b", c.testo))
    return {"pagina": n, "titolo": titolo, "profili": profili, "accessori": accessori, "vetri": vetri,
            "alternative": alternative, "ferramenta_esclusa": esclusa, "note": note, "intestazione": intestazione}


# ------------------------------------------------------------------ dati del catalogo

def _parametri_serie(testi: list[str]) -> dict:
    tutto = "\n".join(testi)
    out: dict = {"materiale": "alluminio" if re.search(r"allumini", tutto, re.I) else None}
    out["aletta_mm"] = None
    for schema in (r"aletta\s+di\s+battuta[^.]{0,40}?(\d+(?:[.,]\d+)?)\s*mm",
                   r"aletta[^.\n]{0,40}?(?:muro|muratura)[^.\n]{0,20}?(\d+(?:[.,]\d+)?)\s*mm",
                   r"aletta\s+(?:del\s+telaio\s+)?(?:da|di)\s+(\d+(?:[.,]\d+)?)\s*mm"):
        m = re.search(schema, tutto, re.I)
        if m and 5 <= (fo.numero(m.group(1)) or 0) <= 60:
            out["aletta_mm"] = fo.numero(m.group(1))
            break
    uf = [fo.numero(x) for x in re.findall(r"TRASMITTANZA[^\n]{0,80}?(\d[.,]\d{1,2})\s*W\s*/\s*m", tutto, re.I)]
    uf += [fo.numero(x) for x in re.findall(r"(\d[.,]\d{1,2})\s*W\s*/\s*m\S*\s+[^\n]{0,30}TRASMITTANZA", tutto, re.I)]
    uf += [fo.numero(x) for x in re.findall(r"\bUf\s*[=:]?\s*(\d[.,]\d{1,2})\s*W", tutto)]
    uf = [x for x in uf if x and 0.5 <= x <= 7]
    out["uf"] = max(uf) if uf else None
    m = re.search(r"barr[ae][^.\n]{0,120}?(?:mm\.?\s*(\d{4})|(\d{4})\s*mm|(\d[.,]\d{1,2})\s*m\b)", tutto, re.I)
    if m:
        out["barra_m"] = (fo.numero(m.group(1) or m.group(2)) / 1000) if (m.group(1) or m.group(2)) \
            else fo.numero(m.group(3))
    return out


def _variante_da(etichetta: str) -> tuple[str | None, str | None]:
    e = etichetta.lower()
    if "scomparsa" in e:
        return "nastro", "anta a scomparsa"
    if "perimetral" in e or "nastro" in e or "pista" in e:
        return "nastro", "ferramenta perimetrale"
    if "camera europea" in e:
        return "camera_europea", "camera europea"
    return None, None


def _risolvi_codice(cod: str, noti: dict, visti=()) -> tuple[str, str | None]:
    """Codice della distinta come in elenco ('20520' scritto senza lo zero davanti a '020520')."""
    if cod in noti:
        return cod, None
    simili = sorted({k for k in [*noti, *visti] if k != cod and k.lstrip("0") == cod.lstrip("0")
                     and len(k) > len(cod)})
    if len(simili) == 1:
        return simili[0], f"nel catalogo è scritto {cod}"
    return cod, None


def _famiglia(cod: str, noti: dict) -> list[str] | None:
    m = FAMIGLIA.match(cod)
    if not m:
        return None
    pre, x = m.group(1), m.group(2)
    return sorted(k for k in noti if k.startswith(pre) and len(k) == len(pre) + len(x) and k != cod) or []


def leggi(testi: list[str], info: dict, pdf: Path | str | None = None) -> dict | None:
    if pdf is None or not info:
        return None
    pag = info.get("pagine") or {}
    numeri = set(pag.get("distinte", [])) | set(pag.get("profili", [])) | set(pag.get("accessori", []))
    righe = im.leggi(pdf, numeri)
    profili = leggi_elenco_profili({n: righe[n] for n in pag.get("profili", []) if n in righe})
    accessori = leggi_elenco_accessori({n: righe[n] for n in pag.get("accessori", []) if n in righe})
    distinte = [d for n in pag.get("distinte", []) if n in righe and (d := leggi_distinta(righe[n], n))]
    if not distinte and not profili:
        return None
    noti = {**accessori, **profili}
    visti = {a["codice"] for d in distinte for a in d["accessori"]}
    par = _parametri_serie(testi)
    aletta = par.get("aletta_mm")
    nome = info.get("nome") or "Catalogo"
    avvisi: list[str] = []
    usa_telaio = any(re.search(r"\b(LT|HT)\b", (p["quota"] or "")) for d in distinte for p in d["profili"])
    if usa_telaio and not aletta:
        avvisi.append("Aletta del telaio non scritta nel catalogo: LT e HT sono stati presi uguali alle misure "
                      "L e H. Scrivi l'aletta nei parametri della serie e ricarica il PDF.")

    articoli: dict[str, dict] = {}
    for cod, p in profili.items():
        articoli[cod] = {"codice": cod, "descrizione": p["descrizione"] or cod, "famiglia": "profilo", "um": "barre",
                         "kg_m": p["kg_m"]}
    for cod, a in accessori.items():
        if cod in articoli:
            continue
        guarn = a["um"] == "m" or re.search(r"guarnizion|spazzolin|tondino|cordolo", a["descrizione"], re.I) \
            and not re.search(r"angol|tappo|kit", a["descrizione"], re.I)
        articoli[cod] = {"codice": cod, "descrizione": a["descrizione"] or cod,
                         "famiglia": "guarnizione" if guarn else "accessorio", "um": "m" if guarn else "pz"}

    varianti: dict[tuple, dict] = {}
    schemi, nomi, descritti = [], set(), set()
    for d in distinte:
        righe_s, note_s = [], list(d["note"])
        da_kit = d["ferramenta_esclusa"]
        # che variante della serie e': dall'intestazione della pagina o dalla descrizione del profilo d'anta
        ferr, etichetta = _variante_da(d["intestazione"])
        if ferr is None:
            for p in d["profili"]:
                if "anta" in p["descrizione"].lower():
                    for c in p["codice"].split("+"):
                        ferr, etichetta = _variante_da((profili.get(c) or {}).get("descrizione", ""))
                        if ferr:
                            break
                if ferr:
                    break
        titolo = d["titolo"] or f"Distinta pagina {d['pagina']}"
        nome_s = titolo[:1].upper() + titolo[1:].lower()
        nome_s = re.sub(r"\bporta finestra\b", "Portafinestra", nome_s, flags=re.I)
        if etichetta:
            nome_s += f" ({etichetta})"
        if nome_s in nomi:
            nome_s += f" pag. {d['pagina']}"
        nomi.add(nome_s)
        prodotto, n_ante = _prodotto(titolo)
        for p in d["profili"]:
            formula, note, dubbio = converti_formula(p["quota"], aletta)
            pezzi = p["pezzi"]
            if not pezzi or fo.valida(pezzi, {"N", "NA", "NAR", "NR", "L", "H"}):
                note.append(f"pezzi non letti ({pezzi or 'vuoto'})")
                pezzi, dubbio = "1", True
            gruppo, direzione = _gruppo(p["descrizione"])
            if formula and direzione and p["quota"]:
                usa = set(re.findall(r"(?<![A-Za-z])([LH])T?(?![A-Za-z])", p["quota"]))
                atteso, altro = ("H", "L") if direzione == "V" else ("L", "H")
                if usa == {altro}:             # montante con LT (o traverso con HT): quasi sempre un refuso
                    note.append(f"il catalogo scrive {p['quota']} per un "
                                f"{'montante' if direzione == 'V' else 'traverso'}: di solito è {atteso}T, controlla")
                    dubbio = True
            nota_formula = f"Catalogo: {p['quota']}" if p["quota"] and formula != (p["quota"] or "").strip() else None
            componenti = p["codice"].split("+")
            for i, c0 in enumerate(componenti):
                riga = {"tipo": "profilo", "gruppo": gruppo, "direzione": direzione,
                        "descrizione": p["descrizione"] if i == 0 else f"{p['descrizione']} ({c0})",
                        "pezzi": pezzi, "misura": formula, "angolo": 45 if gruppo in ("telaio", "anta", "fermavetro")
                        else 90}
                nn = list(note)
                if nota_formula:
                    nn.insert(0, nota_formula)
                fam = _famiglia(c0, noti)
                if fam is not None and gruppo == "fermavetro":
                    riga["variante"] = "fermavetro"
                    for x in fam:
                        varianti.setdefault(("fermavetro", x), {"tipo": "fermavetro", "codice": x,
                                                                "da_verificare": True,
                                                                "nota": "spessore del vetro non scritto nel catalogo"})
                    if not fam:
                        nn.append(f"nessun {c0} nell'elenco profili")
                        dubbio = True
                elif fam is not None:
                    riga["codice"] = None
                    nn.append(f"codice da scegliere: {c0}" + (f" ({', '.join(fam)})" if fam else ""))
                    riga["da_verificare"] = True
                else:
                    cod, nota_cod = _risolvi_codice(c0, noti)
                    riga["codice"] = cod
                    if nota_cod:
                        nn.append(nota_cod)
                    articoli.setdefault(cod, {"codice": cod, "descrizione": p["descrizione"], "famiglia": "profilo",
                                              "um": "barre", "kg_m": None})
                if len(componenti) > 1 and i == 0:
                    nn.append("anta fatta di " + " + ".join(componenti) + ", tagliati insieme")
                if dubbio:
                    riga["da_verificare"] = True
                if nn:
                    riga["nota"] = "; ".join(nn)
                if formula is None:
                    riga["misura"] = None
                righe_s.append(riga)
        for v in d["vetri"]:
            fl, n1, d1 = converti_formula(v["larghezza"], aletta)
            fh, n2, d2 = converti_formula(v["altezza"], aletta)
            pz = v["pezzi"] or str(max(1, n_ante))
            riga = {"tipo": "vetro", "gruppo": "altro", "descrizione": "Vetro", "pezzi": pz, "misura": fl,
                    "misura2": fh}
            nn = [f"Catalogo: {v['larghezza']} x {v['altezza']}"] + n1 + n2
            if not v["pezzi"]:
                nn.append("pezzi non scritti: uno per anta")
            if d1 or d2 or not v["pezzi"] or fl is None or fh is None:
                riga["da_verificare"] = True
            riga["nota"] = "; ".join(nn)
            righe_s.append(riga)
        codici_profili = {c for p in d["profili"] for c in p["codice"].split("+")}
        for a in d["accessori"]:
            q = (a["quantita"] or "").strip()
            fam = _famiglia(a["codice"], noti)
            cod, nota_cod = (a["codice"], None) if fam is not None else _risolvi_codice(a["codice"], noti, visti)
            nn = [nota_cod] if nota_cod else []
            usa_misure = bool(re.search(r"[LH]", q))
            q_formula = q.replace("x", "*")
            dubbio = False
            if not q or q == "*":
                nn.append("quantità nel catalogo: " + (q or "non scritta") + " (vedi tavole di lavorazione)")
                q_formula, dubbio, usa_misure = "1", True, False
            elif fo.valida(q_formula, {"L", "H", "N", "NA", "NAR", "NR"}):
                if cod in codici_profili or (fam is not None and any(c.startswith(FAMIGLIA.match(cod).group(1))
                                                                     for c in codici_profili)):
                    note_s.append(f"{cod} {a['descrizione']}: {q}")
                    continue
                nn.append(f"quantità nel catalogo: «{q}»")
                q_formula, dubbio, usa_misure = "1", True, False
            art = articoli.get(cod) or {}
            guarn = usa_misure and (art.get("famiglia") == "guarnizione" or art.get("um") == "m" or re.search(
                r"guarnizion|spazzolin|tondino|cordolo|nastro", a["descrizione"], re.I))
            if not guarn and usa_misure:      # pezzi che crescono con le misure (es. 8+(2L+2H/800))
                prova = fo.calcola(q_formula, {"L": 1000, "H": 1500, "N": 1, "NA": 0, "NAR": 1, "NR": 0})
                if prova > 200:
                    corretta = re.sub(r"\(([^()]*[+\-][^()]*?)/(\d+)\)", r"((\1)/\2)", q_formula)
                    if corretta != q_formula and not fo.valida(corretta, {"L", "H"}):
                        nn.append(f"nel catalogo: {q}, letto come {corretta}")
                        q_formula = corretta
                    dubbio = True
            if a["descrizione"] and cod in accessori and cod not in profili and cod not in descritti:
                articoli[cod]["descrizione"] = a["descrizione"]    # in distinta la descrizione e' piu' pulita
                descritti.add(cod)
            riga = {"tipo": "guarnizione" if guarn else "accessorio", "gruppo": "altro",
                    "descrizione": a["descrizione"] or (noti.get(cod) or {}).get("descrizione") or cod}
            if guarn:
                riga.update({"pezzi": "1", "misura": q_formula})
            else:
                riga["pezzi"] = q_formula
            if fam is not None:
                if guarn and re.search(r"vetro", a["descrizione"], re.I) and re.search(r"intern", a["descrizione"], re.I):
                    riga["variante"] = "guarnizione_vetro"
                    for x in fam:
                        varianti.setdefault(("guarnizione_vetro", x), {
                            "tipo": "guarnizione_vetro", "codice": x, "da_verificare": True,
                            "nota": "spessore del vetro non scritto nel catalogo"})
                else:
                    nn.append(f"codice da scegliere: {cod}" + (f" ({', '.join(fam)})" if fam else ""))
                    dubbio = True
            else:
                riga["codice"] = cod
                if cod not in articoli:
                    articoli[cod] = {"codice": cod, "descrizione": a["descrizione"] or cod,
                                     "famiglia": "guarnizione" if guarn else "accessorio", "um": "m" if guarn else "pz"}
            if dubbio:
                riga["da_verificare"] = True
            if nn:
                riga["nota"] = "; ".join(nn)
            righe_s.append(riga)
        if da_kit and n_ante:
            for apertura, conta, nome_k in (("anta_ribalta", "NAR", "Ferramenta anta-ribalta"),
                                            ("anta", "NA", "Ferramenta anta a battente"),
                                            ("ribalta", "NR", "Ferramenta a ribalta")):
                righe_s.append({"tipo": "kit", "gruppo": "altro", "descrizione": nome_k, "variante": apertura,
                                "pezzi": conta})
        for p in d["alternative"]:
            note_s.append(f"in alternativa (in grigio nel catalogo): {p['codice']} {p['descrizione']} "
                          f"{p['quota'] or ''} x{p['pezzi'] or '?'}".strip())
        schema = {"nome": nome_s[:80], "prodotto": prodotto, "n_ante": n_ante, "apertura": "interna",
                  "ferramenta": ferr, "pagina": str(d["pagina"]), "righe": righe_s,
                  "variabili": {"Hm": {"descrizione": "Altezza della maniglia dal basso dell'anta",
                                       "predefinito": 400}} if da_kit else {}}
        if note_s:
            schema["note"] = " · ".join(note_s)[:900]
        schemi.append(schema)

    if varianti and any(v["tipo"] == "fermavetro" for v in varianti.values()):
        avvisi.append("Fermavetri e guarnizioni del vetro: il catalogo non dice per quale spessore di vetro vanno. "
                      "Scegli il fermavetro nel serramento, oppure scrivi gli spessori nella serie.")
    note_cat = [f"Letto in automatico dal PDF «{info.get('nome_file') or 'catalogo'}» "
                f"({len(schemi)} distinte, {len(profili)} profili, {len(accessori)} accessori)."]
    if usa_telaio:
        note_cat.append(f"Le quote del catalogo usano LT e HT (misure del telaio): qui LT = L + {2 * (aletta or 0):g} "
                        f"e HT = H + {2 * (aletta or 0):g}, con L e H di luce e l'aletta di {aletta or 0:g} mm.")
    note_cat.append("Le righe con ⚠ sono da controllare sul catalogo.")
    serie = {"nome": nome, **{k: v for k, v in par.items() if v is not None},
             "tolleranza_anta_h": 0, "tolleranza_anta_l_mono": 0, "tolleranza_anta_l_multi": 0,
             "angoli_stampati": 1, "extra_fermavetro_45": 0, "note": " ".join(note_cat),
             "varianti": list(varianti.values()), "schemi": schemi}
    if not schemi:
        serie = None
    return {"nome": nome, "marca": info.get("marca"), "anno": info.get("anno"), "versione": info.get("edizione"),
            "tipo": "sistema", "note": " ".join(note_cat), "articoli": list(articoli.values()),
            "serie": [serie] if serie else [], "avvisi": avvisi}
