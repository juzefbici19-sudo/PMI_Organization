"""Ricerca globale (Ctrl+K): un solo campo per trovare articoli, fatture, clienti, fornitori, commesse,
preventivi e dipendenti. Cerca ogni parola scritta (in qualsiasi ordine) e mette prima chi inizia per il testo."""
from __future__ import annotations

import re

# gruppo -> (etichetta, SQL che ritorna id, titolo, sotto, testo in cui cercare, endpoint, nome parametro)
FONTI = {
    "articoli": ("Articoli",
                 "SELECT id, codice AS titolo, COALESCE(descrizione, '') AS sotto, "
                 "codice || ' ' || COALESCE(descrizione, '') || ' ' || COALESCE(gruppo, '') AS testo, "
                 "attivo FROM articoli", "articolo", "aid"),
    "fatture": ("Fatture",
                "SELECT id, (CASE tipo WHEN 'vendita' THEN 'Vendita ' ELSE 'Acquisto ' END) || numero AS titolo, "
                "COALESCE(controparte, '') || ' · ' || strftime('%d/%m/%Y', data) AS sotto, totale AS importo, "
                "numero || ' ' || COALESCE(controparte, '') || ' ' || COALESCE(controparte_piva, '') || ' ' || "
                "COALESCE(controparte_cf, '') AS testo, 1 AS attivo FROM fatture", "fattura", "fid"),
    "clienti": ("Clienti",
                "SELECT id, nome AS titolo, COALESCE(piva, cf, '') AS sotto, "
                "nome || ' ' || COALESCE(piva, '') || ' ' || COALESCE(cf, '') || ' ' || COALESCE(email, '') AS testo, "
                "1 AS attivo FROM clienti", "cliente", "cid"),
    "fornitori": ("Fornitori",
                  "SELECT id, nome AS titolo, COALESCE(piva, cf, '') AS sotto, "
                  "nome || ' ' || COALESCE(piva, '') || ' ' || COALESCE(cf, '') || ' ' || COALESCE(email, '') "
                  "AS testo, attivo FROM fornitori", "fornitore", "fid"),
    "commesse": ("Commesse",
                 "SELECT id, numero AS titolo, COALESCE(cliente, '') || CASE WHEN descrizione IS NOT NULL "
                 "THEN ' · ' || descrizione ELSE '' END AS sotto, "
                 "numero || ' ' || COALESCE(cliente, '') || ' ' || COALESCE(descrizione, '') || ' ' || "
                 "COALESCE(indirizzo, '') AS testo, stato NOT IN ('chiusa', 'annullata') AS attivo FROM commesse",
                 "commessa", "cid"),
    "preventivi": ("Preventivi",
                   "SELECT id, numero AS titolo, COALESCE(cliente, '') || CASE WHEN oggetto IS NOT NULL "
                   "THEN ' · ' || oggetto ELSE '' END AS sotto, "
                   "numero || ' ' || COALESCE(cliente, '') || ' ' || COALESCE(oggetto, '') || ' ' || "
                   "COALESCE(indirizzo, '') AS testo, stato IN ('bozza', 'inviato') AS attivo FROM preventivi",
                   "preventivo", "pid"),
    "dipendenti": ("Dipendenti",
                   "SELECT id, nome AS titolo, COALESCE(mansione, '') AS sotto, "
                   "nome || ' ' || COALESCE(mansione, '') AS testo, attivo FROM dipendenti", "dipendente", "did"),
}


def _parole(q: str) -> list[str]:
    return [p for p in re.split(r"\s+", (q or "").strip().lower()) if p][:6]


def _euro(x) -> str:
    return "€ " + f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _sotto(r) -> str:
    if "importo" in r.keys() and r["importo"] is not None:
        return f"{r['sotto']} · {_euro(r['importo'])}"
    return r["sotto"]


def _esc(p: str) -> str:
    """% e _ scritti dall'utente sono caratteri normali, non jolly."""
    return p.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def cerca(conn, q: str, per_gruppo: int = 5) -> list[dict]:
    """[{gruppo, etichetta, totale, risultati: [{id, titolo, sotto, endpoint, param, attivo}]}]"""
    parole = _parole(q)
    if not parole or len(" ".join(parole)) < 2:
        return []
    out = []
    for chiave, (etichetta, sql, endpoint, param) in FONTI.items():
        where = " AND ".join("LOWER(testo) LIKE ? ESCAPE '\\'" for _ in parole)
        par = [f"%{_esc(p)}%" for p in parole]
        inizio = _esc(parole[0])
        righe = conn.execute(
            f"SELECT *, COUNT(*) OVER () AS n FROM ({sql}) WHERE {where} "
            "ORDER BY attivo DESC, (LOWER(titolo) LIKE ? ESCAPE '\\') DESC, LENGTH(titolo), titolo LIMIT ?",
            par + [f"{inizio}%", per_gruppo]).fetchall()
        if righe:
            out.append({"gruppo": chiave, "etichetta": etichetta, "totale": righe[0]["n"],
                        "risultati": [{"id": r["id"], "titolo": r["titolo"], "sotto": _sotto(r),
                                       "endpoint": endpoint, "param": param, "attivo": bool(r["attivo"])}
                                      for r in righe]})
    return out
