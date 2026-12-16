"""Fatture di acquisto e di vendita.

Formati letti:
- XML FatturaPA (.xml), il formato ufficiale dello SdI;
- XML firmato (.xml.p7m), anche in base64;
- PDF "copia analogica" della fattura elettronica (layout dell'Agenzia delle Entrate
  e dei programmi che lo imitano). Da un PDF diverso si leggono i dati che si trovano,
  il resto si completa nell'anteprima;
- ZIP con piu' fatture dentro.

Una fattura importata:
- va nell'archivio fatture con righe, IVA e scadenze;
- crea nel Bilancio un'uscita da pagare (acquisto) o un'entrata da incassare (vendita)
  per ogni scadenza;
- per gli acquisti aggiorna il prezzo del fornitore degli articoli (prezzo netto di sconto,
  valido dalla data della fattura) e, se richiesto, carica il magazzino;
- si puo' collegare a una commessa.
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import sqlite3
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

from . import bilancio as b
from . import servizi as s
from .gestione import simili_per_fattura

TIPI_DOCUMENTO = {
    "TD01": "Fattura", "TD02": "Acconto su fattura", "TD03": "Acconto su parcella",
    "TD04": "Nota di credito", "TD05": "Nota di debito", "TD06": "Parcella",
    "TD16": "Integrazione reverse charge", "TD17": "Autofattura servizi esteri",
    "TD18": "Integrazione beni UE", "TD19": "Integrazione beni art.17", "TD20": "Autofattura",
    "TD24": "Fattura differita", "TD25": "Fattura differita (art.21 c.4 b)",
    "TD26": "Cessione beni ammortizzabili", "TD27": "Autoconsumo",
}
MODALITA = {
    "MP01": "Contanti", "MP02": "Assegno", "MP03": "Assegno circolare", "MP05": "Bonifico",
    "MP06": "Vaglia cambiario", "MP07": "Bollettino bancario", "MP08": "Carta di pagamento",
    "MP09": "RID", "MP10": "RID utenze", "MP11": "RID veloce", "MP12": "RIBA",
    "MP13": "MAV", "MP15": "Giroconto", "MP16": "Domiciliazione bancaria",
    "MP17": "Domiciliazione postale", "MP19": "SEPA Direct Debit", "MP21": "SEPA Direct Debit B2B",
    "MP23": "PagoPA",
}
# Unita' di misura delle fatture -> unita' del gestionale
UNITA = {
    "pz": "pz", "pezzi": "pz", "pezzo": "pz", "nr": "pz", "n": "pz", "n.": "pz", "numero": "pz",
    "cad": "pz", "cadauno": "pz", "pc": "pz", "pcs": "pz", "coppie": "pz", "coppia": "pz",
    "cp": "pz", "conf": "pz", "confezioni": "pz", "kg": "kg", "kilogrammi": "kg",
    "chilogrammi": "kg", "kilogrammo": "kg", "chilogrammo": "kg", "m": "m", "mt": "m",
    "ml": "m", "metri": "m", "metro": "m", "metri lineari": "m", "mq": "m2", "m2": "m2",
    "metri quadri": "m2", "metri quadrati": "m2", "barre": "barre", "barra": "barre",
}


class FatturaDuplicata(Exception):
    """La fattura e' gia' in archivio."""


# ===================================================================== utilita'

def _num(testo) -> float | None:
    """Numero in formato italiano ('1.438,59') o XML ('1438.59')."""
    if testo is None:
        return None
    t = str(testo).strip().replace("€", "").replace(" ", "")
    if not t or t == "-":
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def _data_it(testo: str) -> str | None:
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", testo or "")
    if not m:
        return None
    g, me, a = (int(x) for x in m.groups())
    if a < 100:
        a += 2000
    try:
        return date(a, me, g).isoformat()
    except ValueError:
        return None


def piva_pulita(piva: str | None) -> str:
    """'IT 02149720670' -> '02149720670' (per confrontare partite IVA)."""
    t = re.sub(r"[^A-Za-z0-9]", "", piva or "").upper()
    return t[2:] if len(t) > 11 and t[:2].isalpha() else t


def unita(um: str | None) -> str | None:
    if not um:
        return None
    return UNITA.get(um.strip().lower().rstrip("."), um.strip().lower())


def _vuota() -> dict:
    parte = {"nome": "", "piva": "", "cf": "", "indirizzo": ""}
    return {"tipo_documento": "TD01", "numero": "", "data": "", "cedente": dict(parte),
            "cessionario": dict(parte), "righe": [], "riepilogo_iva": [], "imponibile": None,
            "imposta": None, "totale": None, "scadenze": [], "ddt": [], "formato": "",
            "avvisi": [], "cita": []}


def _unisci_sconti(righe: list[dict]) -> list[dict]:
    """Le righe di sconto (importo negativo senza quantita') vengono sommate alla riga
    a cui si riferiscono: il prezzo dell'articolo diventa quello netto pagato davvero."""
    out: list[dict] = []
    for r in righe:
        imp = r.get("importo") or 0
        sconto = (imp < 0 and not r.get("quantita")) or r.get("_sconto")
        if sconto and out:
            padre = next((p for p in reversed(out) if p.get("nr") == r.get("nr") and p.get("quantita")),
                         None)
            if padre is None and out[-1].get("quantita"):
                padre = out[-1]
            if padre is not None:
                padre["sconto"] = round((padre.get("sconto") or 0) - imp, 2)
                padre["importo"] = round((padre.get("importo") or 0) + imp, 2)
                continue
        r.pop("_sconto", None)
        out.append(r)
    for r in out:
        r.pop("_sconto", None)
        q, imp = r.get("quantita"), r.get("importo")
        r["prezzo_listino"] = r.get("prezzo")
        pu = r.get("prezzo")
        if q and imp is not None and (pu is None or abs(q * pu - imp) > 0.02):
            r["prezzo"] = round(imp / q, 5)     # prezzo netto di sconto
            if pu is not None and r.get("sconto") is None and q * pu > imp:
                r["sconto"] = round(q * pu - imp, 2)
    return out


def _completa(f: dict) -> dict:
    f["righe"] = _unisci_sconti(f["righe"])
    if f["imponibile"] is None and f["riepilogo_iva"]:
        f["imponibile"] = round(sum(x["imponibile"] or 0 for x in f["riepilogo_iva"]), 2)
    if f["imposta"] is None and f["riepilogo_iva"]:
        f["imposta"] = round(sum(x["imposta"] or 0 for x in f["riepilogo_iva"]), 2)
    if f["imponibile"] is None and f["righe"]:
        f["imponibile"] = round(sum(r.get("importo") or 0 for r in f["righe"]), 2)
    if f["totale"] is None and f["imponibile"] is not None:
        f["totale"] = round(f["imponibile"] + (f["imposta"] or 0), 2)
    if not f["scadenze"] and f["totale"] is not None:
        f["scadenze"] = [{"data": f["data"], "importo": f["totale"], "modalita": "", "iban": ""}]
    if f["righe"] and f["imponibile"] is not None:
        somma = round(sum(r.get("importo") or 0 for r in f["righe"]), 2)
        if abs(somma - f["imponibile"]) > 0.05:
            f["avvisi"].append(f"La somma delle righe ({somma:.2f}) non coincide con l'imponibile "
                               f"({f['imponibile']:.2f}): controlla le righe.")
    if not f["numero"] or not f["data"]:
        f["avvisi"].append("Numero o data della fattura non trovati: completali a mano.")
    if not f["righe"]:
        f["avvisi"].append("Righe non trovate nel file: puoi aggiungerle a mano.")
    f["avvisi"].extend(controlla_date(f["data"], [s_.get("data") for s_ in f["scadenze"]]))
    return f


def controlla_date(data: str | None, scadenze: list, oggi: date | None = None) -> list[str]:
    """Date che quasi sempre sono un errore di lettura o di battitura: meglio dirlo prima di salvare."""
    out: list[str] = []
    try:
        d = date.fromisoformat(data or "")
    except ValueError:
        return out
    oggi = oggi or date.today()
    if d > oggi + timedelta(days=3):
        out.append(f"La data della fattura ({d:%d/%m/%Y}) è nel futuro: controlla che sia giusta.")
    elif d.year < oggi.year - 10:
        out.append(f"La data della fattura ({d:%d/%m/%Y}) è molto vecchia: controlla che sia giusta.")
    prima = []
    for x in scadenze:
        try:
            sd = date.fromisoformat(x or "")
        except ValueError:
            continue
        if sd < d:
            prima.append(f"{sd:%d/%m/%Y}")
    if prima:
        out.append(f"Scadenza prima della data della fattura ({', '.join(prima)}): va bene se era già "
                   "pagata (acconto o bonifico prima della fattura), altrimenti controlla la data.")
    return out


# ===================================================================== XML

def _senza_ns(radice: ET.Element) -> ET.Element:
    for el in radice.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return radice


def _t(el, percorso: str) -> str:
    if el is None:
        return ""
    x = el.find(percorso)
    return (x.text or "").strip() if x is not None and x.text else ""


def _soggetto(el) -> dict:
    da = el.find("DatiAnagrafici") if el is not None else None
    nome = _t(da, "Anagrafica/Denominazione") or \
        " ".join(x for x in (_t(da, "Anagrafica/Nome"), _t(da, "Anagrafica/Cognome")) if x)
    paese, codice = _t(da, "IdFiscaleIVA/IdPaese"), _t(da, "IdFiscaleIVA/IdCodice")
    sede = el.find("Sede") if el is not None else None
    indirizzo = " ".join(x for x in (
        _t(sede, "Indirizzo"), _t(sede, "NumeroCivico"), "-", _t(sede, "CAP"), _t(sede, "Comune"),
        f"({_t(sede, 'Provincia')})" if _t(sede, "Provincia") else "") if x).strip(" -")
    return {"nome": nome, "piva": f"{paese}{codice}" if codice else "",
            "cf": _t(da, "CodiceFiscale"), "indirizzo": indirizzo}


def leggi_xml(dati: bytes) -> list[dict]:
    """Una FatturaPA puo' contenere piu' fatture (lotto): una voce per ognuna."""
    radice = _senza_ns(ET.fromstring(dati))
    if radice.tag != "FatturaElettronica":
        trovata = radice.find(".//FatturaElettronica")
        if trovata is None:
            raise ValueError("Il file XML non e' una fattura elettronica (FatturaPA).")
        radice = trovata
    testa = radice.find("FatturaElettronicaHeader")
    cedente = _soggetto(testa.find("CedentePrestatore"))
    cessionario = _soggetto(testa.find("CessionarioCommittente"))
    trasm = testa.find("DatiTrasmissione")
    sdi = _t(trasm, "CodiceDestinatario")
    cessionario["sdi"] = sdi if sdi and sdi.strip("0") else ""      # 0000000 = nessun codice
    cessionario["pec"] = _t(trasm, "PECDestinatario")
    risultati = []
    for corpo in radice.findall("FatturaElettronicaBody"):
        f = _vuota()
        f.update(formato="XML", cedente=dict(cedente), cessionario=dict(cessionario))
        dg = corpo.find("DatiGenerali/DatiGeneraliDocumento")
        f["tipo_documento"] = _t(dg, "TipoDocumento") or "TD01"
        f["numero"], f["data"] = _t(dg, "Numero"), _t(dg, "Data")[:10]
        f["totale"] = _num(_t(dg, "ImportoTotaleDocumento"))
        for d in corpo.findall("DatiGenerali/DatiFattureCollegate"):     # fattura originale citata
            if _t(d, "IdDocumento"):
                f["cita"].append({"numero": _t(d, "IdDocumento"), "data": (_t(d, "Data") or "")[:10]})
        for d in corpo.findall("DatiGenerali/DatiDDT"):
            voce = f"{_t(d, 'NumeroDDT')} del {_t(d, 'DataDDT')}"
            if voce not in f["ddt"]:
                f["ddt"].append(voce)
        for ln in corpo.findall("DatiBeniServizi/DettaglioLinee"):
            q = _num(_t(ln, "Quantita"))
            sconto_riga = _t(ln, "TipoCessionePrestazione") in ("SC", "AB", "PR")
            f["righe"].append({
                "nr": _t(ln, "NumeroLinea"), "codice": _t(ln, "CodiceArticolo/CodiceValore"),
                "descrizione": _t(ln, "Descrizione"), "quantita": q,
                "um": _t(ln, "UnitaMisura"), "prezzo": _num(_t(ln, "PrezzoUnitario")),
                "importo": _num(_t(ln, "PrezzoTotale")), "iva_pct": _num(_t(ln, "AliquotaIVA")),
                "sconto": None, "_sconto": sconto_riga and not q,
            })
        for r in corpo.findall("DatiBeniServizi/DatiRiepilogo"):
            f["riepilogo_iva"].append({"aliquota": _num(_t(r, "AliquotaIVA")),
                                       "natura": _t(r, "Natura"),
                                       "imponibile": _num(_t(r, "ImponibileImporto")),
                                       "imposta": _num(_t(r, "Imposta"))})
        for p in corpo.findall("DatiPagamento/DettaglioPagamento"):
            f["scadenze"].append({
                "data": (_t(p, "DataScadenzaPagamento") or f["data"])[:10],
                "importo": _num(_t(p, "ImportoPagamento")),
                "modalita": MODALITA.get(_t(p, "ModalitaPagamento"), _t(p, "ModalitaPagamento")),
                "iban": _t(p, "IBAN")})
        risultati.append(_completa(f))
    if not risultati:
        raise ValueError("Nessuna fattura trovata nel file XML.")
    return risultati


# ===================================================================== P7M

def _ottetti(dati: bytes, pos: int = 0, fine: int | None = None, profondita: int = 0):
    """Scorre una struttura DER/BER e restituisce il contenuto delle OCTET STRING."""
    fine = len(dati) if fine is None else fine
    while pos < fine and profondita < 40:
        tag = dati[pos]
        pos += 1
        if tag == 0 and pos < fine and dati[pos] == 0:   # fine contenuto indefinito
            return
        if tag & 0x1F == 0x1F:                            # tag lungo
            while pos < fine and dati[pos] & 0x80:
                pos += 1
            pos += 1
        if pos >= fine:
            return
        lun = dati[pos]
        pos += 1
        indefinita = False
        if lun == 0x80:
            indefinita, lun = True, None
        elif lun & 0x80:
            n = lun & 0x7F
            lun = int.from_bytes(dati[pos:pos + n], "big")
            pos += n
        costruito = bool(tag & 0x20)
        if costruito:
            sotto_fine = fine if indefinita else pos + lun
            yield from _ottetti(dati, pos, sotto_fine, profondita + 1)
            if indefinita:
                return
            pos = sotto_fine
        else:
            if tag == 0x04:
                yield dati[pos:pos + lun]
            pos += lun or 0


def estrai_da_p7m(dati: bytes) -> bytes:
    """Toglie la busta della firma digitale e restituisce l'XML della fattura."""
    if not dati.lstrip().startswith(b"0") and not dati[:1] == b"\x30":
        try:   # p7m in base64 (anche con intestazioni PEM)
            testo = re.sub(rb"-----[^-]+-----", b"", dati)
            dati = base64.b64decode(b"".join(testo.split()), validate=False)
        except Exception:
            pass
    pezzi = list(_ottetti(dati))
    unito = b"".join(pezzi)
    for candidato in [unito, *pezzi]:
        i = candidato.find(b"<")
        if i >= 0 and b"FatturaElettronica" in candidato:
            j = candidato.rfind(b">")
            return candidato[i:j + 1]
    i, j = dati.find(b"<?xml"), dati.rfind(b"FatturaElettronica>")
    if i >= 0 and j > i:
        return dati[i:j + len(b"FatturaElettronica>")]
    raise ValueError("Non trovo la fattura XML dentro il file firmato .p7m.")


# ===================================================================== PDF

_RIGA = re.compile(
    r"^(?P<nr>\d+)\s+(?P<descr>.+?)\s+"
    r"(?:(?P<qta>-?[\d.]+,\d+)\s+(?P<um>[A-Za-zÀ-ú][A-Za-zÀ-ú0-9.]*)\s+|-\s+)?"
    r"(?P<prezzo>-?[\d.]+,\d+)\s*€\s+"
    r"(?:-\s+(?=-?[\d.]+,\d+\s*[€%]))?(?:(?P<sc>[\d.]+,\d+)\s*%\s+)?"    # colonna SC/MG (sconto %)
    r"(?P<importo>-?[\d.]+,\d+)\s*€\s+"
    r"(?P<iva>\d+(?:,\d+)?)\s*%(?P<resto>.*)$")
_COD = re.compile(r"Cod\.?\s*valore:\s*([^,\n]+?)\s*(?:,|$)", re.I)
_RATA = re.compile(r"^(?P<nr>\d+)\s+(?P<mod>\S+)\s+(?P<testo>.*?)(?P<data>\d{2}/\d{2}/\d{4})\s+"
                   r"(?P<importo>[\d.]+,\d+)\s*€")
_IBAN = re.compile(r"\b([A-Z]{2}\d{2}[A-Z0-9]{11,30})\b")
_SALTA = ("Copia analogica", "Fattura Nr.", "PRODOTTI E SERVIZI", "NR DESCRIZIONE",
          "Tipo cess. prestazione")


def _colonne_intestazione(pagina) -> tuple[list[str], list[str]] | None:
    """Righe di testo delle colonne FORNITORE e CLIENTE (prima pagina)."""
    parole = pagina.extract_words(keep_blank_chars=False)
    forn = next((w for w in parole if w["text"].upper() in ("FORNITORE", "CEDENTE")), None)
    cli = next((w for w in parole if w["text"].upper() in ("CLIENTE", "COMMITTENTE",
                                                          "CESSIONARIO")), None)
    fine = next((w["top"] for w in parole if w["text"].upper() == "PRODOTTI"), None)
    if not forn or not cli or fine is None:
        return None
    sx, dx = {}, {}
    for w in parole:
        if forn["top"] + 4 < w["top"] < fine - 2:
            riga = round(w["top"])
            (sx if w["x0"] < cli["x0"] - 4 else dx).setdefault(riga, []).append(w)

    def testo(colonna):
        return [" ".join(x["text"] for x in sorted(ws, key=lambda w: w["x0"]))
                for _, ws in sorted(colonna.items())]
    return testo(sx), testo(dx)


def _soggetto_da_righe(righe: list[str]) -> dict:
    sog = {"nome": "", "piva": "", "cf": "", "indirizzo": ""}
    indirizzo = []
    for i, r in enumerate(righe):
        if m := re.match(r"P\.?\s*IVA:?\s*(\S+)", r, re.I):
            sog["piva"] = m.group(1)
        elif m := re.match(r"C\.?\s*F\.?:?\s*(\S+)", r, re.I):
            sog["cf"] = m.group(1)
        elif i == 0:
            sog["nome"] = r
        elif not re.match(r"(Codice destinatario|PEC|Tel|Email)", r, re.I):
            indirizzo.append(r)
    sog["indirizzo"] = " ".join(indirizzo)
    return sog


def leggi_testo_pdf(pagine: list[str], colonne: tuple[list[str], list[str]] | None = None) -> dict:
    """Interpreta il testo di una copia analogica di fattura elettronica."""
    f = _vuota()
    f["formato"] = "PDF"
    tutto = "\n".join(pagine)
    righe_testo = [r.strip() for r in tutto.splitlines() if r.strip()]
    if re.search(r"NOTA\s+DI\s+CREDITO", tutto[:400], re.I):
        f["tipo_documento"] = "TD04"
    if m := re.search(r"(?:nr\.?|n\.|numero)\s*([A-Za-z0-9/\-_.]+)\s+del\s+(\d{1,2}/\d{1,2}/\d{2,4})",
                      tutto, re.I):
        f["numero"], f["data"] = m.group(1), _data_it(m.group(2))
    if colonne:
        f["cedente"], f["cessionario"] = _soggetto_da_righe(colonne[0]), _soggetto_da_righe(colonne[1])
    else:
        pive = re.findall(r"P\.?\s*IVA:?\s*([A-Z]{0,2}\d{11})", tutto, re.I)
        if pive:
            f["cedente"]["piva"] = pive[0]
        if len(pive) > 1:
            f["cessionario"]["piva"] = pive[1]

    # ---- righe
    in_righe, sezione_finita = False, False
    for r in righe_testo:
        if r.startswith("NR DESCRIZIONE") or r.startswith("PRODOTTI E SERVIZI"):
            in_righe = not sezione_finita
            continue
        if re.match(r"(METODO DI PAGAMENTO|RIEPILOGO IVA|DATI AGGIUNTIVI|REGIME FISCALE)", r):
            in_righe, sezione_finita = False, True
            continue
        if not in_righe or r.startswith(_SALTA[:2]):
            if r.startswith("Tipo cess") and f["righe"]:
                f["righe"][-1]["_sconto"] = "sconto" in r.lower() or "abbuono" in r.lower()
            continue
        if r.startswith("Tipo cess"):
            if f["righe"] and re.search(r"sconto|abbuono", r, re.I):
                f["righe"][-1]["_sconto"] = True
            continue
        if m := _COD.search(r):
            dest = next((x for x in reversed(f["righe"]) if not x["codice"] and x.get("quantita")),
                        None)
            if dest is not None:
                dest["codice"] = m.group(1)
            continue
        if m := _RIGA.match(r):
            f["righe"].append({
                "nr": m["nr"], "codice": "", "descrizione": m["descr"].strip(),
                "quantita": _num(m["qta"]), "um": m["um"] or "", "prezzo": _num(m["prezzo"]),
                "importo": _num(m["importo"]), "iva_pct": _num(m["iva"]), "sconto": None})
            continue
        if re.search(r"Tipo dato:|Riferimento testo:|Riferimento numero:|^Asw\w+,", r):
            continue     # dati tecnici del gestionale del fornitore, non descrizione
        if f["righe"]:   # continuazione su una nuova riga (descrizione o unita' di misura)
            ultima = f["righe"][-1]
            um = ultima["um"]
            if um and um.lower() not in UNITA and r.isalpha() and r.islower() and len(r) <= 12:
                ultima["um"] = um + r
            else:
                ultima["descrizione"] = f"{ultima['descrizione']} {r}".strip()

    # ---- pagamenti
    in_pag = False
    for r in righe_testo:
        if r.startswith("METODO DI PAGAMENTO"):
            in_pag = True
            continue
        if in_pag and re.match(r"(REGIME FISCALE|DATI AGGIUNTIVI|RIEPILOGO IVA)", r):
            in_pag = False
        if in_pag and (m := _RATA.match(r)):
            iban = _IBAN.search(m["testo"])
            f["scadenze"].append({"data": _data_it(m["data"]), "importo": _num(m["importo"]),
                                  "modalita": m["mod"], "iban": iban.group(1) if iban else ""})

    # ---- totali e IVA
    for r in righe_testo:
        if m := re.search(r"Totale imponibile\s+(-?[\d.]+,\d+)", r, re.I):
            f["imponibile"] = _num(m.group(1))
        if m := re.search(r"Totale IVA\s+(-?[\d.]+,\d+)", r, re.I):
            f["imposta"] = _num(m.group(1))
        if m := re.search(r"Totale documento\s+(-?[\d.]+,\d+)", r, re.I):
            f["totale"] = _num(m.group(1))
        if m := re.match(r"(\d+(?:,\d+)?)%\s.*?(-?[\d.]+,\d+)\s*€\s+(-?[\d.]+,\d+)\s*€", r):
            f["riepilogo_iva"].append({"aliquota": _num(m.group(1)), "natura": "",
                                       "imponibile": _num(m.group(2)), "imposta": _num(m.group(3))})
        if m := re.match(r"Dati DDT\s+(\S+)\s+(\d{2}/\d{2}/\d{4})", r):
            voce = f"{m.group(1)} del {m.group(2)}"
            if voce not in f["ddt"]:
                f["ddt"].append(voce)
    if f["totale"] is None:
        if m := re.search(r"(?:Netto a pagare|Totale(?: fattura)?)\s*:?\s*€?\s*([\d.]+,\d{2})", tutto, re.I):
            f["totale"] = _num(m.group(1))
    return _completa(f)


def leggi_pdf(dati: bytes) -> dict:
    import pdfplumber
    with pdfplumber.open(io.BytesIO(dati)) as pdf:
        pagine = [p.extract_text() or "" for p in pdf.pages]
        colonne = _colonne_intestazione(pdf.pages[0]) if pdf.pages else None
    if not "".join(pagine).strip():
        raise ValueError("Il PDF non contiene testo (forse e' una scansione): inserisci la fattura a mano.")
    return leggi_testo_pdf(pagine, colonne)


# ===================================================================== ingresso

def leggi_file(nome: str, dati: bytes) -> list[dict]:
    """Riconosce il formato e restituisce le fatture contenute nel file."""
    basso = nome.lower()
    if basso.endswith(".zip"):
        out = []
        with zipfile.ZipFile(io.BytesIO(dati)) as z:
            for info in z.infolist():
                if info.is_dir() or not re.search(r"\.(xml|p7m|pdf)$", info.filename, re.I):
                    continue
                for f in leggi_file(info.filename, z.read(info)):
                    out.append(f)
        return out
    if dati[:5] == b"%PDF-":
        fatture = [leggi_pdf(dati)]
    elif basso.endswith(".p7m") or (dati[:1] == b"\x30" and b"<" in dati[:4096] is False):
        fatture = leggi_xml(estrai_da_p7m(dati))
        for f in fatture:
            f["formato"] = "XML firmato (p7m)"
    elif b"<" in dati[:200]:
        fatture = leggi_xml(dati)
    else:
        fatture = leggi_xml(estrai_da_p7m(dati))
        for f in fatture:
            f["formato"] = "XML firmato (p7m)"
    sha = hashlib.sha256(dati).hexdigest()
    for f in fatture:
        f["file_nome"], f["file_sha256"] = Path(nome).name, sha
    return fatture


# ===================================================================== database

TIPI_COLLEGAMENTO = {"integrazione": "Integrazione / estensione dei lavori", "nota_credito": "Nota di credito",
                     "saldo": "Saldo di un acconto", "variante": "Variante", "altro": "Altro"}


def migra(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS fatture_collegate (
        id           INTEGER PRIMARY KEY,
        fattura_id   INTEGER NOT NULL,          -- la fattura successiva
        collegata_id INTEGER NOT NULL,          -- quella a cui si riferisce
        tipo         TEXT NOT NULL DEFAULT 'integrazione',
        UNIQUE (fattura_id, collegata_id))""")
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS impostazioni (chiave TEXT PRIMARY KEY, valore TEXT);
    CREATE TABLE IF NOT EXISTS clienti (
        id        INTEGER PRIMARY KEY,
        nome      TEXT NOT NULL,
        piva      TEXT,
        cf        TEXT,
        indirizzo TEXT,
        telefono  TEXT,
        email     TEXT,
        note      TEXT
    );
    CREATE TABLE IF NOT EXISTS fatture (
        id              INTEGER PRIMARY KEY,
        tipo            TEXT NOT NULL CHECK (tipo IN ('acquisto','vendita')),
        tipo_documento  TEXT NOT NULL DEFAULT 'TD01',
        numero          TEXT NOT NULL,
        data            TEXT NOT NULL,
        controparte     TEXT,
        controparte_piva TEXT,
        controparte_cf  TEXT,
        controparte_indirizzo TEXT,
        fornitore_id    INTEGER REFERENCES fornitori(id),
        cliente_id      INTEGER REFERENCES clienti(id),
        commessa_id     INTEGER REFERENCES commesse(id),
        categoria_id    INTEGER REFERENCES categorie_bilancio(id),
        imponibile      REAL,
        imposta         REAL,
        totale          REAL,
        ddt             TEXT,
        formato         TEXT,
        file_nome       TEXT,
        file_sha256     TEXT,
        file_percorso   TEXT,
        caricamento_id  INTEGER REFERENCES caricamenti(id),
        note            TEXT,
        inserito_il     TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS ix_fatture_data ON fatture(data);
    CREATE TABLE IF NOT EXISTS righe_fattura (
        id          INTEGER PRIMARY KEY,
        fattura_id  INTEGER NOT NULL REFERENCES fatture(id) ON DELETE CASCADE,
        nr          TEXT,
        codice      TEXT,
        descrizione TEXT,
        quantita    REAL,
        um          TEXT,
        prezzo_listino REAL,
        sconto      REAL,
        prezzo      REAL,            -- prezzo unitario netto di sconto
        importo     REAL,
        iva_pct     REAL,
        articolo_id INTEGER REFERENCES articoli(id)
    );
    CREATE TABLE IF NOT EXISTS scadenze_fattura (
        id           INTEGER PRIMARY KEY,
        fattura_id   INTEGER NOT NULL REFERENCES fatture(id) ON DELETE CASCADE,
        data         TEXT NOT NULL,
        importo      REAL NOT NULL,
        modalita     TEXT,
        iban         TEXT,
        movimento_id INTEGER     -- uscita/entrata nel Bilancio
    );
    """)
    if "cf" not in {r[1] for r in conn.execute("PRAGMA table_info(fornitori)")}:
        conn.execute("ALTER TABLE fornitori ADD COLUMN cf TEXT")
    _nome_fornitore_non_unico(conn)
    # voci del Bilancio rimaste da fatture eliminate con le versioni vecchie: vanno via con la fattura
    if "fattura_id" in {r[1] for r in conn.execute("PRAGMA table_info(movimenti_bilancio)")}:
        conn.execute("DELETE FROM movimenti_bilancio WHERE fattura_id IS NOT NULL "
                     "AND fattura_id NOT IN (SELECT id FROM fatture)")
    # 'materiale' (va in magazzino/prezzi) o 'generale' (luce, acqua, affitto...): il fornitore ricorda l'ultima scelta
    for tab in ("fatture", "fornitori"):
        if "tipo_spesa" not in {r[1] for r in conn.execute(f"PRAGMA table_info({tab})")}:
            conn.execute(f"ALTER TABLE {tab} ADD COLUMN tipo_spesa TEXT")
    conn.commit()
    precompila_ditta(conn)


def _nome_fornitore_non_unico(conn) -> None:
    """Database vecchi: il nome del fornitore era unico. Due ditte possono chiamarsi uguali
    (conta la partita IVA), quindi la tabella viene ricreata senza quel vincolo, dopo una copia di sicurezza."""
    r = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'fornitori'").fetchone()
    if r is None or not re.search(r"\bnome\s+TEXT\s+NOT\s+NULL\s+UNIQUE", r[0], re.I):
        return
    conn.commit()
    file_db = next((x[2] for x in conn.execute("PRAGMA database_list") if x[1] == "main"), "")
    if file_db:
        from .archivio_db import copia
        copia(conn, Path(file_db).parent / "copie_sicurezza" /
              f"prima_aggiornamento_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.db")
    nuova = re.sub(r"(\bnome\s+TEXT\s+NOT\s+NULL)\s+UNIQUE", r"\1", r[0], count=1, flags=re.I)
    nuova = re.sub(r"(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)[\"']?fornitori[\"']?", r"\1fornitori_nuova", nuova,
                   count=1, flags=re.I)
    extra = [x[0] for x in conn.execute("SELECT sql FROM sqlite_master WHERE tbl_name = 'fornitori' "
                                        "AND type IN ('index', 'trigger') AND sql IS NOT NULL")]
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("PRAGMA legacy_alter_table = ON")
    try:
        conn.execute("BEGIN")
        conn.execute(nuova)
        conn.execute("INSERT INTO fornitori_nuova SELECT * FROM fornitori")
        conn.execute("DROP TABLE fornitori")
        conn.execute("ALTER TABLE fornitori_nuova RENAME TO fornitori")
        for q in extra:
            conn.execute(q)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")


CAMPI_DITTA = [("ditta_nome", "Ragione sociale"), ("ditta_nome_breve", "Nome nella barra in alto"), ("ditta_piva", "Partita IVA"), ("ditta_cf", "Codice fiscale"),
               ("ditta_indirizzo", "Sede legale"), ("ditta_sede_operativa", "Sede operativa"),
               ("ditta_telefono", "Telefono"), ("ditta_email", "Email"), ("ditta_pec", "PEC"),
               ("ditta_sdi", "Codice destinatario SDI"),
               ("ditta_sito", "Sito web")]


def precompila_ditta(conn, file: Path | None = None) -> None:
    """Se accanto al programma c'e' ditta.json, ne copia i dati nei campi della ditta ancora vuoti."""
    if file is None:
        from .db import CARTELLA_PROGRAMMA
        file = CARTELLA_PROGRAMMA / "ditta.json"
    if not file.exists():
        return
    import json
    try:
        dati = json.loads(file.read_text(encoding="utf-8"))
    except ValueError:
        return
    for k, _ in CAMPI_DITTA:
        if dati.get(k) and not impostazione(conn, k):
            conn.execute("INSERT INTO impostazioni (chiave, valore) VALUES (?,?) ON CONFLICT(chiave) DO UPDATE SET valore = excluded.valore", (k, dati[k]))
    conn.commit()


def impostazione(conn, chiave: str, predefinito: str = "") -> str:
    r = conn.execute("SELECT valore FROM impostazioni WHERE chiave = ?", (chiave,)).fetchone()
    return r["valore"] if r and r["valore"] is not None else predefinito


def imposta(conn, chiave: str, valore: str) -> None:
    conn.execute("INSERT INTO impostazioni (chiave, valore) VALUES (?,?) "
                 "ON CONFLICT(chiave) DO UPDATE SET valore = excluded.valore", (chiave, valore))
    conn.commit()


_FORME = {"srl", "srls", "snc", "sas", "spa", "sa", "di", "e", "c", "ditta", "impresa", "individuale", "societa", "s", "r", "l"}


def _parole(t: str | None, togli: set = frozenset()) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (t or "").lower().replace("'", " ")) if w not in togli}


