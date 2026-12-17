"""Aggiungi un catalogo: cosa ha riconosciuto il programma e chi te lo vende, da controllare prima dell'import.

Come per le fatture: carichi solo il file, il programma propone (consigliato) e tu puoi cambiare. Ogni dato
non letto, letto a meta' o che non coincide con quello che hai gia' ha un avviso da guardare prima di
confermare. Non si salva niente finche' non confermi.
"""
from __future__ import annotations

import re

ANNO = re.compile(r"\b(20[0-4]\d)\b")


def _parole(nome: str | None) -> set[str]:
    """Le parole che distinguono un nome (senza S.p.A., S.r.l. e simili)."""
    from .fatture import _FORME, _parole as parole
    return {w for w in parole(nome, _FORME) if len(w) >= 3}


def _testo_piano(testo: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (testo or "").lower()) + " "


def proponi_fornitore(conn, *, nome: str | None = None, marca: str | None = None, codici=(), testo: str = "",
                      fisso: int | None = None) -> dict:
    """Chi ti vende il catalogo, con il perche'. Indizi, dal piu' forte:
    - vende gia' lo stesso catalogo (un'altra edizione o lo stesso);
    - ha gia' dei prezzi sui codici del catalogo (da fatture o listini);
    - il suo nome e' scritto nel PDF (timbro o listino del rivenditore);
    - vende gia' altri cataloghi dello stesso produttore, o e' il produttore stesso.
    Torna i candidati in ordine: il primo e' il consigliato. 'sicuro' e' falso se l'indizio e' debole."""
    forn = {r["id"]: r for r in conn.execute("SELECT id, nome FROM fornitori WHERE attivo = 1")}
    punti: dict[int, int] = {}
    perche: dict[int, list[str]] = {}

    def segna(fid, p, motivo):
        if fid in forn and motivo not in perche.get(fid, []):
            punti[fid] = punti.get(fid, 0) + p
            perche.setdefault(fid, []).append(motivo)

    if fisso:
        segna(fisso, 1000, "stai aggiungendo il catalogo dalla sua scheda")
    if nome:
        for fid, n, v in conn.execute(
                "SELECT cf.fornitore_id, c.nome, c.versione FROM cataloghi_fornitori cf "
                "JOIN cataloghi c ON c.id = cf.catalogo_id WHERE lower(trim(c.nome)) = lower(trim(?))", (nome,)):
            segna(fid, 100, f"vende già {n} {v or ''}".strip())
    codici = set(codici or ())
    if codici:
        per_codice = {r[0]: r[1] for r in conn.execute("SELECT codice, id FROM articoli")}
        ids = {per_codice[c] for c in codici if c in per_codice}
        conta: dict[int, int] = {}
        if ids:
            for fid, aid in conn.execute("SELECT DISTINCT fornitore_id, articolo_id FROM prezzi "
                                         "WHERE fornitore_id IS NOT NULL"):
                if aid in ids:
                    conta[fid] = conta.get(fid, 0) + 1
        for fid, n in conta.items():
            segna(fid, min(80, 10 + 2 * n), f"{n} codici del catalogo hanno già un suo prezzo" if n > 1
                  else "1 codice del catalogo ha già un suo prezzo")
    if testo:
        piano = _testo_piano(testo)
        for fid, f in forn.items():
            pp = _parole(f["nome"])
            if pp and all(f" {w} " in piano for w in pp):
                segna(fid, 40, "il suo nome è scritto nel PDF")
    if marca:
        for (fid,) in conn.execute(
                "SELECT DISTINCT cf.fornitore_id FROM cataloghi_fornitori cf JOIN cataloghi c ON c.id = cf.catalogo_id "
                "WHERE lower(trim(c.marca)) = lower(trim(?)) AND lower(trim(c.nome)) != lower(trim(?))",
                (marca, nome or "")):
            segna(fid, 30, f"vende già altri cataloghi {marca}")
        pm = _parole(marca)
        for fid, f in forn.items():
            if pm and pm <= _parole(f["nome"]):
                segna(fid, 20, "è il produttore")
    candidati = [{"id": fid, "nome": forn[fid]["nome"], "punti": p, "perche": perche[fid]}
                 for fid, p in sorted(punti.items(), key=lambda x: (-x[1], forn[x[0]]["nome"]))]
    primo = candidati[0] if candidati else None
    avviso = None
    if primo is None:
        avviso = "Non ho trovato chi te lo vende: sceglilo o scrivilo (puoi anche collegarlo dopo)."
    elif primo["punti"] < 40:
        avviso = "Proposta debole (" + ", ".join(primo["perche"]) + "): controlla."
    elif len(candidati) > 1 and candidati[1]["punti"] >= primo["punti"]:
        avviso = (f"Anche {candidati[1]['nome']} ha gli stessi indizi: scegli tu. L'altro lo colleghi dopo con "
                  "+ fornitore.")
    return {"consigliato": primo, "candidati": candidati, "avviso": avviso,
            "sicuro": bool(primo) and avviso is None}


