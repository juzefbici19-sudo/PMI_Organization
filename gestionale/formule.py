"""Formule delle distinte di taglio, scritte come nei cataloghi dei sistemisti.

Esempi validi: "H+44", "L/2-24,5", "(L-44)/2", "H-Ht-92", "2L+3H", "(L/2 - 135,5)".
- la virgola e' il separatore dei decimali (24,5 = 24.5);
- "2L" vale 2*L (moltiplicazione sottintesa tra numero e lettera o parentesi);
- solo + - * / e parentesi, numeri e variabili (L, H, Ht, N...): niente altro viene eseguito.

Le variabili si distinguono per maiuscole/minuscole solo se servono: "ht" e "Ht" sono la stessa.
"""
from __future__ import annotations

import re

_TOKEN = re.compile(r"\s*(?:(\d+(?:[.,]\d+)?)|([A-Za-z_][A-Za-z_0-9]*)|(.))")


class ErroreFormula(ValueError):
    pass


def _tokens(testo: str) -> list[tuple[str, object]]:
    out: list[tuple[str, object]] = []
    for num, nome, simbolo in _TOKEN.findall(testo):
        if num:
            out.append(("n", float(num.replace(",", "."))))
        elif nome:
            out.append(("v", nome))
        elif simbolo.strip():
            if simbolo not in "+-*/()":
                raise ErroreFormula(f"simbolo non ammesso «{simbolo}» in «{testo}»")
            out.append(("o", simbolo))
    # moltiplicazione sottintesa: 2L, 2(L+H), (L)(H), L(H)
    res: list[tuple[str, object]] = []
    for t in out:
        if res:
            prec = res[-1]
            if (prec[0] in ("n", "v") or prec == ("o", ")")) and (t[0] in ("n", "v") or t == ("o", "(")):
                res.append(("o", "*"))
        res.append(t)
    return res


class _Parser:
    def __init__(self, tokens, variabili: dict[str, float], testo: str):
        self.t, self.i, self.var, self.testo = tokens, 0, variabili, testo

    def _vedi(self):
        return self.t[self.i] if self.i < len(self.t) else None

    def _prendi(self):
        tok = self._vedi()
        self.i += 1
        return tok

    def espressione(self) -> float:
        v = self.termine()
        while self._vedi() in (("o", "+"), ("o", "-")):
            op = self._prendi()[1]
            w = self.termine()
            v = v + w if op == "+" else v - w
        return v

    def termine(self) -> float:
        v = self.fattore()
        while self._vedi() in (("o", "*"), ("o", "/")):
            op = self._prendi()[1]
            w = self.fattore()
            if op == "/" and w == 0:
                raise ErroreFormula(f"divisione per zero in «{self.testo}»")
            v = v * w if op == "*" else v / w
        return v

    def fattore(self) -> float:
        tok = self._prendi()
        if tok is None:
            raise ErroreFormula(f"formula incompleta: «{self.testo}»")
        if tok == ("o", "-"):
            return -self.fattore()
        if tok == ("o", "+"):
            return self.fattore()
        if tok == ("o", "("):
            v = self.espressione()
            if self._prendi() != ("o", ")"):
                raise ErroreFormula(f"parentesi non chiusa in «{self.testo}»")
            return v
        if tok[0] == "n":
            return tok[1]
        if tok[0] == "v":
            nome = tok[1]
            for k, val in self.var.items():
                if k.lower() == nome.lower():
                    if val is None:
                        raise ErroreFormula(f"manca il valore di {k}")
                    return float(val)
            raise ErroreFormula(f"variabile sconosciuta «{nome}» in «{self.testo}»")
        raise ErroreFormula(f"formula non valida: «{self.testo}»")


def calcola(formula: str | float | int | None, variabili: dict[str, float] | None = None) -> float:
    """Valore della formula con le variabili date. Errore chiaro se la formula non e' valida."""
    if formula is None:
        raise ErroreFormula("formula vuota")
    if isinstance(formula, (int, float)):
        return float(formula)
    testo = str(formula).strip()
    if not testo:
        raise ErroreFormula("formula vuota")
    p = _Parser(_tokens(testo), variabili or {}, testo)
    v = p.espressione()
    if p.i != len(p.t):
        raise ErroreFormula(f"formula non valida: «{testo}»")
    return v


def variabili_usate(formula: str | None) -> set[str]:
    if not formula or isinstance(formula, (int, float)):
        return set()
    try:
        return {v for k, v in _tokens(str(formula)) if k == "v"}
    except ErroreFormula:
        return set()


def valida(formula: str | None, ammesse: set[str]) -> str | None:
    """Messaggio d'errore se la formula non si puo' calcolare con le variabili ammesse, altrimenti None."""
    try:
        calcola(formula, {v: 1000.0 for v in ammesse})
        return None
    except ErroreFormula as e:
        return str(e)


def numero(testo) -> float | None:
    """Numero scritto all'italiana ("24,5", "1.234,5") o come numero; None se vuoto."""
    if testo is None:
        return None
    if isinstance(testo, (int, float)):
        return float(testo)
    t = str(testo).strip().replace("€", "").replace(" ", "")
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    return float(t)