def _simili(a: str, b: str, togli: set = frozenset()) -> bool:
    """Nomi/indirizzi scritti in modo diverso ma uguali (ordine, punteggiatura, forma societaria)."""
    x, y = _parole(a, togli), _parole(b, togli)
    if not x or not y:
        return True
    return len(x & y) / min(len(x), len(y)) >= 0.75


# dati della ditta da controllare nelle fatture: (campo nella fattura, impostazione, etichetta)
CONTROLLO_DITTA = [("piva", "ditta_piva", "Partita IVA"), ("cf", "ditta_cf", "Codice fiscale"),
                   ("nome", "ditta_nome", "Ragione sociale"), ("indirizzo", "ditta_indirizzo", "Sede legale"),
                   ("sdi", "ditta_sdi", "Codice destinatario SDI"), ("pec", "ditta_pec", "PEC")]


def controllo_ditta(conn, f: dict, tipo: str) -> list[dict]:
    """Confronta i dati della ditta scritti in fattura (cliente negli acquisti, fornitore nelle vendite)
    con quelli salvati in Impostazioni. 'diverso' = da controllare, 'vuoto' = si puo' salvare con una spunta."""
    mia = f.get("cessionario" if tipo == "acquisto" else "cedente") or {}
    out = []
    for campo, chiave, etichetta in CONTROLLO_DITTA:
        val = (mia.get(campo) or "").strip()
        if not val:
            continue
        salvato = impostazione(conn, chiave).strip()
        if not salvato:
            out.append({"campo": campo, "chiave": chiave, "etichetta": etichetta, "salvato": "", "fattura": val,
                        "stato": "vuoto"})
            continue
        if campo == "piva":
            uguale = piva_pulita(val) == piva_pulita(salvato)
        elif campo in ("cf", "sdi"):
            uguale = val.upper().replace(" ", "") == salvato.upper().replace(" ", "")
        elif campo == "pec":
            uguale = val.lower() == salvato.lower()
        elif campo == "nome":
            breve = impostazione(conn, "ditta_nome_breve")
            uguale = _simili(val, salvato, _FORME) or bool(breve and _simili(val, breve, _FORME))
        else:
            sede2 = impostazione(conn, "ditta_sede_operativa")
            uguale = _simili(val, salvato) or bool(sede2 and _simili(val, sede2))
        if not uguale:
            out.append({"campo": campo, "chiave": chiave, "etichetta": etichetta, "salvato": salvato, "fattura": val,
                        "stato": "diverso"})
    return out


