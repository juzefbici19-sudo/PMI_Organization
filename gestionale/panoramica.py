"""Numeri e grafici della colonna "Panoramica" di Articoli e Magazzino: si leggono a colpo d'occhio
e ogni pezzo e' un filtro dell'elenco (link alla stessa pagina con il filtro gia' messo)."""
from __future__ import annotations

from datetime import date, timedelta

from . import bilancio as b
from . import magazzino as mg
from . import servizi as s

ETICHETTE_FAMIGLIA = {"profilo": "Profili", "accessorio": "Accessori", "guarnizione": "Guarnizioni",
                      "riempimento": "Vetri e riempimenti", "altro": "Altro"}


def _fette_famiglie(voci: dict[str, float]) -> list[dict]:
    """Anello per famiglia: le famiglie sono poche (5), quindi ognuna ha la sua fetta e il suo colore fisso."""
    tot = sum(v for v in voci.values() if v > 0)
    out, inizio = [], 0.0
    for i, fam in enumerate(ETICHETTE_FAMIGLIA):
        v = voci.get(fam, 0)
        if v <= 0 or not tot:
            continue
        pct = v / tot * 100
        out.append({"chiave": fam, "nome": ETICHETTE_FAMIGLIA[fam], "valore": v, "pct": pct, "inizio": inizio,
                    "colore": b.GRIGIO_ALTRO if fam == "altro" else b.COLORI_FETTE[i % len(b.COLORI_FETTE)]})
        inizio += pct
    return out


def articoli(conn) -> dict:
    attivi = conn.execute("SELECT COUNT(*) FROM articoli WHERE attivo = 1").fetchone()[0]
    per_fam = dict(conn.execute("SELECT famiglia, COUNT(*) FROM articoli WHERE attivo = 1 GROUP BY famiglia"))
    senza_prezzo = conn.execute(
        "SELECT COUNT(*) FROM articoli a WHERE a.attivo = 1 AND NOT EXISTS "
        "(SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id)").fetchone()[0]
    senza_ricarico = conn.execute("SELECT COUNT(*) FROM articoli WHERE attivo = 1 AND ricarico_tipo IS NULL"
                                  ).fetchone()[0]
    un_anno_fa = (date.today() - timedelta(days=365)).isoformat()
    prezzo_vecchio = conn.execute(
        "SELECT COUNT(*) FROM articoli a WHERE a.attivo = 1 AND EXISTS (SELECT 1 FROM prezzi p WHERE "
        "p.articolo_id = a.id) AND NOT EXISTS (SELECT 1 FROM prezzi p WHERE p.articolo_id = a.id "
        "AND p.valido_dal >= ?)", (un_anno_fa,)).fetchone()[0]
    fornitori = conn.execute("SELECT COUNT(DISTINCT fornitore_id) FROM prezzi WHERE fornitore_id IS NOT NULL"
                             ).fetchone()[0]
    return {"attivi": attivi, "fornitori": fornitori, "fette": _fette_famiglie(per_fam),
            "completezza": [
                {"nome": "Con prezzo d'acquisto", "n": attivi - senza_prezzo, "filtro": None},
                {"nome": "Senza prezzo", "n": senza_prezzo, "filtro": {"prezzo": "manca"}, "avviso": True},
                {"nome": "Senza ricarico di vendita", "n": senza_ricarico, "filtro": {"ricarico": "manca"},
                 "avviso": True},
                {"nome": "Prezzo più vecchio di un anno", "n": prezzo_vecchio, "filtro": {"prezzo": "vecchio"},
                 "avviso": True}]}


def magazzino(conn) -> dict:
    giac = mg.giacenze_totali(conn)
    valore_fam: dict[str, float] = {}
    valore, senza_valore = 0.0, 0
    for a in conn.execute("SELECT * FROM articoli").fetchall():
        q = giac.get(a["id"], 0.0)
        if q <= 1e-9:
            continue
        _, v = s.valore(conn, a, q)
        if v is None:
            senza_valore += 1
            continue
        valore += v
        valore_fam[a["famiglia"]] = valore_fam.get(a["famiglia"], 0.0) + v
    righe = mg.disponibilita(conn)
    stato = {"negativo": sum(1 for r in righe if r["giacenza"] < -1e-9),
             "da_ordinare": sum(1 for r in righe if r["da_ordinare"] > 1e-9),
             "sotto_scorta": sum(1 for r in righe if r["sotto_scorta"]),
             "impegnati": sum(1 for r in righe if r["impegnato"] > 1e-9)}
    # movimenti delle ultime 8 settimane (da lunedi' a domenica), carichi e scarichi
    lun = date.today() - timedelta(days=date.today().weekday())
    settimane = []
    for i in range(7, -1, -1):
        dal = lun - timedelta(weeks=i)
        al = dal + timedelta(days=6)
        r = conn.execute("SELECT SUM(quantita > 0), SUM(quantita < 0) FROM movimenti "
                         "WHERE data BETWEEN ? AND ? AND tipo <> 'trasferimento'",
                         (dal.isoformat(), al.isoformat())).fetchone()
        settimane.append({"dal": dal.isoformat(), "al": al.isoformat(), "carichi": r[0] or 0, "scarichi": r[1] or 0})
    massimo = max([w["carichi"] + w["scarichi"] for w in settimane] + [1])
    return {"valore": valore, "senza_valore": senza_valore, "fette": _fette_famiglie(valore_fam),
            "stato": stato, "settimane": settimane, "massimo": massimo,
            "articoli_in_giacenza": sum(1 for v in giac.values() if v > 1e-9)}
