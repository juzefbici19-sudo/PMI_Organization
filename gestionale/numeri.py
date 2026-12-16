"""Arrotondamenti degli importi come in fattura: al centesimo, con il 5 che arrotonda per eccesso.

round() di Python arrotonda il valore binario (round(1.005, 2) da' 1.0) e al pari (round(0.125, 2) da' 0.12):
per gli importi in euro si usa invece cent(), che parte dal numero come lo si scrive.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def cent(x: float | int | None, cifre: int = 2) -> float | None:
    if x is None:
        return None
    return float(Decimal(repr(float(x))).quantize(Decimal(1).scaleb(-cifre), rounding=ROUND_HALF_UP))