def tipo_probabile(conn, f: dict) -> str:
    """Acquisto se la ditta e' il cliente, vendita se e' il fornitore."""
    mia = piva_pulita(impostazione(conn, "ditta_piva"))
    if mia:
        if piva_pulita(f["cedente"]["piva"]) == mia:
            return "vendita"
        if piva_pulita(f["cessionario"]["piva"]) == mia:
            return "acquisto"
    return "acquisto"


def duplicata(conn, f: dict, tipo: str) -> sqlite3.Row | None:
    contro = f["cedente"] if tipo == "acquisto" else f["cessionario"]
    if f.get("file_sha256"):
        r = conn.execute("SELECT * FROM fatture WHERE file_sha256 = ? AND numero = ?",
                         (f["file_sha256"], f["numero"])).fetchone()
        if r:
            return r
    for r in conn.execute("SELECT * FROM fatture WHERE tipo = ? AND numero = ? AND data = ?",
                          (tipo, f["numero"], f["data"])):
        p1, p2 = piva_pulita(r["controparte_piva"]), piva_pulita(contro.get("piva"))
        if (p1 and p2 and p1 == p2) or (not (p1 and p2) and
                                       (r["controparte"] or "").strip().lower() == (contro.get("nome") or "").strip().lower()):
            return r
    return None