def stessa_edizione(a: str | None, b: str | None) -> bool:
    """Due modi di scrivere la stessa edizione ("CTL_107_IT 02-2024" e "CTL_107_IT v0 02/2024"): contano i
    numeri, senza zeri davanti."""
    na, nb = {int(x) for x in re.findall(r"\d+", a or "")}, {int(x) for x in re.findall(r"\d+", b or "")}
    if not na or not nb:
        return (a or "").strip().lower() == (b or "").strip().lower()
    return na <= nb or nb <= na


def _proposta_dal_testo(testi: list[str]) -> dict:
    """PDF che nessun lettore conosce: nome e anno proposti dalla prima pagina (da controllare)."""
    prima = next((t for t in testi if (t or "").strip()), "")
    righe = [r.strip() for r in prima.splitlines() if re.search(r"[A-Za-z]{3}", r or "")]
    nome = next((r for r in righe if 3 <= len(r) <= 80), None)
    anno = ANNO.search(prima)
    return {"nome": nome, "anno": int(anno.group(1)) if anno else None}


def riconoscimento(conn, *, dati: dict | None = None, prova: dict | None = None, esame: dict | None = None,
                   origine: str = "pdf", fornitore_fisso: int | None = None) -> dict:
    """Quello che il programma ha capito del catalogo, campo per campo, con gli avvisi da guardare.
    origine: pdf (con esame) o excel."""
    info = (esame or {}).get("info") or {}
    d = dati or {}
    campi, avvisi = [], []

    def campo(chiave, etichetta, valore, avviso=None, modificabile=False):
        campi.append({"chiave": chiave, "etichetta": etichetta, "valore": valore, "avviso": avviso,
                      "modificabile": modificabile})

    automatico = bool(info.get("automatico")) and bool(dati)     # letto da un lettore generico: si corregge
    if origine == "excel":
        da = "modello Excel"
    elif info.get("lettore") == "codici":
        da = "codici articolo del PDF (nessun codice dell'edizione)"
    elif info:
        lettore = info.get("lettore_nome") or info["lettore"].capitalize()
        da = f"lettore {lettore}: {info.get('documento') or info.get('nome') or ''} trovato nel PDF".strip()
        if automatico:
            da += ". Tabelle lette in automatico: controlla le righe con ⚠ prima di usarle nei preventivi"
    else:
        da = None
    if da and info.get("dati_file") and dati:
        da += ", con i dati della conversione già pronta"
    nome = d.get("nome") or info.get("nome")
    proposta = {}
    if not nome and esame:
        proposta = _proposta_dal_testo(esame.get("testi_inizio") or [])
        nome = proposta.get("nome")
    marca = d.get("marca") or info.get("marca")
    edizione = info.get("edizione") or d.get("versione") or (str(d["anno"]) if d.get("anno") else None)
    tipo = d.get("tipo") or info.get("tipo")

    # catalogo: nuovo, aggiornamento di quello che hai o edizione nuova
    esistenti = conn.execute("SELECT id, nome, versione, anno, marca, attivo FROM cataloghi "
                             "WHERE lower(trim(nome)) = lower(trim(?)) ORDER BY attivo DESC, id DESC",
                             (nome or "",)).fetchall() if nome else []
    av_nome, esistente = None, None
    if esame and not dati:          # PDF da allegare: a quello che hai (stessa edizione) o a un catalogo nuovo
        for e in esistenti:
            if not e["versione"] and not e["anno"]:
                esistente, av_nome = e, f"Il {e['nome']} che hai non ha l'edizione scritta: controlla che sia questa."
                break
            if stessa_edizione(e["versione"] or str(e["anno"]), edizione):
                esistente = e
                break
    if not nome:
        av_nome = "Nome non letto: scrivilo."
    elif proposta.get("nome"):
        av_nome = "Preso dalla prima riga del PDF: controlla."
    elif esistenti and esistente is None and not (prova and prova.get("aggiorna_id")):
        e = esistenti[0]
        av_nome = (f"Hai già l'edizione {e['versione'] or e['anno'] or 'precedente'}: questa è nuova e va in un "
                   "catalogo a parte. Quando non ti serve più, disattiva quella vecchia.")
    campo("nome", "Catalogo", nome, av_nome, modificabile=not dati or automatico)

    av_marca = None
    if not marca:
        av_marca = "Produttore non letto: scrivilo."
    elif esistenti and esistenti[0]["marca"] and _parole(esistenti[0]["marca"]) != _parole(marca):
        av_marca = f"Il {nome} che hai già ha come produttore {esistenti[0]['marca']}."
    campo("marca", "Produttore", marca, av_marca, modificabile=True)

    av_ed = None
    if not edizione:
        av_ed = "Edizione non letta: scrivila, serve a distinguere gli aggiornamenti."
    elif info.get("lettore") == "codici":
        av_ed = (f"Non scritta nel PDF: i dati convertiti sono dell'edizione {edizione}. Controlla che il PDF sia "
                 "la stessa edizione.")
    campo("versione", "Edizione", edizione, av_ed, modificabile=not dati or automatico)
    if proposta.get("anno") and not dati:
        campo("anno", "Anno", proposta["anno"], "Preso dal testo della prima pagina: controlla.", modificabile=True)
    elif automatico:
        anno = d.get("anno") or info.get("anno")
        campo("anno", "Anno", anno, None if anno else "Anno non letto: scrivilo.", modificabile=True)
    campo("tipo", "Tipo", tipo, None if tipo else "Tipo non letto: sceglilo.", modificabile=not dati or automatico)

    if prova:
        if prova.get("aggiorna_id"):
            avvisi.append(("info", "Questo catalogo c'è già: confermando si aggiornano serie, tipologie, vetri, kit "
                                   "e colori. Gli articoli già presenti restano come sono (si completano solo i campi vuoti)."))
        if prova.get("da_verificare"):
            avvisi.append(("avviso", f"{prova['da_verificare']} righe di distinta o di kit sono da verificare sul "
                                     "catalogo prima di usarle nei preventivi."))
    for testo in d.get("avvisi") or []:          # quello che il lettore non ha potuto leggere dal catalogo
        avvisi.append(("avviso", testo))
    if esame:
        if info.get("avviso"):
            avvisi.append(("avviso", info["avviso"]))
        if esame.get("gia_allegato"):
            avvisi.append(("avviso", "Questo stesso PDF è già allegato a "
                           + ", ".join(g["nome"] for g in esame["gia_allegato"]) + "."))
        if esame.get("spariti"):
            sp = esame["spariti"]
            avvisi.append(("avviso", f"Rispetto a {esame['candidati'][0]['nome']} che hai già, {len(sp)} codici non sono "
                                     f"in questo PDF ({', '.join(sp[:15])}{'…' if len(sp) > 15 else ''}): articoli tolti "
                                     "o rinominati nell'edizione nuova?"))
    n_prezzi = sum(1 for a in d.get("articoli", []) if a.get("prezzo") not in (None, ""))
    if n_prezzi:
        avvisi.append(("info", f"Il catalogo ha {n_prezzi} prezzi: vanno al fornitore che scegli (con nessuno "
                               "restano senza fornitore)."))

    codici = set((esame or {}).get("codici") or ()) | {str(a["codice"]).strip() for a in d.get("articoli", [])
                                                        if a.get("codice")}
    fornitore = proponi_fornitore(conn, nome=nome, marca=marca, codici=codici,
                                  testo="\n".join((esame or {}).get("testi_inizio") or []), fisso=fornitore_fisso)
    return {"da": da, "campi": campi, "avvisi": avvisi, "fornitore": fornitore, "catalogo_esistente": esistente,
            "n_avvisi": sum(1 for c in campi if c["avviso"]) + sum(1 for k, _ in avvisi if k == "avviso")
            + (1 if fornitore["avviso"] else 0)}


def applica_correzioni(dati: dict, form) -> dict:
    """Nome, edizione, anno e tipo corretti a mano nell'anteprima di un catalogo letto in automatico.
    La serie letta dal catalogo prende il nome nuovo solo se aveva quello vecchio (cioe' era il nome letto)."""
    d = dict(dati)
    nome = (form.get("nome") or "").strip()
    if nome and nome != d.get("nome"):
        d["serie"] = [{**s, "nome": nome} if s.get("nome") == d.get("nome") else s for s in d.get("serie") or []]
        d["nome"] = nome
    versione = (form.get("versione") or "").strip()
    if versione:
        d["versione"] = versione
    anno = (form.get("anno") or "").strip()
    if anno.isdigit():
        d["anno"] = int(anno)
    if (form.get("tipo") or "").strip():
        d["tipo"] = form["tipo"].strip()
    return d
