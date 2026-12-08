"""Läser ekonomi.yaml och regler.yaml från repots rot."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Bankkonto:
    nyckel: str
    namn: str
    konto: str
    start: dt.date | None
    bank: str = ""  # filformat (amex | norwegian | seb); standard = nyckeln
    manuell: bool = False  # inga kontoutdrag läses in (t.ex. Revolut): räknas som bankkonto men krävs inte i checklistan


# Standardposter i Sparande; ersätts av `sparposter:` i ekonomi.yaml.
SPARPOSTER = ["Aktier", "Fonder", "Likvida medel", "Låsta likvida medel", "Bostad", "Bil", "Skulder"]


@dataclass
class Partner:
    """Den du delar utgifter med (sambo, vän …). Ställs in under Inställningar; kan saknas."""
    namn: str
    andel: float  # partnerns andel av delade utgifter (0.4 = 60/40)
    konto: str  # fordran: det partnern är skyldig dig
    historik: str = ""  # eget kapital-konto för tiden före appen (Excel-importen), om det finns

    @property
    def konton(self) -> set[str]:
        return {self.konto, self.historik} - {""}

    @property
    def genitiv(self) -> str:
        return self.namn if self.namn[-1:].lower() in "sxz" else self.namn + "s"


def standardkonto(namn: str) -> str:
    return "Tillgångar:Fordringar:" + (re.sub(r"[^\wÅÄÖåäö-]", "", namn.title()) or "Partner")


@dataclass
class Config:
    rot: Path
    konton: dict[str, Bankkonto]
    kortmedlemmar: dict[str, str]
    delning: dict[str, str]
    fordringar: dict[str, str]
    regler: list[dict] = field(default_factory=list)
    partner: Partner | None = None
    sparposter: list[str] = field(default_factory=lambda: list(SPARPOSTER))
    partner_installd: bool = True  # False = delar_med saknas i ekonomi.yaml: visa inställningarna vid start

    @property
    def andel_partner(self) -> float:
        return self.partner.andel if self.partner else 0.0

    @property
    def inkorg(self) -> Path:
        return self.rot / "inkorg"

    @property
    def bokforing(self) -> Path:
        return self.rot / "bokforing"


def hitta_rot(start: Path | None = None) -> Path:
    p = (start or Path.cwd()).resolve()
    for d in [p, *p.parents]:
        if (d / "ekonomi.yaml").exists():
            return d
    raise SystemExit("Hittar inte ekonomi.yaml – kör kommandot i ekonomi-mappen.")


def ladda(rot: Path | None = None) -> Config:
    rot = rot or hitta_rot()
    raw = yaml.safe_load((rot / "ekonomi.yaml").read_text(encoding="utf-8"))
    konton = {
        k: Bankkonto(k, v.get("namn", k), v["konto"], v.get("start"), v.get("bank", k), bool(v.get("manuell")))
        for k, v in raw.get("konton", {}).items()
    }
    regler_fil = rot / "regler.yaml"
    regler = yaml.safe_load(regler_fil.read_text(encoding="utf-8")) if regler_fil.exists() else []
    p = raw.get("delar_med")
    partner = None
    if p and str(p.get("namn") or "").strip():
        namn = str(p["namn"]).strip()
        partner = Partner(namn, float(p.get("andel", 0.4)), p.get("konto") or standardkonto(namn), p.get("historik") or "")
    return Config(
        rot=rot,
        partner=partner,
        sparposter=list(raw.get("sparposter") or SPARPOSTER),
        partner_installd="delar_med" in raw,
        konton=konton,
        kortmedlemmar={k.upper(): v for k, v in (raw.get("kortmedlemmar") or {}).items()},
        delning=raw.get("delning") or {},
        # partnerns fordran hanteras för sig; resten är företag m.fl. som du lägger ut för
        fordringar={k: v for k, v in (raw.get("fordringar") or {}).items() if not partner or v != partner.konto},
        regler=regler or [],
    )


PARTNERBLOCK = re.compile(r"(?m)^# Delar med.*\n(?:#.*\n)*delar_med:.*\n(?:[ \t]+.*\n)*|^delar_med:.*\n(?:[ \t]+.*\n)*")


def spara_partner(rot: Path, partner: Partner | None) -> None:
    """Skriver delar_med-delen i ekonomi.yaml och lämnar resten av filen (kommentarer m.m.) orörd."""
    if partner:
        block = (f"# Delar med: den du delar utgifter med. andel = dennes del av delade utgifter (0.4 = 60/40).\n"
                 f"delar_med:\n  namn: {yaml.safe_dump(partner.namn).splitlines()[0]}\n  andel: {partner.andel:g}\n"
                 f"  konto: {partner.konto}\n" + (f"  historik: {partner.historik}\n" if partner.historik else ""))
    else:
        block = "# Delar med: ingen (du har bara egna utgifter). Ändras under Inställningar.\ndelar_med: {}\n"
    fil = rot / "ekonomi.yaml"
    text = fil.read_text(encoding="utf-8")
    if PARTNERBLOCK.search(text):
        text = PARTNERBLOCK.sub(lambda _: block, text, count=1)
    else:
        text = text.rstrip("\n") + "\n\n" + block
    fil.write_text(text, encoding="utf-8")