ANAGRAFICA = {"acquisto": "fornitori", "vendita": "clienti"}
CAMPI_ANAGRAFICA = (("nome", "Nome"), ("piva", "Partita IVA"), ("cf", "Codice fiscale"),
                    ("indirizzo", "Indirizzo"))


def trova_soggetto(conn, tabella: str, sog: dict) -> sqlite3.Row | None:
    """Cerca per partita IVA, poi per codice fiscale, poi per nome."""
    p = piva_pulita(sog.get("piva"))
    if p:
        for r in conn.execute(f"SELECT * FROM {tabella} WHERE piva IS NOT NULL AND piva <> ''"):
            if piva_pulita(r["piva"]) == p:
                return r
    cf = (sog.get("cf") or "").strip().upper()
    if cf:
        r = conn.execute(f"SELECT * FROM {tabella} WHERE upper(cf) = ?", (cf,)).fetchone()
        if r:
            return r
    if sog.get("nome"):
        # il nome da solo non basta: due ditte possono chiamarsi uguali. Vale solo se una delle due
        # non ha ancora la partita IVA / il codice fiscale (es. fornitore inserito a mano col solo nome)
        for r in conn.execute(f"SELECT * FROM {tabella} WHERE lower(trim(nome)) = lower(trim(?)) ORDER BY id",
                              (sog["nome"],)):
            if not (p or cf) or not ((r["piva"] or "").strip() or (r["cf"] or "").strip()):
                return r
    return None


def stessa_controparte(contro: dict, colonne: str = "") -> tuple[str, list]:
    """Condizione SQL 'stessa controparte' per le fatture: per partita IVA, o codice fiscale,
    e solo se mancano entrambi per nome."""
    p = piva_pulita(contro.get("piva"))
    if p:
        return f"PIVA({colonne}controparte_piva) = ?", [p]
    cf = (contro.get("cf") or "").strip().upper()
    if cf:
        return f"upper({colonne}controparte_cf) = ?", [cf]
    return f"lower(trim({colonne}controparte)) = lower(trim(?))", [contro.get("nome") or "-"]


def trova_fornitore(conn, sog: dict) -> sqlite3.Row | None:
    return trova_soggetto(conn, "fornitori", sog)


def soggetto_scelto(conn, tipo: str, sog: dict, soggetto_id: int | None = None):
    tabella = ANAGRAFICA[tipo]
    if soggetto_id:
        return conn.execute(f"SELECT * FROM {tabella} WHERE id = ?", (soggetto_id,)).fetchone()
    return trova_soggetto(conn, tabella, sog)


def differenze_anagrafica(conn, tipo: str, sog: dict, soggetto_id: int | None = None) -> dict:
    """Confronto tra i dati in fattura e l'anagrafica salvata, per il popup di conferma."""
    r = soggetto_scelto(conn, tipo, sog, soggetto_id)
    if r is None:
        return {"nuovo": True, "id": None, "nome": sog.get("nome") or "", "campi": [
            {"campo": k, "etichetta": e, "attuale": "", "fattura": sog.get(k) or ""}
            for k, e in CAMPI_ANAGRAFICA if sog.get(k)]}
    campi = []
    for k, e in CAMPI_ANAGRAFICA:
        att, nuovo = (r[k] or "").strip(), (sog.get(k) or "").strip()
        uguale = piva_pulita(att) == piva_pulita(nuovo) if k == "piva" else \
            " ".join(att.lower().split()) == " ".join(nuovo.lower().split())
        if nuovo and not uguale:
            campi.append({"campo": k, "etichetta": e, "attuale": att, "fattura": nuovo})
    return {"nuovo": False, "id": r["id"], "nome": r["nome"], "campi": campi,
            "scelto": bool(soggetto_id)}


