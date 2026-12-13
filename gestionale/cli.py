"""Riga di comando del gestionale.  Esempi:

    python -m gestionale importa-distinta "input/Distinta materiale.pdf"
    python -m gestionale importa-listino listino.xlsx --valido-dal 2026-01-01 --fornitore "Original Systems"
    python -m gestionale carico R72C758 20 --magazzino SEDE --data 2026-10-01
    python -m gestionale inventario --data 2026-12-31 --excel output/inventario.xlsx
    python -m gestionale storico-prezzi R72C758
    python -m gestionale costo-commessa 2421/2026 --excel output/2421.xlsx
"""
from __future__ import annotations

import argparse
import sys

from . import servizi as s
from .db import connetti


def _tabella(righe: list[dict]) -> None:
    if not righe:
        print("(nessun dato)")
        return
    col = list(righe[0].keys())
    larg = {c: max(len(c), *(len(_fmt(r[c])) for r in righe)) for c in col}
    print("  ".join(c.ljust(larg[c]) for c in col))
    for r in righe:
        print("  ".join(_fmt(r[c]).ljust(larg[c]) for c in col))


def _fmt(v) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:,.3f}".rstrip("0").rstrip(".").replace(",", "X").replace(".", ",").replace("X", ".")
    return str(v)


def _totale(righe: list[dict]) -> None:
    tot = sum(r["valore"] or 0 for r in righe)
    mancanti = sum(1 for r in righe if r["valore"] is None)
    print(f"\nTotale valorizzato: € {_fmt(round(tot, 2))}")
    if mancanti:
        print(f"Attenzione: {mancanti} articoli senza prezzo valido a questa data.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gestionale", description="Gestionale PMI: inventario")
    ap.add_argument("--db", help="percorso del database (predefinito dati/gestionale.db)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("importa-distinta", help="importa una o piu' Distinte materiale PDF")
    p.add_argument("pdf", nargs="+")
    p.add_argument("--commessa", help="numero commessa, se diverso da 'Ns. rif.'")
    p.add_argument("--scarica-da", metavar="MAGAZZINO", help="scarica i materiali da questo magazzino")

    p = sub.add_parser("importa-listino", help="importa prezzi da CSV/Excel (codice, prezzo, um)")
    p.add_argument("file")
    p.add_argument("--valido-dal", required=True)
    p.add_argument("--fornitore")

    p = sub.add_parser("prezzo", help="aggiunge un prezzo a mano")
    p.add_argument("codice")
    p.add_argument("prezzo", type=float)
    p.add_argument("um", help="pz, m, kg, m2, barre")
    p.add_argument("--valido-dal", required=True)
    p.add_argument("--fornitore")

    for nome in ("carico", "scarico"):
        p = sub.add_parser(nome, help=f"{nome} di magazzino")
        p.add_argument("codice")
        p.add_argument("quantita", type=float)
        p.add_argument("--magazzino", required=True)
        p.add_argument("--data")
        p.add_argument("--commessa")
        p.add_argument("--note")

    p = sub.add_parser("trasferisci", help="sposta materiale tra magazzini")
    p.add_argument("codice")
    p.add_argument("quantita", type=float)
    p.add_argument("--da", required=True)
    p.add_argument("--a", required=True)
    p.add_argument("--data")

    p = sub.add_parser("inventario", help="giacenze valorizzate a una data")
    p.add_argument("--data")
    p.add_argument("--magazzino")
    p.add_argument("--excel")

    p = sub.add_parser("storico-prezzi", help="tutti i prezzi di un articolo nel tempo")
    p.add_argument("codice")

    p = sub.add_parser("costo-commessa", help="distinta corrente della commessa valorizzata")
    p.add_argument("commessa")
    p.add_argument("--data")
    p.add_argument("--excel")

    sub.add_parser("articoli", help="elenco articoli")

    a = ap.parse_args(argv)
    conn = connetti(a.db)

    if a.cmd == "importa-distinta":
        for pdf in a.pdf:
            try:
                did = s.importa_distinta(conn, pdf, commessa=a.commessa, scarica_da=a.scarica_da)
            except s.FileGiaImportato as e:
                print(f"Saltato: {e}")
                continue
            d = conn.execute("SELECT d.*, c.numero FROM distinte d JOIN commesse c "
                             "ON c.id=d.commessa_id WHERE d.id=?", (did,)).fetchone()
            n = len(s.righe_distinta(conn, did))
            print(f"Importata {pdf}: commessa {d['numero']} del {d['data_documento']}, {n} righe.")
    elif a.cmd == "importa-listino":
        n = s.importa_listino(conn, a.file, a.valido_dal, fornitore=a.fornitore)
        print(f"Importati {n} prezzi validi dal {a.valido_dal}.")
    elif a.cmd == "prezzo":
        s.aggiungi_prezzo(conn, a.codice, a.prezzo, a.um, a.valido_dal, fornitore=a.fornitore)
        conn.commit()
        print("Prezzo registrato.")
    elif a.cmd in ("carico", "scarico"):
        getattr(s, a.cmd)(conn, a.codice, a.quantita, a.magazzino, data=a.data,
                          commessa=a.commessa, note=a.note)
        print("Movimento registrato.")
    elif a.cmd == "trasferisci":
        s.trasferisci(conn, a.codice, a.quantita, a.da, a.a, data=a.data)
        print("Trasferimento registrato.")
    elif a.cmd == "inventario":
        righe = s.inventario_valorizzato(conn, a.data, a.magazzino)
        _tabella(righe)
        _totale(righe)
        if a.excel:
            print(f"Excel: {s.esporta_excel(righe, a.excel, 'Inventario')}")
    elif a.cmd == "storico-prezzi":
        _tabella([dict(r) for r in s.storico_prezzi(conn, a.codice)])
    elif a.cmd == "costo-commessa":
        righe = s.distinta_valorizzata(conn, a.commessa, a.data)
        _tabella(righe)
        _totale(righe)
        if a.excel:
            print(f"Excel: {s.esporta_excel(righe, a.excel, 'Costo materiali')}")
    elif a.cmd == "articoli":
        _tabella([{k: r[k] for k in ("codice", "descrizione", "famiglia", "um", "sistema")}
                  for r in conn.execute("SELECT * FROM articoli ORDER BY famiglia, codice")])
    return 0


if __name__ == "__main__":
    sys.exit(main())
