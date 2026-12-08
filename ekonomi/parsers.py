"""Läser exportfiler från AMEX, Bank Norwegian och SEB till en gemensam form.

Belopp följer kontots tecken: negativt = pengar ut / skulden ökar.
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl


@dataclass
class Rad:
    bank: str  # amex | norwegian | seb
    datum: dt.date
    text: str  # rå banktext
    belopp: Decimal  # negativt = utgift
    mottagare: str  # städad text, används som payee
    meta: dict[str, str] = field(default_factory=dict)
    id: str = ""


def tal(v) -> Decimal:
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    s = str(v).strip().replace("−", "-").replace("\xa0", "").replace(" ", "")
    s = s.replace("kr", "").replace("SEK", "")
    if "," in s and "." in s:  # 1.234,56 eller 1,234.56
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation as e:
        raise ValueError(f"Kan inte tolka belopp: {v!r}") from e


def _datum(v, format: str | None = None) -> dt.date:
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()[:10]
    for f in ([format] if format else []) + ["%Y-%m-%d", "%d.%m.%Y"]:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            pass
    raise ValueError(f"Kan inte tolka datum: {v!r}")


def stada(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------- AMEX
def las_amex(innehall: str) -> list[Rad]:
    """activity.csv: Datum (MM/DD/YYYY), Beskrivning, Kortmedlem, Konto #, Belopp (köp positivt)."""
    rader = []
    for r in csv.DictReader(io.StringIO(innehall)):
        beskr = r["Beskrivning"]
        # Fältet är "NAMN (23 tecken) ORT" – plocka bort orten från mottagaren.
        namn = stada(beskr[:23]) if len(beskr) > 24 and beskr[23] == " " else stada(beskr)
        meta = {"ort": stada(beskr[23:])} if namn != stada(beskr) else {}
        kort = (r.get("Kortmedlem") or "").split(" ")[0]
        if kort:
            meta["kortmedlem"] = kort
        rader.append(
            Rad("amex", _datum(r["Datum"], "%m/%d/%Y"), stada(beskr), -tal(r["Belopp"]), namn, meta)
        )
    return rader


# ---------------------------------------------------------------- Norwegian
def las_norwegian(sokvag: Path) -> list[Rad]:
    """kontoutdrag-*.xlsx: TransactionDate, Text, Type, Currency Amount, Currency, Amount, Merchant ..."""
    ws = openpyxl.load_workbook(sokvag, data_only=True, read_only=True).active
    it = ws.iter_rows(values_only=True)
    rubrik = [str(c).strip() if c else "" for c in next(it)]
    ix = {n: i for i, n in enumerate(rubrik)}
    rader = []
    for r in it:
        if not r or r[ix["TransactionDate"]] is None or r[ix["Amount"]] is None:
            continue
        text = stada(str(r[ix["Text"]] or ""))
        meta = {}
        if (kat := r[ix.get("Merchant Category", -1)] if "Merchant Category" in ix else None):
            meta["mcc"] = stada(str(kat)).upper()
        if (cur := r[ix["Currency"]]) and cur != "SEK":
            meta["valuta"] = f"{r[ix['Currency Amount']]} {cur}"
        rader.append(Rad("norwegian", _datum(r[ix["TransactionDate"]]), text, tal(r[ix["Amount"]]), text, meta))
    return rader


# ---------------------------------------------------------------- SEB
def las_seb(innehall: str) -> list[Rad]:
    """kontoutdrag *.csv: Bokföringsdatum;Valutadatum;Verifikationsnummer;Text;Belopp;Saldo"""
    rader = []
    for r in csv.DictReader(io.StringIO(innehall), delimiter=";"):
        text = stada(r["Text"])
        rader.append(Rad("seb", _datum(r["Bokföringsdatum"]), text, tal(r["Belopp"]), text, {}))
    return rader


# ---------------------------------------------------------------- gemensamt
def _text(sokvag: Path) -> str:
    data = sokvag.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1")


def identifiera(sokvag: Path) -> str | None:
    if sokvag.suffix.lower() in (".xlsx", ".xls"):
        ws = openpyxl.load_workbook(sokvag, read_only=True).active
        forsta = next(ws.iter_rows(values_only=True), ())
        return "norwegian" if "TransactionDate" in forsta else None
    if sokvag.suffix.lower() == ".csv":
        rubrik = _text(sokvag).splitlines()[0] if _text(sokvag) else ""
        if rubrik.startswith("Datum,Beskrivning") and "Belopp" in rubrik:
            return "amex"
        if rubrik.startswith("Bokföringsdatum;"):
            return "seb"
    return None


def las_fil(sokvag: Path) -> tuple[str, list[Rad]]:
    bank = identifiera(sokvag)
    if bank == "amex":
        rader = las_amex(_text(sokvag))
    elif bank == "seb":
        rader = las_seb(_text(sokvag))
    elif bank == "norwegian":
        rader = las_norwegian(sokvag)
    else:
        raise ValueError(f"Känner inte igen filformatet: {sokvag.name}")
    satt_id(rader)
    return bank, rader


def satt_id(rader: list[Rad]) -> None:
    """Stabilt id per transaktion så att överlappande exporter inte dubbelbokförs.

    Identiska köp samma dag (t.ex. två kaffe) skiljs åt med ett löpnummer.
    """
    n: Counter = Counter()
    for r in sorted(rader, key=lambda r: (r.datum, r.text, r.belopp)):
        nyckel = f"{r.bank}|{r.datum}|{r.text.upper()}|{r.belopp:.2f}"
        n[nyckel] += 1
        r.id = r.bank[:2] + "-" + hashlib.sha1(f"{nyckel}|{n[nyckel]}".encode()).hexdigest()[:10]