def _assicura_soggetto(conn, tipo: str, sog: dict, aggiorna: bool,
                       soggetto_id: int | None = None) -> int | None:
    """Crea il fornitore/cliente se manca. Se esiste (o l'utente ne ha scelto uno):
    con aggiorna=True prende i dati della fattura, altrimenti completa solo i campi vuoti."""
    tabella = ANAGRAFICA[tipo]
    r = soggetto_scelto(conn, tipo, sog, soggetto_id)
    if r is not None and soggetto_id and not aggiorna:
        return r["id"]       # scelto a mano: i dati della fattura vengono ignorati
    if r is None:
        if not sog.get("nome"):
            return None
        return conn.execute(f"INSERT INTO {tabella} (nome, piva, cf, indirizzo) VALUES (?,?,?,?)",
                            (sog["nome"].strip(), sog.get("piva") or None, sog.get("cf") or None,
                             sog.get("indirizzo") or None)).lastrowid
    for k, _ in CAMPI_ANAGRAFICA:
        v = (sog.get(k) or "").strip()
        if not v or (k == "nome" and not aggiorna):
            continue
        if aggiorna:
            conn.execute(f"UPDATE {tabella} SET {k} = ? WHERE id = ?", (v, r["id"]))
        else:
            conn.execute(f"UPDATE {tabella} SET {k} = COALESCE(NULLIF({k},''), ?) WHERE id = ?",
                         (v, r["id"]))
    return r["id"]


def differenze_prezzi(righe: list[dict]) -> list[dict]:
    """Righe il cui prezzo in fattura e' diverso dall'ultimo prezzo di quel fornitore."""
    out = []
    for i, r in enumerate(righe):
        if not r.get("aggiorna"):
            continue
        att = r.get("prezzo_attuale")
        um = unita(r.get("um"))
        if att is None:
            out.append({"idx": i, "codice": r["codice"], "descrizione": r.get("descrizione"), "um": um,
                        "attuale": None, "nuovo": r["prezzo"], "diff_pct": None,
                        "articolo_nuovo": not r.get("articolo_id")})
        elif att["um_prezzo"] != um or abs((att["prezzo"] or 0) - r["prezzo"]) > 0.00001:
            pct = ((r["prezzo"] / att["prezzo"] - 1) * 100) if att["prezzo"] and att["um_prezzo"] == um \
                else None
            out.append({"idx": i, "codice": r["codice"], "descrizione": r.get("descrizione"), "um": um,
                        "attuale": att["prezzo"], "um_attuale": att["um_prezzo"], "nuovo": r["prezzo"],
                        "diff_pct": pct, "articolo_nuovo": False})
    return out


def categoria_proposta(conn, f: dict, tipo: str, spesa: dict | None = None) -> int | None:
    """Ultima categoria usata per la stessa controparte, altrimenti una ragionevole
    (per una spesa generale quella riconosciuta dalle parole: luce, affitto...)."""
    nota_credito = f.get("tipo_documento") == "TD04"
    contro = f["cedente"] if tipo == "acquisto" else f["cessionario"]
    cond, par = stessa_controparte(contro)
    r = conn.execute("SELECT categoria_id FROM fatture WHERE tipo = ? AND tipo_documento "
                     + ("= 'TD04'" if nota_credito else "<> 'TD04'") +
                     f" AND {cond} AND categoria_id IS NOT NULL ORDER BY id DESC LIMIT 1",
                     (tipo, *par)).fetchone()
    if r:
        return r["categoria_id"]
    if spesa and spesa.get("tipo") == "generale" and spesa.get("categoria"):
        gruppo = next(g for _, c, g in _SPESE_GENERALI if c == spesa["categoria"])
        return b._cat_id(conn, spesa["categoria"], "uscita", gruppo)
    if (tipo == "acquisto") != nota_credito:      # uscita
        if tipo == "acquisto":
            kg = sum(x.get("importo") or 0 for x in f["righe"] if unita(x.get("um")) == "kg")
            tot = sum(x.get("importo") or 0 for x in f["righe"]) or 1
            nome = "Profili" if kg / tot > 0.5 else "Accessori e ferramenta"
        else:
            nome = "Altre uscite"
        return b._cat_id(conn, nome, "uscita", "Materiali" if tipo == "acquisto" else "Altro")
    nome = "Lavori e forniture (fatture emesse)" if tipo == "vendita" else "Altre entrate"
    return b._cat_id(conn, nome, "entrata", "Ricavi")


def analizza(conn, f: dict, tipo: str | None = None, soggetto_id: int | None = None) -> dict:
    """Prepara l'anteprima: tipo, categoria, fornitore/cliente consigliato,
    articoli riconosciuti, prezzi attuali e differenze."""
    tipo = tipo or tipo_probabile(conn, f)
    contro = f["cedente"] if tipo == "acquisto" else f["cessionario"]
    consigliato = trova_soggetto(conn, ANAGRAFICA[tipo], contro)
    scelto = soggetto_scelto(conn, tipo, contro, soggetto_id)
    forn = scelto if tipo == "acquisto" else None
    for r in f["righe"]:
        art = conn.execute("SELECT * FROM articoli WHERE codice = ?", (r.get("codice") or "",)).fetchone() \
            if r.get("codice") else None
        r["articolo_id"] = art["id"] if art else None
        r["articolo_um"] = art["um"] if art else None
        r["articolo_disattivo"] = bool(art and not art["attivo"])
        r["prezzo_attuale"] = None
        if art and forn:
            p = conn.execute("SELECT prezzo, um_prezzo, valido_dal FROM prezzi WHERE articolo_id = ? "
                             "AND fornitore_id = ? ORDER BY valido_dal DESC, id DESC LIMIT 1",
                             (art["id"], forn["id"])).fetchone()
            r["prezzo_attuale"] = dict(p) if p else None
        r["aggiorna"] = bool(tipo == "acquisto" and r.get("codice") and r.get("quantita")
                                 and r.get("prezzo") is not None)
    spesa = tipo_spesa_proposto(conn, f, tipo)
    cat_id = categoria_proposta(conn, f, tipo, spesa)
    ric = ricorrente_per(conn, contro.get("nome"), cat_id) if spesa else None
    return {"tipo": tipo, "controparte": contro, "fornitore": forn, "spesa": spesa, "ricorrente": ric,
            "abituali": categorie_abituali(conn, tipo, contro, scelto["id"] if scelto else None),
            "stime": stime_da_sostituire(conn, ric["id"], [x.get("data") for x in f.get("scadenze") or []]
                                         + [f.get("data")]) if ric else [],
            "categoria_id": cat_id,
            "duplicata": duplicata(conn, f, tipo),
            "citata": citata(conn, f, tipo),
            "anagrafica": differenze_anagrafica(conn, tipo, contro, soggetto_id),
            "consigliato": consigliato, "soggetto_id": soggetto_id,
            "simili": simili_per_fattura(
                conn, "uscita" if (tipo == "acquisto") != (f.get("tipo_documento") == "TD04") else "entrata",
                contro.get("nome"), f.get("scadenze") or [], f.get("totale"), f.get("data") or ""),
            "ditta": controllo_ditta(conn, f, tipo),
            "elenco_soggetti": conn.execute(f"SELECT id, nome, piva FROM {ANAGRAFICA[tipo]} "
                                            "ORDER BY nome").fetchall(),
            "prezzi": differenze_prezzi(f["righe"])}


