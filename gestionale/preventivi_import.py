"""Lettura di preventivi gia' fatti (PDF scritti con Word o simili) per caricarli nel gestionale.

I preventivi scritti a mano non hanno una struttura fissa: si legge la tabella "DETTAGLI | IMPORTO"
usando la posizione delle parole nella pagina.
- Le righe di descrizione vicine formano una voce; uno spazio verticale piu' ampio separa le voci.
- L'importo a destra (es. "€1.800 +iva cad 2", "650€ + iva") va alla voce che ha accanto.
- Un titolo senza importo seguito da voci (es. "Riparazioni") diventa il prefisso delle voci.
- Tempi di consegna, pagamento, validita' e il resto senza importo vanno nelle condizioni.
Tutto finisce in un'anteprima modificabile: niente si salva senza conferma.
"""
from __future__ import annotations

import io
import re
from datetime import date
from pathlib import Path

_IMPORTO = re.compile(r"(?:€\s*(?P<a>\d[\d.]*(?:,\d+)?)|(?P<b>\d[\d.]*(?:,\d+)?)\s*€)")
_CAD = re.compile(r"\b(?:cad|pz|n\.?)\s*(\d+(?:,\d+)?)\b", re.I)
_CONDIZIONI = re.compile(r"^(tempi?|in caso|il preventiv|pagamento|anticipo|saldo|acconto|validit|"
                         r"consegna|garanzia|escluso|esclus|iva )", re.I)
_FINE = re.compile(r"^(In caso di modifiche|Pagamento\b|Il preventivo ha validit)", re.I)


def _euro(testo: str) -> float | None:
    m = _IMPORTO.search(testo)
    if not m:
        return None
    v = (m["a"] or m["b"]).replace(".", "").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def _righe_pagina(pagina) -> list[dict]:
    """Righe di testo con posizione: [{top, sx (testo a sinistra), dx (colonna importo)}]."""
    parole = pagina.extract_words(keep_blank_chars=False)
    col = next((w["x0"] for w in parole if w["text"].upper() == "IMPORTO"), None)
    righe: dict[int, dict] = {}
    for w in sorted(parole, key=lambda w: (round(w["top"]), w["x0"])):
        top = round(w["top"])
        chiave = next((k for k in righe if abs(k - top) <= 1), top)
        r = righe.setdefault(chiave, {"top": top, "sx": [], "dx": []})
        (r["dx"] if col is not None and w["x0"] >= col - 12 else r["sx"]).append(w["text"])
    out = []
    for _, r in sorted(righe.items()):
        sx, dx = " ".join(r["sx"]), " ".join(r["dx"])
        if dx and not re.search(r"[€\d]", dx):     # testo lungo che arriva sotto la colonna importo
            sx, dx = f"{sx} {dx}".strip(), ""
        out.append({"top": r["top"], "sx": sx, "dx": dx})
    return out


