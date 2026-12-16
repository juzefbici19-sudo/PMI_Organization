"""Report da stampare (PDF dal browser) o scaricare in Excel: andamento del periodo e commesse."""
from __future__ import annotations

import io

from . import bilancio as b
from . import commesse as cm
from . import gestione as ge

# colonne che in Excel diventano importi in euro
EURO = {"ricavi", "costi", "margine", "imponibile", "iva", "importo", "valore", "valore_previsto",
        "costi_previsti", "margine_previsto", "fatturato", "costi_a_oggi", "margine_a_oggi", "scostamento",
        "diretti", "indiretti", "contribuzione", "da_fatturare", "incassato", "da_incassare", "valore_eur", "prezzo"}
PCT = {"margine_pct", "margine_previsto_pct", "margine_a_oggi_pct"}


def excel(fogli: list[tuple[str, list[dict]]]) -> bytes:
    """Una cartella Excel con un foglio per ogni (titolo, righe): intestazioni in grassetto, importi in euro."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    for titolo, righe in fogli:
        ws = wb.create_sheet(titolo[:31])
        if not righe:
            ws.append(["Nessun dato"])
            continue
        colonne = list(righe[0].keys())
        ws.append([c.replace("_", " ").capitalize() for c in colonne])
        for cella in ws[1]:
            cella.font = Font(bold=True, color="FFFFFF")
            cella.fill = PatternFill("solid", fgColor="1F4E79")
        for r in righe:
            ws.append([r.get(k) for k in colonne])
        for i, k in enumerate(colonne, start=1):
            lettera = get_column_letter(i)
            larghezza = max([len(str(k))] + [len(str(r.get(k) or "")) for r in righe[:300]])
            ws.column_dimensions[lettera].width = min(48, max(10, larghezza + 2))
            formato = '#,##0.00 "€"' if k in EURO else ('0.0"%"' if k in PCT else None)
            if formato:
                for riga in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    riga[0].number_format = formato
        ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------ periodo

def periodo(conn, dal: str, al: str, **filtri) -> dict:
    """Tutto quello che serve al report del periodo, con gli stessi filtri del Riepilogo."""
    rie = ge.riepilogo(conn, dal, al, **filtri)
    margini = ge.margini_per_gruppo(conn, dal, al, **filtri)
    voci = ge.movimenti(conn, dal, al, **filtri)
    ids = {r["commessa_id"] for r in voci if r["commessa_id"]}
    commesse_periodo = [r for r in commesse(conn, "tutte") if r["id"] in ids]
    return {"dal": dal, "al": al, "kpi": rie["kpi"], "mesi": rie["mesi"], "margini": margini, "voci": voci,
            "commesse": commesse_periodo}


def periodo_excel(dati: dict) -> bytes:
    k = dati["kpi"]
    sintesi = [{"voce": n, "valore_eur": v} for n, v in [
        ("Ricavi (senza IVA)", k["ricavi_netto"]), ("Ricavi con IVA", k["ricavi_lordo"]),
        ("Costi totali", k["costi"]), ("di cui diretti", k["costi_diretti"]), ("di cui generali", k["costi_indiretti"]),
        ("Margine", k["margine"]), ("Crediti da incassare", k["crediti"]), ("di cui scaduti", k["crediti_scaduti"]),
        ("Debiti da pagare", k["debiti"]), ("di cui scaduti", k["debiti_scaduti"])]]
    sintesi.insert(0, {"voce": f"Periodo dal {_it(dati['dal'])} al {_it(dati['al'])}", "valore_eur": None})
    mesi = [{"mese": m["mese"], "ricavi": m["ricavi"], "costi": m["costi"], "margine": m["ricavi"] - m["costi"]}
            for m in dati["mesi"]]
    gruppi = [{"gruppo": g["nome"], "ricavi": g["ricavi"], "diretti": g["diretti"], "indiretti": g["indiretti"],
               "margine": g["margine"], "margine_pct": g["margine_pct"]} for g in dati["margini"]["gruppi"]]
    return excel([("Sintesi", sintesi), ("Mesi", mesi), ("Gruppi di lavoro", gruppi),
                  ("Commesse", [_riga_commessa(r) for r in dati["commesse"]]),
                  ("Voci", b.righe_excel(dati["voci"]))])


# ------------------------------------------------------------------ commesse

def commesse(conn, stato: str | None = "aperte", q: str | None = None) -> list[dict]:
    """Elenco commesse con previsto e consuntivo a confronto."""
    out = []
    for r in cm.elenco(conn, None if stato in (None, "", "tutte") else stato, q):
        p = cm.conto_economico(conn, r["id"])["previsto"]
        costi_prev = p["costi"] if (p["materiali"] is not None or p["manodopera"]) else None
        marg_prev = (r["valore_previsto"] - (costi_prev or 0)) if r["valore_previsto"] else None
        out.append({**r, "costi_previsti": costi_prev, "margine_previsto": marg_prev,
                    "margine_previsto_pct": marg_prev / r["valore_previsto"] * 100 if marg_prev is not None else None,
                    "margine_a_oggi_pct": r["margine"] / r["ricavi"] * 100 if r["margine"] is not None and r["ricavi"] else None,
                    "da_fatturare": max(0.0, (r["valore_previsto"] or 0) - r["ricavi"]) if r["valore_previsto"] else None})
    return out


def _riga_commessa(r: dict) -> dict:
    return {"numero": r["numero"], "cliente": r["cliente"], "lavoro": r["descrizione"],
            "stato": cm.NOMI_STATI.get(r["stato"], r["stato"]), "gruppo": r["gruppo_lavoro"],
            "valore_previsto": r["valore_previsto"], "costi_previsti": r["costi_previsti"],
            "margine_previsto": r["margine_previsto"], "margine_previsto_pct": r["margine_previsto_pct"],
            "fatturato": r["ricavi"], "costi_a_oggi": r["costi"], "margine_a_oggi": r["margine"],
            "margine_a_oggi_pct": r["margine_a_oggi_pct"], "da_fatturare": r["da_fatturare"]}


def commesse_excel(righe: list[dict]) -> bytes:
    return excel([("Commesse", [_riga_commessa(r) for r in righe])])


def _it(d: str) -> str:
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else d or ""