def salva(conn, f: dict, *, tipo: str, categoria_id: int | None, commessa: str | None = None,
          registra_bilancio: bool = True, aggiorna_prezzi: bool = True,
          crea_articoli: bool = True, carico_magazzino: str | None = None,
          aggiorna_anagrafica: bool = False, soggetto_id: int | None = None,
          file_percorso: str | None = None, note: str | None = None,
          sostituisci_id: int | None = None, gruppo_lavoro_id: int | None = None,
          sostituisci_movimenti: list[int] | None = None, collega: dict | None = None,
          tipo_spesa: str | None = None, ricorrente: dict | None = None,
          dati_ditta: dict | None = None) -> dict:
    """Salva la fattura e la collega a Bilancio, prezzi fornitore, magazzino e commessa.
    Ogni riga con 'aggiorna' = True aggiorna il prezzo (e crea l'articolo se manca).
    Con sostituisci_id la fattura gia' in archivio viene aggiornata con questi dati:
    i pagamenti gia' fatti restano segnati sulle scadenze con la stessa data."""
    if tipo not in ("acquisto", "vendita"):
        raise ValueError("Tipo fattura non valido")
    if tipo != "acquisto":
        tipo_spesa = None
    if tipo_spesa == "generale":    # bolletta, affitto...: niente prezzi, articoli, magazzino
        aggiorna_prezzi, crea_articoli, carico_magazzino = False, False, None
    if not f.get("numero") or not f.get("data"):
        raise ValueError("Numero e data della fattura sono obbligatori.")
    pagati: dict[str, str] = {}
    # voci gia' nel Bilancio (inserite a mano) che sono questa stessa spesa: le sostituisce la fattura
    pagati_simili: dict[float, str] = {}
    for mid in sostituisci_movimenti or []:
        m = conn.execute("SELECT * FROM movimenti_bilancio WHERE id = ? AND fattura_id IS NULL", (mid,)).fetchone()
        if m is not None:
            if m["pagato"]:
                pagati_simili[round(m["importo"], 2)] = m["data_pagamento"] or m["data"]
            conn.execute("DELETE FROM movimenti_bilancio WHERE id = ?", (mid,))
    if sostituisci_id:
        for sc in conn.execute("SELECT sf.data, m.data_pagamento FROM scadenze_fattura sf JOIN "
                               "movimenti_bilancio m ON m.id = sf.movimento_id WHERE sf.fattura_id = ? "
                               "AND m.pagato = 1", (sostituisci_id,)):
            pagati[sc["data"]] = sc["data_pagamento"]
        _togli(conn, sostituisci_id, anche_pagati=True)
    if (dup := duplicata(conn, f, tipo)) is not None:
        conn.rollback()
        raise FatturaDuplicata(f"La fattura {dup['numero']} del {dup['data']} di {dup['controparte']} "
                               "e' gia' in archivio.")
    contro = f["cedente"] if tipo == "acquisto" else f["cessionario"]
    esito = {"prezzi": 0, "articoli_creati": 0, "carichi": 0, "scadenze": 0, "avvisi": []}
    try:
        sid = _assicura_soggetto(conn, tipo, contro, aggiorna_anagrafica, soggetto_id)
        if soggetto_id:   # fornitore/cliente scelto a mano: la fattura resta intestata a lui
            scelto = conn.execute(f"SELECT * FROM {ANAGRAFICA[tipo]} WHERE id = ?", (sid,)).fetchone()
            contro = {"nome": scelto["nome"], "piva": scelto["piva"] or contro.get("piva"),
                      "cf": scelto["cf"] or contro.get("cf"), "indirizzo": scelto["indirizzo"] or contro.get("indirizzo")}
        fid_forn = sid if tipo == "acquisto" else None
        cliente_id = sid if tipo == "vendita" else None
        commessa_id = s.assicura_commessa(conn, commessa.strip(),
                                          contro.get("nome") if tipo == "vendita" else None) \
            if commessa and commessa.strip() else None
        car = conn.execute(
            "INSERT INTO caricamenti (tipo, file_nome, file_sha256, data_riferimento, note) "
            "VALUES ('fattura',?,?,?,?)",
            (f.get("file_nome"), f.get("file_sha256"), f["data"],
             f"Fattura {f['numero']} {contro.get('nome') or ''}".strip())).lastrowid
        fid = conn.execute(
            "INSERT INTO fatture (tipo, tipo_documento, numero, data, controparte, controparte_piva, "
            "controparte_cf, controparte_indirizzo, fornitore_id, cliente_id, commessa_id, categoria_id, "
            "imponibile, imposta, totale, ddt, formato, file_nome, file_sha256, file_percorso, "
            "caricamento_id, note, gruppo_lavoro_id, tipo_spesa) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tipo, f.get("tipo_documento") or "TD01", f["numero"].strip(), f["data"],
             contro.get("nome"), contro.get("piva"), contro.get("cf"), contro.get("indirizzo"),
             fid_forn, cliente_id, commessa_id, categoria_id, f.get("imponibile"), f.get("imposta"),
             f.get("totale"), ", ".join(f.get("ddt") or []) or None, f.get("formato") or "Manuale",
             f.get("file_nome"), f.get("file_sha256"), file_percorso, car, note,
             gruppo_lavoro_id, tipo_spesa)).lastrowid
        if tipo_spesa and fid_forn:
            conn.execute("UPDATE fornitori SET tipo_spesa = ? WHERE id = ?", (tipo_spesa, fid_forn))
        nome_forn = conn.execute("SELECT nome FROM fornitori WHERE id = ?",
                                 (fid_forn,)).fetchone()["nome"] if fid_forn else None
        for r in f["righe"]:
            if not (r.get("descrizione") or r.get("codice") or r.get("importo")):
                continue
            um = unita(r.get("um"))
            art_id = None
            if r.get("codice"):
                art = conn.execute("SELECT * FROM articoli WHERE codice = ?", (r["codice"],)).fetchone()
                vuole = r.get("aggiorna") and tipo == "acquisto"
                if art is None and vuole and crea_articoli and um:
                    famiglia = "profilo" if um == "kg" else "accessorio" if um == "pz" else "altro"
                    art_id = conn.execute(
                        "INSERT INTO articoli (codice, descrizione, famiglia, um, fornitore_id) "
                        "VALUES (?,?,?,?,?)",
                        (r["codice"], r.get("descrizione") or "", famiglia, um, fid_forn)).lastrowid
                    esito["articoli_creati"] += 1
                    art = conn.execute("SELECT * FROM articoli WHERE id = ?", (art_id,)).fetchone()
                art_id = art["id"] if art else None
                # prezzo_db: scelta fatta nel popup (None = non aggiornare, valore = a mano)
                prezzo_db = r["prezzo_db"] if "prezzo_db" in r else r.get("prezzo")
                if art and vuole and aggiorna_prezzi and prezzo_db is not None and um:
                    gia = conn.execute(
                        "SELECT 1 FROM prezzi WHERE articolo_id = ? AND COALESCE(fornitore_id,0) = ? "
                        "AND valido_dal = ? AND abs(prezzo - ?) < 0.00001 AND um_prezzo = ?",
                        (art["id"], fid_forn or 0, f["data"], prezzo_db, um)).fetchone()
                    if not gia:
                        conn.execute(
                            "INSERT INTO prezzi (articolo_id, fornitore_id, prezzo, um_prezzo, "
                            "valido_dal, caricamento_id) VALUES (?,?,?,?,?,?)",
                            (art["id"], fid_forn, prezzo_db, um, f["data"], car))
                        esito["prezzi"] += 1
                if art and carico_magazzino and tipo == "acquisto" and r.get("quantita") and um:
                    try:
                        q = s.converti(r["quantita"], um, art["um"], art)
                        conn.execute(
                            "INSERT INTO movimenti (data, tipo, articolo_id, magazzino_id, quantita, "
                            "commessa_id, caricamento_id, note) VALUES (?,?,?,?,?,?,?,?)",
                            (f["data"], "carico", art["id"], s.assicura_magazzino(conn, carico_magazzino),
                             abs(q), commessa_id, car, f"Fattura {f['numero']} {nome_forn or ''}".strip()))
                        esito["carichi"] += 1
                    except ValueError:
                        esito["avvisi"].append(
                            f"{art['codice']}: non caricato in magazzino ({r.get('um')} -> {art['um']}: "
                            "manca peso o lunghezza barra).")
            conn.execute(
                "INSERT INTO righe_fattura (fattura_id, nr, codice, descrizione, quantita, um, "
                "prezzo_listino, sconto, prezzo, importo, iva_pct, articolo_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (fid, r.get("nr"), r.get("codice") or None, r.get("descrizione"), r.get("quantita"),
                 r.get("um"), r.get("prezzo_listino"), r.get("sconto"), r.get("prezzo"),
                 r.get("importo"), r.get("iva_pct"), art_id))
        etichetta = TIPI_DOCUMENTO.get(f.get("tipo_documento"), "Fattura")
        for sc in f.get("scadenze") or []:
            if sc.get("importo") is None or not sc.get("data"):
                continue
            mid = None
            if registra_bilancio and categoria_id:
                cat = conn.execute("SELECT tipo FROM categorie_bilancio WHERE id = ?",
                                   (categoria_id,)).fetchone()
                mid = conn.execute(
                    "INSERT INTO movimenti_bilancio (data, tipo, categoria_id, descrizione, importo, "
                    "controparte, commessa_id, metodo, pagato, data_pagamento, note, fattura_id, imponibile) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sc["data"], cat["tipo"], categoria_id, f"{etichetta} {f['numero']} del "
                     f"{datetime.fromisoformat(f['data']).strftime('%d/%m/%Y')}", abs(sc["importo"]),
                     contro.get("nome"), commessa_id, sc.get("modalita") or None,
                     1 if (sc["data"] in pagati or round(abs(sc["importo"]), 2) in pagati_simili) else 0,
                     pagati.pop(sc["data"], None) or pagati_simili.pop(round(abs(sc["importo"]), 2), None),
                     f"fattura:{fid}", fid, 0)).lastrowid
            conn.execute("INSERT INTO scadenze_fattura (fattura_id, data, importo, modalita, iban, "
                         "movimento_id) VALUES (?,?,?,?,?,?)",
                         (fid, sc["data"], sc["importo"], sc.get("modalita"), sc.get("iban"), mid))
            esito["scadenze"] += 1
        from .gestione import imposta_imponibile_fatture
        imposta_imponibile_fatture(conn, fid)
        if tipo_spesa == "generale" and ricorrente and registra_bilancio:
            esito["ricorrente"] = _lega_ricorrente(conn, fid, ricorrente, categoria_id, contro.get("nome"), f["data"])
            esito["ricorrente_nuova"] = not ricorrente.get("id")
        if pagati:
            esito["avvisi"].append("Alcuni pagamenti già registrati avevano una scadenza che non c'è più: "
                                   "controlla le scadenze di questa fattura nel Bilancio.")
        # dati della ditta ancora vuoti: si salvano quelli confermati con la spunta nell'anteprima
        for chiave, valore in (dati_ditta or {}).items():
            if chiave in {k for _, k, _ in CONTROLLO_DITTA} and valore and not impostazione(conn, chiave):
                conn.execute("INSERT INTO impostazioni (chiave, valore) VALUES (?,?) ON CONFLICT(chiave) "
                             "DO UPDATE SET valore = excluded.valore", (chiave, valore))
        # senza anteprima (import automatico): la prima fattura d'acquisto insegna la partita IVA della ditta
        if dati_ditta is None and not impostazione(conn, "ditta_piva"):
            mia = f["cessionario"] if tipo == "acquisto" else f["cedente"]
            if mia.get("piva"):
                conn.execute("INSERT INTO impostazioni (chiave, valore) VALUES (?,?) ON CONFLICT(chiave) DO UPDATE SET valore = excluded.valore", ("ditta_piva", mia["piva"]))
                conn.execute("INSERT INTO impostazioni (chiave, valore) VALUES (?,?) ON CONFLICT(chiave) DO UPDATE SET valore = excluded.valore", ("ditta_nome", mia.get("nome") or ""))
        if sostituisci_id:      # la fattura aggiornata tiene i suoi collegamenti
            conn.execute("UPDATE fatture_collegate SET fattura_id = ? WHERE fattura_id = ?", (fid, sostituisci_id))
            conn.execute("UPDATE fatture_collegate SET collegata_id = ? WHERE collegata_id = ?", (fid, sostituisci_id))
        if collega and collega.get("collegata_id"):
            collega_fattura(conn, fid, int(collega["collegata_id"]), collega.get("tipo") or "integrazione",
                            stessa_commessa=collega.get("stessa_commessa", True), salva=False)
            esito["collegata"] = True
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    esito["id"] = fid
    return esito


# ===================================================================== spesa generale o materiale

TIPI_SPESA = {"materiale": "Materiali e lavorazioni", "generale": "Spesa generale"}

# parole che fanno pensare a una spesa generale -> (categoria, gruppo) del Bilancio
_SPESE_GENERALI = [
    (r"energia elettrica|\belettric|\bluce\b|\bkwh\b|\benel\b|\bpod\b", "Energia elettrica", "Servizi"),
    (r"\bgas\b|\bmetano\b|\bsmc\b|\bpdr\b", "Gas / riscaldamento", "Servizi"),
    (r"acquedott|servizio idrico|\bacqua\b|depurazion|fognatur", "Acqua", "Servizi"),
    (r"telefon|\binternet\b|\bfibra\b|\btim\b|vodafone|fastweb|wind ?tre|iliad|telecom|\bsim\b", "Telefono e internet", "Servizi"),
    (r"locazion|affitto|canone di loc|pigione", "Affitto", "Godimento beni di terzi"),
    (r"\btari\b|rifiuti urbani", "Rifiuti (TARI)", "Imposte e tasse"),
    (r"assicuraz|polizza|premio assic", "Assicurazione RC aziendale", "Servizi"),
    (r"carburant|gasolio|benzina|\bdiesel\b", "Carburante", "Mezzi"),
    (r"software|abbonament|licenz|hosting|\bdominio\b|\bcloud\b", "Software e abbonamenti", "Servizi"),
    (r"commercialist|consulenz|tenuta contabil|elaborazione (paghe|cedolini)", "Commercialista / consulenze",
     "Servizi"),
]
_UM_SERVIZI = {"", "kwh", "kw", "smc", "mc", "m3", "gg", "giorni", "mese", "mesi", "anno", "nr mesi", "ore", "h"}
_PERIODO = re.compile(r"(?:data inizio:?|dal)\s*(\d{2}/\d{2}/\d{4}).{0,40}?(?:data fine:?|al)\s*(\d{2}/\d{2}/\d{4})", re.I)