def leggi_testo(pagine_righe: list[list[dict]], nome_file: str = "") -> dict:
    out = {"cliente": "", "oggetto": "", "data": "", "voci": [], "condizioni": [], "avvisi": []}
    nome = Path(nome_file).stem
    m = re.match(r"(?i)preventivo\s+(?:per\s+)?(.*)$", nome)
    resto = (m.group(1) if m else nome).strip()
    parti = resto.split()
    out["cliente"] = parti[0].capitalize() if parti else ""
    out["oggetto"] = " ".join(parti[1:]).strip()

    # la zona delle voci: dopo l'intestazione DETTAGLI/IMPORTO
    righe, dentro = [], False
    for pr in pagine_righe:
        for r in pr:
            if re.match(r"(?i)^DETTAGLI\b", r["sx"]) or r["dx"].upper().startswith("IMPORTO"):
                dentro = True
                continue
            if dentro and (r["sx"] or r["dx"]):
                righe.append(r)
    if not righe:
        out["avvisi"].append("Non trovo la tabella DETTAGLI / IMPORTO: aggiungi le voci a mano.")
        return out

    # le righe con solo l'importo si attaccano alla riga di descrizione piu' vicina
    testo = [r for r in righe if r["sx"]]
    for r in righe:
        if r["dx"] and not r["sx"] and testo:
            vicina = min(testo, key=lambda t: abs(t["top"] - r["top"]))
            vicina["dx"] = (vicina["dx"] + " " + r["dx"]).strip()

    # blocchi: uno spazio verticale piu' ampio del normale separa le voci
    salti = sorted(b["top"] - a["top"] for a, b in zip(testo, testo[1:]) if b["top"] > a["top"])
    normale = salti[len(salti) // 4] if salti else 15
    blocchi, cur = [], []
    for i, r in enumerate(testo):
        if cur and (r["top"] - testo[i - 1]["top"] > normale * 1.45 or _FINE.match(r["sx"])
                    or (_CONDIZIONI.match(r["sx"]) and not _CONDIZIONI.match(cur[0]["sx"]))):
            blocchi.append(cur)
            cur = []
        cur.append(r)
    if cur:
        blocchi.append(cur)

    titolo = ""
    for i, b in enumerate(blocchi):
        # una parola da sola in testa, senza importo (es. "Riparazioni"), e' il titolo delle voci che seguono
        if len(b) > 1 and not b[0]["dx"] and len(b[0]["sx"].split()) == 1 and len(b[0]["sx"]) <= 25 \
                and any(r["dx"] for r in b[1:]):
            titolo = b[0]["sx"].rstrip(":")
            b = b[1:]
        descr = " ".join(r["sx"] for r in b).strip()
        imp_txt = " ".join(r["dx"] for r in b if r["dx"]).strip()
        prezzo = _euro(imp_txt) if imp_txt else None
        if prezzo is None:
            prossimo_con_prezzo = i + 1 < len(blocchi) and any(r["dx"] for r in blocchi[i + 1])
            if len(b) == 1 and len(descr) <= 40 and prossimo_con_prezzo and not _CONDIZIONI.match(descr):
                titolo = descr.rstrip(":")       # es. "Riparazioni"
            elif descr:
                out["condizioni"].append("\n".join(r["sx"] for r in b))
                titolo = ""
            continue
        q = _CAD.search(imp_txt)
        quantita = float(q.group(1).replace(",", ".")) if q else 1.0
        out["voci"].append({"descrizione": (f"{titolo}: " if titolo else "") + descr, "quantita": quantita,
                            "prezzo": prezzo, "importo_testo": imp_txt,
                            "iva_esclusa": "iva" in imp_txt.lower()})
    if not out["voci"]:
        out["avvisi"].append("Nessun importo trovato: aggiungi le voci a mano.")
    return out


def leggi_pdf(nome_file: str, dati: bytes) -> dict:
    import pdfplumber
    with pdfplumber.open(io.BytesIO(dati)) as pdf:
        pagine = [_righe_pagina(p) for p in pdf.pages]
        creato = (pdf.metadata or {}).get("CreationDate") or ""
    if not any(pagine):
        raise ValueError("Il PDF non contiene testo (forse è una scansione).")
    out = leggi_testo(pagine, nome_file)
    if m := re.match(r"D:(\d{4})(\d{2})(\d{2})", str(creato)):
        out["data"] = f"{m[1]}-{m[2]}-{m[3]}"
    out["data"] = out["data"] or date.today().isoformat()
    out["file"] = nome_file
    return out


def salva(conn, letto: dict, *, numero: str | None = None, stato: str = "inviato",
          aliquota_id: int | None = None) -> int:
    from . import preventivi as pv
    nome = (letto.get("cliente") or "").strip()
    if nome and not conn.execute("SELECT 1 FROM clienti WHERE LOWER(TRIM(nome)) = LOWER(?)", (nome,)).fetchone():
        conn.execute("INSERT INTO clienti (nome) VALUES (?)", (nome,))      # cosi' lo ritrovi in Clienti
    pid = pv.crea(conn, numero=numero, cliente=letto.get("cliente") or None, oggetto=letto.get("oggetto") or None,
                  data=letto.get("data") or None, condizioni="\n".join(letto.get("condizioni") or []) or None,
                  aliquota_id=aliquota_id)
    for v in letto.get("voci") or []:
        pv.aggiungi_riga(conn, pid, tipo="materiale", descrizione=v["descrizione"], quantita=v["quantita"],
                         um="pz", prezzo_unitario=v["prezzo"], commit=False)
    note = f"Caricato da {letto['file']}" if letto.get("file") else None
    conn.execute("UPDATE preventivi SET stato = ?, note = COALESCE(note, ?) WHERE id = ?",
                 (stato if stato in dict(pv.STATI) else "bozza", note, pid))
    conn.commit()
    return pid
