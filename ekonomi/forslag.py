"""Föreslår kategori och delning utifrån hur liknande köp bokförts tidigare.

Ordning: fasta regler (regler.yaml) > exakt samma mottagare > samma första ord
> samma branschkod (Norwegian "Merchant Category") > okategoriserat.
Nyare bokföringar väger tyngre, och samma kortinnehavare väger tyngre.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .config import Config

OKATEGORISERAT = "Utgifter:Okategoriserat"

# Betalförmedlare som står först i texten men inte säger något om butiken.
_PREFIX = {"PAYPAL", "Q", "SVEA", "AVARDA", "3CPAYMENT", "ZETTLE", "SUMUP", "IZ", "KLARNA", "SQ", "CCV", "NYX", "WWW"}


def nyckel(text: str) -> str:
    ord_ = [o for o in re.split(r"[^0-9A-ZÅÄÖÉÜ]+", text.upper()) if o]
    ord_ = [o for o in ord_ if not any(c.isdigit() for c in o)]
    while ord_ and ord_[0] in _PREFIX:
        ord_.pop(0)
    ord_ = [o for o in ord_ if o not in {"SE", "COM", "AB", "AS", "HB"}]
    if not ord_:  # bara siffror, t.ex. kontonummer eller Swish-nummer
        return re.sub(r"\D", "", text)[:12]
    return " ".join(ord_[:2])


def namnnyckel(text: str) -> str:
    """Hela banktexten utan siffror och betalförmedlare. Striktare än nyckel(): "WH STOCKHOLM ODENPL 88"
    och "WH STOCKHOLM SOFO 12" är olika butiker och ska kunna få olika namn."""
    ord_ = [o for o in re.split(r"[^0-9A-ZÅÄÖÉÜ]+", text.upper()) if o and not any(c.isdigit() for c in o)]
    while ord_ and ord_[0] in _PREFIX:
        ord_.pop(0)
    return " ".join(ord_) or re.sub(r"\D", "", text)[:12]


def forsta_ord(text: str) -> str:
    k = nyckel(text).split(" ")
    return k[0] if k and len(k[0]) >= 4 else ""


@dataclass
class Exempel:
    text: str
    konto: str
    delning: str
    datum: dt.date
    kort: str = ""
    mcc: str = ""
    inkomst: bool = False  # pengar in (t.ex. Swish från partnern) lärs separat från pengar ut
    namn: str = ""  # mottagarnamnet som bokfördes, t.ex. "Willys Odenplan"


@dataclass
class Forslag:
    konto: str
    delning: str
    kalla: str  # regel | historik | liknande | bransch | inget
    sakerhet: float  # 0–1


def delning_av(poster: list[tuple[str, Decimal]], cfg: Config) -> tuple[str, str] | None:
    """Ur en bokförd transaktions motposter (konto, belopp): (kategorikonto, delning)."""
    partner = cfg.partner.konto if cfg.partner else None
    foretag = {v: k for k, v in cfg.fordringar.items()}
    ovriga = [(k, b) for k, b in poster if k != partner and k not in foretag]
    belopp_partner = sum((b for k, b in poster if k == partner), Decimal(0))
    if not ovriga and (f := next((k for k, _ in poster if k in foretag), None)):
        return f, foretag[f]
    if not ovriga:
        return (partner, "partner") if belopp_partner else None
    konto = max(ovriga, key=lambda kb: abs(kb[1]))[0]
    if belopp_partner:
        totalt = belopp_partner + sum(b for _, b in ovriga)
        andel = belopp_partner / totalt if totalt else 0
        return konto, ("partner" if andel > Decimal("0.9") else "delat")
    return konto, "privat"


class Forslagsmotor:
    def __init__(self, cfg: Config, exempel: list[Exempel]):
        self.cfg = cfg
        self.regler = [(re.compile(r["match"], re.I), r["konto"], r.get("delning", "privat"), r.get("riktning", ""))
                       for r in cfg.regler]
        self.exakt: dict[str, list[Exempel]] = defaultdict(list)
        self.ord: dict[str, list[Exempel]] = defaultdict(list)
        self.mcc: dict[str, list[Exempel]] = defaultdict(list)
        self.namn: dict[str, tuple[dt.date, str]] = {}
        for e in exempel:
            # Ett namn räknas som valt av dig om det inte bara är (början av) banktexten igen.
            if e.namn and not namnnyckel(e.text).startswith(namnnyckel(e.namn)):
                k = namnnyckel(e.text)
                if k not in self.namn or e.datum >= self.namn[k][0]:
                    self.namn[k] = (e.datum, e.namn)
            if e.konto == OKATEGORISERAT:
                continue
            self.exakt[(nyckel(e.text), e.inkomst)].append(e)
            if w := forsta_ord(e.text):
                self.ord[(w, e.inkomst)].append(e)
            if e.mcc:
                self.mcc[(e.mcc, e.inkomst)].append(e)

    def namn_for(self, text: str) -> str:
        """Namnet du senast gav samma banktext, annars tomt."""
        return self.namn.get(namnnyckel(text), (None, ""))[1]

    def exakt_alla(self) -> list[Exempel]:
        return [e for lista in self.exakt.values() for e in lista]

    @staticmethod
    def _rosta(ex: list[Exempel], kort: str) -> tuple[tuple[str, str], float]:
        idag = dt.date.today()
        vikt: dict[tuple[str, str], float] = defaultdict(float)
        for e in ex:
            w = 1.0 / (1 + max((idag - e.datum).days, 0) / 180)  # nyare väger mer
            if kort and e.kort == kort:
                w *= 2
            vikt[(e.konto, e.delning)] += w
        bast = max(vikt, key=vikt.get)
        return bast, vikt[bast] / sum(vikt.values())

    def foresla(self, text: str, kort: str = "", mcc: str = "", inkomst: bool = False) -> Forslag:
        for rx, konto, delning, riktning in self.regler:
            if rx.search(text) and riktning in ("", "in" if inkomst else "ut"):
                return Forslag(konto, delning, "regel", 1.0)
        for tabell, sokord, kalla, tak in (
            (self.exakt, nyckel(text), "historik", 1.0),
            (self.ord, forsta_ord(text), "liknande", 0.7),
            (self.mcc, mcc, "bransch", 0.5),
        ):
            if sokord and (ex := tabell.get((sokord, inkomst))):
                (konto, delning), andel = self._rosta(ex, kort)
                sak = min(tak, andel * min(1.0, 0.6 + 0.2 * len(ex)))
                return Forslag(konto, delning, kalla, round(sak, 2))
        return Forslag(OKATEGORISERAT, "privat", "inget", 0.0)


def exempel_fran_ledger(entries, cfg: Config) -> list[Exempel]:
    """Granskade (*) transaktioner med banktext blir exempel."""
    from beancount.core.data import Transaction

    bankkonton = {k.konto for k in cfg.konton.values()}
    ut = []
    for e in entries:
        if not isinstance(e, Transaction) or e.flag != "*" or "text" not in e.meta:
            continue
        if e.meta.get("kvittar") or e.meta.get("kvittad"):
            continue  # säger inget om vilken kategori butiken brukar ha
        poster = [(p.account, p.units.number) for p in e.postings if p.account not in bankkonton and p.units]
        bank = next((p.units.number for p in e.postings if p.account in bankkonton), Decimal(0))
        if (res := delning_av(poster, cfg)) is None:
            continue
        ut.append(Exempel(e.meta["text"], res[0], res[1], e.date, e.meta.get("kortmedlem", ""), e.meta.get("mcc", ""),
                          bank > 0, e.payee or ""))
    return ut


def exempel_fran_csv(sokvag: Path) -> list[Exempel]:
    if not sokvag.exists():
        return []
    with sokvag.open(encoding="utf-8") as f:
        return [
            Exempel(r["text"], r["konto"], r["delning"], dt.date.fromisoformat(r["datum"]), r.get("kort", ""), r.get("mcc", ""))
            for r in csv.DictReader(f)
        ]


def motor(cfg: Config, entries) -> Forslagsmotor:
    return Forslagsmotor(cfg, exempel_fran_csv(cfg.rot / "historik" / "lardata.csv") + exempel_fran_ledger(entries, cfg))