def riconosci_spesa(f: dict) -> dict:
    """Guarda fornitore e righe: e' una spesa generale (bolletta, affitto...) o un acquisto di materiale?
    Ritorna {'tipo': 'generale'|'materiale', 'categoria': nome o None, 'frequenza': mesi}."""
    nome = (f.get("cedente") or {}).get("nome") or ""
    righe = [r for r in f.get("righe") or [] if r.get("descrizione") or r.get("codice")]
    testo = " ".join(r.get("descrizione") or "" for r in righe)
    punti: dict[str, int] = {}
    for regola, cat, _ in _SPESE_GENERALI:
        n = len(re.findall(regola, testo, re.I)) + 5 * len(re.findall(regola, nome, re.I))
        if n:
            punti[cat] = punti.get(cat, 0) + n
    # righe di merce: quantita' con un'unita' "da magazzino" (pz, kg, mq...), non kWh, Smc, giorni
    merce = sum(1 for r in righe if r.get("quantita") and (r.get("codice") or (
        (r.get("um") or "").strip().lower().rstrip(".") not in _UM_SERVIZI)))
    materiale = bool(righe) and merce / len(righe) > 0.3
    categoria = max(punti, key=punti.get) if punti else None
    # righe di materiale con codice e quantita': conta solo un nome del fornitore molto chiaro
    if materiale and not any(re.search(r, nome, re.I) for r, _, _ in _SPESE_GENERALI):
        categoria = None
    return {"tipo": "generale" if categoria else "materiale", "categoria": categoria,
            "frequenza": frequenza_spesa(f)}


def frequenza_spesa(f: dict) -> int:
    """Ogni quanti mesi arriva: dal periodo scritto nelle righe (es. 01/09 - 31/10 = bimestrale)."""
    inizi, fini = [], []
    for r in f.get("righe") or []:
        for a, z in _PERIODO.findall(r.get("descrizione") or ""):
            try:
                inizi.append(datetime.strptime(a, "%d/%m/%Y").date())
                fini.append(datetime.strptime(z, "%d/%m/%Y").date())
            except ValueError:
                pass
    if not inizi:
        return 1
    mesi = max(1, round(((max(fini) - min(inizi)).days + 1) / 30.4))
    return min(b.FREQUENZE, key=lambda k: abs(k - mesi))


def tipo_spesa_proposto(conn, f: dict, tipo: str) -> dict | None:
    """Solo per gli acquisti: prima la scelta fatta l'ultima volta per lo stesso fornitore, poi le parole."""
    if tipo != "acquisto":
        return None
    prop = riconosci_spesa(f)
    forn = trova_fornitore(conn, f["cedente"])
    if forn is not None and forn["tipo_spesa"]:
        prop["ricordato"] = True
        prop["tipo"] = forn["tipo_spesa"]
    else:
        prop["ricordato"] = False
    return prop


def categorie_abituali(conn, tipo: str, contro: dict, soggetto_id: int | None = None) -> list[sqlite3.Row]:
    """Le categorie gia' usate per questo fornitore/cliente (le impara dalle sue fatture), le piu' usate prima."""
    campo = "fornitore_id" if tipo == "acquisto" else "cliente_id"
    cond, par = stessa_controparte(contro, "f.")
    return conn.execute(
        f"SELECT cb.id, cb.nome, cb.gruppo, COUNT(*) AS n FROM fatture f JOIN categorie_bilancio cb ON cb.id = f.categoria_id "
        f"WHERE f.tipo = ? AND (f.{campo} = ? OR {cond}) "
        "GROUP BY cb.id ORDER BY n DESC, MAX(f.id) DESC",
        (tipo, soggetto_id or -1, *par)).fetchall()


def ricorrente_per(conn, controparte: str | None, categoria_id: int | None):
    """La spesa ricorrente che questa fattura conferma: stesso fornitore, altrimenti stessa categoria senza fornitore."""
    if controparte:
        r = conn.execute("SELECT * FROM voci_ricorrenti WHERE attiva = 1 AND lower(trim(controparte)) = "
                         "lower(trim(?)) ORDER BY id DESC LIMIT 1", (controparte,)).fetchone()
        if r:
            return r
    if categoria_id:
        return conn.execute("SELECT * FROM voci_ricorrenti WHERE attiva = 1 AND categoria_id = ? AND "
                            "COALESCE(controparte, '') = '' ORDER BY id DESC LIMIT 1", (categoria_id,)).fetchone()
    return None


def stime_da_sostituire(conn, rid: int, date_rif: list[str]) -> list[dict]:
    """Le uscite previste (stime) della ricorrente vicine alle scadenze della fattura: la fattura le sostituisce."""
    date_ok = [date.fromisoformat(d) for d in date_rif if d]
    if not date_ok:
        return []
    from datetime import timedelta
    dal = (min(date_ok) - timedelta(days=45)).isoformat()
    al = (max(date_ok) + timedelta(days=45)).isoformat()
    return [dict(r) for r in conn.execute(
        "SELECT m.*, c.nome AS categoria FROM movimenti_bilancio m LEFT JOIN categorie_bilancio c "
        "ON c.id = m.categoria_id WHERE m.ricorrente_id = ? AND m.fattura_id IS NULL AND m.data BETWEEN ? AND ? "
        "ORDER BY m.data", (rid, dal, al))]


def _lega_ricorrente(conn, fid: int, ricorrente: dict, categoria_id: int | None, contro_nome: str | None,
                     fattura_data: str) -> int | None:
    """Collega le uscite della fattura alla spesa ricorrente (o la crea). Le uscite diventano importi veri,
    cosi' la stima delle prossime bollette impara. Non salva: lo fa chi chiama."""
    rid = ricorrente.get("id")
    movs = conn.execute("SELECT id, data, importo FROM movimenti_bilancio WHERE fattura_id = ? ORDER BY data",
                        (fid,)).fetchall()
    if not rid:
        if not ricorrente.get("nuova") or not categoria_id or not movs:
            return None
        prima = date.fromisoformat(movs[0]["data"])
        cat = conn.execute("SELECT nome FROM categorie_bilancio WHERE id = ?", (categoria_id,)).fetchone()
        rid = conn.execute(
            "INSERT INTO voci_ricorrenti (descrizione, categoria_id, importo, frequenza, giorno, dal, "
            "controparte, variabile) VALUES (?,?,?,?,?,?,?,1)",
            (f"{cat['nome'] if cat else 'Spesa'} – {contro_nome or ''}".strip(" –"), categoria_id,
             round(sum(m["importo"] for m in movs), 2), int(ricorrente.get("frequenza") or 1),
             prima.day, prima.replace(day=1).isoformat(), contro_nome)).lastrowid
    for m in movs:
        conn.execute("UPDATE movimenti_bilancio SET ricorrente_id = ?, da_confermare = 0 WHERE id = ? AND NOT EXISTS "
                     "(SELECT 1 FROM movimenti_bilancio x WHERE x.ricorrente_id = ? AND x.data = ? AND x.id <> ?)",
                     (rid, m["id"], rid, m["data"], m["id"]))
    return rid


def cambia_tipo_spesa(conn, fid: int, tipo_spesa: str, *, categoria_id: int | None = None,
                      ricorrente: dict | None = None) -> dict:
    """Riclassifica una fattura gia' in archivio. Diventando spesa generale perde prezzi e carichi
    di magazzino (gli articoli restano); con `ricorrente` aggiorna o crea la spesa ricorrente."""
    if tipo_spesa not in TIPI_SPESA:
        raise ValueError("Tipo di spesa non valido.")
    fa = conn.execute("SELECT * FROM fatture WHERE id = ?", (fid,)).fetchone()
    if fa is None or fa["tipo"] != "acquisto":
        raise ValueError("Solo le fatture d'acquisto hanno un tipo di spesa.")
    esito = {"prezzi": 0, "carichi": 0, "stime": 0, "ricorrente": None}
    if tipo_spesa == "generale" and fa["caricamento_id"]:
        esito["prezzi"] = conn.execute("DELETE FROM prezzi WHERE caricamento_id = ?", (fa["caricamento_id"],)).rowcount
        esito["carichi"] = conn.execute("DELETE FROM movimenti WHERE caricamento_id = ?",
                                        (fa["caricamento_id"],)).rowcount
    conn.execute("UPDATE fatture SET tipo_spesa = ? WHERE id = ?", (tipo_spesa, fid))
    if fa["fornitore_id"]:
        conn.execute("UPDATE fornitori SET tipo_spesa = ? WHERE id = ?", (tipo_spesa, fa["fornitore_id"]))
    if categoria_id and categoria_id != fa["categoria_id"]:
        conn.execute("UPDATE fatture SET categoria_id = ? WHERE id = ?", (categoria_id, fid))
        conn.execute("UPDATE movimenti_bilancio SET categoria_id = ? WHERE fattura_id = ?", (categoria_id, fid))
    if tipo_spesa == "generale" and ricorrente:
        if ricorrente.get("id"):
            date_rif = [r["data"] for r in conn.execute("SELECT data FROM movimenti_bilancio WHERE fattura_id = ?", (fid,))]
            for st in stime_da_sostituire(conn, int(ricorrente["id"]), date_rif):
                if not st["pagato"]:
                    conn.execute("DELETE FROM movimenti_bilancio WHERE id = ?", (st["id"],))
                    esito["stime"] += 1
        esito["ricorrente"] = _lega_ricorrente(conn, fid, ricorrente, categoria_id or fa["categoria_id"],
                                               fa["controparte"], fa["data"])
    if tipo_spesa == "materiale":
        conn.execute("UPDATE movimenti_bilancio SET ricorrente_id = NULL WHERE fattura_id = ?", (fid,))
    conn.commit()
    return esito


# ===================================================================== fatture collegate

