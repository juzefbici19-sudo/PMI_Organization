"""Pannello "Da tenere d'occhio" a sinistra: scaduti, scadenze vicine, magazzino, commesse e preventivi."""
from __future__ import annotations

from datetime import date, timedelta

from . import bilancio as b
from . import gestione as ge
from . import magazzino as mg

GIORNI_SCADENZE = 7
GIORNI_CONSEGNE = 14


def avvisi(conn) -> dict:
    oggi = date.today()
    o = oggi.isoformat()
    scaduti = ge.scaduti(conn)
    prossime = [r for r in b.scadenze(conn, (oggi + timedelta(days=GIORNI_SCADENZE)).isoformat(), o)]
    disp = mg.disponibilita(conn)
    consegne = conn.execute(
        "SELECT id, numero, cliente, stato, consegna_prevista FROM commesse WHERE consegna_prevista IS NOT NULL "
        "AND consegna_prevista <= ? AND stato IN ('accettata', 'produzione', 'posa') ORDER BY consegna_prevista",
        ((oggi + timedelta(days=GIORNI_CONSEGNE)).isoformat(),)).fetchall()
    preventivi = [dict(r) for r in conn.execute(
        "SELECT id, numero, cliente, date(data, '+' || validita_giorni || ' days') AS scade_il FROM preventivi p "
        "WHERE stato = 'inviato' AND date(data, '+' || validita_giorni || ' days') <= ? "
        "AND NOT EXISTS (SELECT 1 FROM preventivi r WHERE r.origine_id = p.id) ORDER BY scade_il",
        ((oggi + timedelta(days=GIORNI_SCADENZE)).isoformat(),))]
    out = {
        "scaduti_uscite": sum(r["importo"] for r in scaduti if r["tipo"] == "uscita"),
        "scaduti_entrate": sum(r["importo"] for r in scaduti if r["tipo"] == "entrata"),
        "n_scaduti": len(scaduti),
        "prossime": prossime[:5], "n_prossime": len(prossime),
        "prossime_uscite": sum(r["importo"] for r in prossime if r["tipo"] == "uscita"),
        "prossime_entrate": sum(r["importo"] for r in prossime if r["tipo"] == "entrata"),
        "sotto_scorta": sum(1 for r in disp if r["sotto_scorta"]),
        "da_ordinare": sum(1 for r in disp if r["da_ordinare"] > mg.EPS),
        "consegne": consegne[:5], "n_consegne": len(consegne),
        "preventivi": preventivi[:5], "n_preventivi": len(preventivi),
        "oggi": o,
    }
    out["totale"] = (out["n_scaduti"] + out["n_prossime"] + out["da_ordinare"] + out["n_consegne"]
                     + out["n_preventivi"])
    return out
