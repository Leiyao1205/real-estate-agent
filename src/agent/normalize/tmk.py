"""Hawaii Tax Map Key (TMK) parsing.

Oahu TMKs are written many ways: "1-2-3-004:005", "(1) 2-3-004:005",
"23004005" (8 digits: zone, section, plat x3, parcel x3), "123004005"
(9 digits with island code), or with a 4-digit CPR (condominium unit) suffix:
"230040050012" (12) or "1230040050012" (13).

We store a canonical 12-digit key: zone(1) section(1) plat(3) parcel(3) cpr(4),
with the island implied by the market (Oahu = 1).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

OAHU_ISLAND = "1"


class TMKError(ValueError):
    pass


@dataclass(frozen=True)
class TMK:
    zone: str
    section: str
    plat: str
    parcel: str
    cpr: str = "0000"

    @property
    def key(self) -> str:
        return f"{self.zone}{self.section}{self.plat}{self.parcel}{self.cpr}"

    @property
    def parcel_key(self) -> str:
        """8-digit key of the underlying land parcel (ignores CPR unit)."""
        return f"{self.zone}{self.section}{self.plat}{self.parcel}"

    @property
    def is_condo_unit(self) -> bool:
        return self.cpr != "0000"

    def display(self, island: str = OAHU_ISLAND) -> str:
        base = f"{island}-{self.zone}-{self.section}-{self.plat}:{self.parcel}"
        return base if not self.is_condo_unit else f"{base}:{self.cpr}"


_SEP = re.compile(r"[\s\-:().]+")


def parse_tmk(raw: str | int, island: str = OAHU_ISLAND) -> TMK:
    if raw is None:
        raise TMKError("empty TMK")
    text = str(raw).strip()
    if not text:
        raise TMKError("empty TMK")
    if text.endswith(".0") and text[:-2].isdigit():  # spreadsheet float artefact
        text = text[:-2]

    # Separated form, e.g. "1-2-3-004:005" or "(1) 2-3-004:005:0012"
    if _SEP.search(text):
        parts = [p for p in _SEP.split(text) if p]
        if not all(p.isdigit() for p in parts):
            raise TMKError(f"non-numeric TMK part in {raw!r}")
        if len(parts) in (5, 6) and len(parts[0]) == 1 and len(parts[1]) == 1 and len(parts[2]) == 1:
            isl, parts = parts[0], parts[1:]
            if isl != island:
                raise TMKError(f"TMK {raw!r} is on island {isl}, expected {island}")
        if len(parts) not in (4, 5):
            raise TMKError(f"cannot read TMK {raw!r}")
        zone, section, plat, parcel = parts[:4]
        cpr = parts[4] if len(parts) == 5 else "0000"
        if len(zone) != 1 or len(section) != 1 or len(plat) > 3 or len(parcel) > 3 or len(cpr) > 4:
            raise TMKError(f"bad TMK field widths in {raw!r}")
        return TMK(zone, section, plat.zfill(3), parcel.zfill(3), cpr.zfill(4))

    digits = text
    if not digits.isdigit():
        raise TMKError(f"non-numeric TMK {raw!r}")
    n = len(digits)
    if n in (9, 13):
        if digits[0] != island:
            raise TMKError(f"TMK {raw!r} is on island {digits[0]}, expected {island}")
        digits = digits[1:]
        n -= 1
    if n == 7:  # leading zero lost from zone? Oahu zones are 1-9, so treat as error
        raise TMKError(f"TMK {raw!r} has 7 digits; a digit is missing")
    if n == 8:
        digits += "0000"
    elif n != 12:
        raise TMKError(f"TMK {raw!r} has {len(text)} digits; expected 8, 9, 12 or 13")
    return TMK(digits[0], digits[1], digits[2:5], digits[5:8], digits[8:12])