def collega_fattura(conn, fid: int, collegata_id: int, tipo: str = "integrazione", *,
                    stessa_commessa: bool = True, salva: bool = True) -> None:
    """Lega la fattura `fid` a quella precedente `collegata_id` (integrazione, nota di credito, saldo...).
    Con stessa_commessa, se la nuova non ha commessa prende quella della precedente."""
    if fid == collegata_id:
        raise ValueError("Una fattura non si può collegare a se stessa.")
    if tipo not in TIPI_COLLEGAMENTO:
        raise ValueError("Tipo di collegamento non valido.")
    if conn.execute("SELECT 1 FROM fatture_collegate WHERE fattura_id = ? AND collegata_id = ?",
                    (collegata_id, fid)).fetchone():
        raise ValueError("Le due fatture sono già collegate nell'altro verso.")
    conn.execute("INSERT INTO fatture_collegate (fattura_id, collegata_id, tipo) VALUES (?,?,?) "
                 "ON CONFLICT(fattura_id, collegata_id) DO UPDATE SET tipo = excluded.tipo", (fid, collegata_id, tipo))
    if stessa_commessa:
        madre = conn.execute("SELECT commessa_id FROM fatture WHERE id = ?", (collegata_id,)).fetchone()
        if madre and madre["commessa_id"]:
            conn.execute("UPDATE fatture SET commessa_id = ? WHERE id = ? AND commessa_id IS NULL",
                         (madre["commessa_id"], fid))
    if salva:
        conn.commit()


def scollega_fattura(conn, link_id: int) -> None:
    conn.execute("DELETE FROM fatture_collegate WHERE id = ?", (link_id,))
    conn.commit()


def collegamenti(conn, fid: int) -> dict:
    """Le fatture a cui questa si riferisce e quelle che si riferiscono a questa."""
    sel = ("SELECT l.id AS link_id, l.tipo AS tipo_collegamento, f.id, f.numero, f.data, f.tipo_documento, "
           "f.totale, f.imponibile FROM fatture_collegate l JOIN fatture f ON f.id = l.{} WHERE l.{} = ? ORDER BY f.data")
    return {"precedenti": conn.execute(sel.format("collegata_id", "fattura_id"), (fid,)).fetchall(),
            "successive": conn.execute(sel.format("fattura_id", "collegata_id"), (fid,)).fetchall()}


def catena(conn, fid: int) -> list[sqlite3.Row]:
    """Tutte le fatture dello stesso lavoro (collegate tra loro in qualsiasi verso), in ordine di data."""
    visti, da_fare = set(), [fid]
    while da_fare:
        x = da_fare.pop()
        if x in visti:
            continue
        visti.add(x)
        for r in conn.execute("SELECT fattura_id, collegata_id FROM fatture_collegate "
                              "WHERE fattura_id = ? OR collegata_id = ?", (x, x)):
            da_fare += [r[0], r[1]]
    if len(visti) <= 1:
        return []
    return conn.execute(f"SELECT id, numero, data, tipo_documento, imponibile, totale FROM fatture "
                        f"WHERE id IN ({','.join('?' * len(visti))}) ORDER BY data, id", list(visti)).fetchall()


def citata(conn, f: dict, tipo: str) -> sqlite3.Row | None:
    """La fattura in archivio che questa cita (DatiFattureCollegate), stessa controparte."""
    contro = f["cedente"] if tipo == "acquisto" else f["cessionario"]
    for c in f.get("cita") or []:
        cond, par = stessa_controparte(contro)
        r = conn.execute(f"SELECT * FROM fatture WHERE tipo = ? AND TRIM(numero) = TRIM(?) AND {cond} "
                         "ORDER BY (data = ?) DESC LIMIT 1",
                         (tipo, c["numero"], *par, c.get("data") or "")).fetchone()
        if r:
            return r
    return None


def elimina(conn, fid: int, *, tieni_pagati: bool = False) -> None:
    """Toglie la fattura con tutto quello che ha creato: prezzi, carichi di magazzino, voci del Bilancio.
    Con tieni_pagati i pagamenti gia' fatti restano nel Bilancio come voci a mano (senza la fattura)."""
    if tieni_pagati:
        conn.execute("UPDATE scadenze_fattura SET movimento_id = NULL WHERE fattura_id = ? AND movimento_id IN "
                     "(SELECT id FROM movimenti_bilancio WHERE pagato = 1)", (fid,))
        conn.execute("UPDATE movimenti_bilancio SET fattura_id = NULL, note = NULL WHERE fattura_id = ? AND pagato = 1",
                     (fid,))
    _togli(conn, fid, anche_pagati=True)
    conn.execute("DELETE FROM movimenti_bilancio WHERE fattura_id = ?", (fid,))
    conn.execute("DELETE FROM fatture_collegate WHERE fattura_id = ? OR collegata_id = ?", (fid, fid))
    conn.commit()


def _togli(conn, fid: int, anche_pagati: bool) -> None:
    fa = conn.execute("SELECT * FROM fatture WHERE id = ?", (fid,)).fetchone()
    if fa is None:
        return
    for sc in conn.execute("SELECT movimento_id FROM scadenze_fattura WHERE fattura_id = ?", (fid,)).fetchall():
        if sc["movimento_id"]:
            conn.execute("DELETE FROM movimenti_bilancio WHERE id = ?" + ("" if anche_pagati else " AND pagato = 0"),
                         (sc["movimento_id"],))
    if fa["caricamento_id"]:
        conn.execute("DELETE FROM prezzi WHERE caricamento_id = ?", (fa["caricamento_id"],))
        conn.execute("DELETE FROM movimenti WHERE caricamento_id = ?", (fa["caricamento_id"],))
    conn.execute("DELETE FROM righe_fattura WHERE fattura_id = ?", (fid,))
    conn.execute("DELETE FROM scadenze_fattura WHERE fattura_id = ?", (fid,))
    conn.execute("DELETE FROM fatture WHERE id = ?", (fid,))
    if fa["caricamento_id"]:
        conn.execute("DELETE FROM caricamenti WHERE id = ?", (fa["caricamento_id"],))


# ===================================================================== consultazione

_STATO = ("(SELECT CASE WHEN COUNT(*) = 0 THEN NULL WHEN SUM(COALESCE(m.pagato,0)) = COUNT(*) "
          "THEN 'pagata' WHEN SUM(COALESCE(m.pagato,0)) > 0 THEN 'parziale' ELSE 'da pagare' END "
          "FROM scadenze_fattura sf LEFT JOIN movimenti_bilancio m ON m.id = sf.movimento_id "
          "WHERE sf.fattura_id = f.id)")


def elenco(conn, *, tipo: str = "", anno: int | None = None, q: str = "", stato: str = "",
           commessa_id: int | None = None, categoria: int | str | None = None) -> list[sqlite3.Row]:
    sql = (f"SELECT f.*, {_STATO} AS stato, c.numero AS commessa, cb.nome AS categoria, "
           "(SELECT COUNT(*) FROM fatture_collegate l WHERE l.fattura_id = f.id OR l.collegata_id = f.id) AS n_collegate, "
           "(SELECT MIN(data) FROM scadenze_fattura WHERE fattura_id = f.id) AS scadenza "
           "FROM fatture f LEFT JOIN commesse c ON c.id = f.commessa_id "
           "LEFT JOIN categorie_bilancio cb ON cb.id = f.categoria_id WHERE 1=1")
    par: list = []
    if tipo:
        sql += " AND f.tipo = ?"
        par.append(tipo)
    if anno:
        sql += " AND substr(f.data,1,4) = ?"
        par.append(str(anno))
    if q:
        sql += (" AND (f.numero LIKE ? OR f.controparte LIKE ? OR f.controparte_piva LIKE ? "
                "OR EXISTS (SELECT 1 FROM righe_fattura r WHERE r.fattura_id = f.id "
                "AND (r.codice LIKE ? OR r.descrizione LIKE ?)))")
        par += [f"%{q}%"] * 5
    if commessa_id:
        sql += " AND f.commessa_id = ?"
        par.append(commessa_id)
    if isinstance(categoria, str) and categoria.startswith("g:"):     # tutta una macro-voce
        sql += " AND cb.gruppo = ?"
        par.append(categoria[2:])
    elif categoria:
        sql += " AND f.categoria_id = ?"
        par.append(categoria)
    righe = conn.execute(sql + " ORDER BY f.data DESC, f.id DESC", par).fetchall()
    if stato:
        righe = [r for r in righe if (r["stato"] or "") == stato or
                 (stato == "aperta" and r["stato"] in ("da pagare", "parziale"))]
    return righe


def segno(f) -> int:
    return -1 if f["tipo_documento"] == "TD04" else 1


def totali(righe) -> dict:
    t = {"acquisto": 0.0, "vendita": 0.0, "n": len(righe)}
    for r in righe:
        t[r["tipo"]] += segno(r) * (r["totale"] or 0)
    return t


def dettaglio(conn, fid: int):
    fa = conn.execute("SELECT f.*, c.numero AS commessa, cb.nome AS categoria FROM fatture f "
                      "LEFT JOIN commesse c ON c.id = f.commessa_id "
                      "LEFT JOIN categorie_bilancio cb ON cb.id = f.categoria_id WHERE f.id = ?",
                      (fid,)).fetchone()
    if fa is None:
        return None, [], []
    righe = conn.execute("SELECT r.*, a.um AS articolo_um FROM righe_fattura r "
                         "LEFT JOIN articoli a ON a.id = r.articolo_id WHERE r.fattura_id = ? ORDER BY r.id",
                         (fid,)).fetchall()
    scad = conn.execute("SELECT sf.*, m.pagato, m.data_pagamento FROM scadenze_fattura sf "
                        "LEFT JOIN movimenti_bilancio m ON m.id = sf.movimento_id "
                        "WHERE sf.fattura_id = ? ORDER BY sf.data", (fid,)).fetchall()
    return fa, righe, scad


def righe_excel(righe) -> list[dict]:
    return [{"tipo": r["tipo"], "documento": TIPI_DOCUMENTO.get(r["tipo_documento"], r["tipo_documento"]),
             "numero": r["numero"], "data": r["data"], "controparte": r["controparte"],
             "partita_iva": r["controparte_piva"], "imponibile": segno(r) * (r["imponibile"] or 0),
             "iva": segno(r) * (r["imposta"] or 0), "importo": segno(r) * (r["totale"] or 0),
             "scadenza": r["scadenza"], "stato": r["stato"], "commessa": r["commessa"],
             "categoria": r["categoria"]} for r in righe]


def fattura_vuota() -> dict:
    f = _vuota()
    f["formato"] = "Manuale"
    f["data"] = date.today().isoformat()
    return f
