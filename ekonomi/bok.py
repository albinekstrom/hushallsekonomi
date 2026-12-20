"""Skriver och skriver om transaktioner i .beancount-filerna."""

from __future__ import annotations

import datetime as dt
import shutil
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from beancount import loader

from .config import Config
from .forslag import motor
from .parsers import Rad, las_fil

FLAGGA_GRANSKA = "!"

# Beancount tolkar varje inkluderad fil för sig, så de svenska rotnamnen måste stå i varje fil.
HUVUD = "".join(
    f'option "name_{k}" "{v}"\n'
    for k, v in [("assets", "Tillgångar"), ("liabilities", "Skulder"), ("equity", "Eget-kapital"),
                 ("income", "Inkomster"), ("expenses", "Utgifter")]
)
TAGG_FOLJUPP = "foljupp"


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "/").replace('"', "'") + '"'


def kr(d: Decimal) -> Decimal:
    return d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def motposter(belopp: Decimal, konto: str, delning: str, cfg: Config) -> list[tuple[str, Decimal]]:
    """belopp = bankens belopp (negativt = utgift). Ger motposterna som balanserar."""
    total = -belopp
    if delning in ("delat", "partner"):
        if not cfg.partner:
            raise ValueError("Du delar inte utgifter med någon – välj Privat, eller lägg till någon under Inställningar")
        if delning == "partner":
            return [(cfg.partner.konto, total)]
        min_del = kr(total * Decimal(str(1 - cfg.partner.andel)))
        return [(konto, min_del), (cfg.partner.konto, total - min_del)]
    if delning in cfg.fordringar:  # utlägg för t.ex. ett företag: hela beloppet är en fordran
        return [(cfg.fordringar[delning], total)]
    return [(konto, total)]


def formatera(
    datum: dt.date,
    flagga: str,
    mottagare: str,
    meta: dict[str, str],
    poster: list[tuple[str, Decimal]],
    taggar: list[str] = (),
    notering: str = "",
) -> str:
    huvud = f"{datum} {flagga} {_q(mottagare)} {_q(notering)}"
    if taggar:
        huvud += " " + " ".join("#" + t for t in taggar)
    rader = [huvud]
    rader += [f"  {k}: {_q(v)}" for k, v in meta.items() if v not in (None, "")]
    bredd = max(len(k) for k, _ in poster) + 4
    rader += [f"  {k:<{bredd}}{b:>12.2f} SEK" for k, b in poster]
    return "\n".join(rader) + "\n"


def ladda_ledger(cfg: Config):
    entries, errors, options = loader.load_file(str(cfg.rot / "main.beancount"))
    return entries, errors


# ---------------------------------------------------------------- import
@dataclass
class Resultat:
    fil: str
    bank: str = ""
    nya: int = 0
    dubbletter: int = 0
    fore_start: int = 0
    fel: str = ""
    per_manad: dict[str, int] = field(default_factory=dict)


def befintliga_id(entries) -> set[str]:
    return {e.meta["id"] for e in entries if hasattr(e, "meta") and e.meta and "id" in e.meta}


def id_per_konto(entries, cfg: Config) -> dict[str, set[str]]:
    konton = {b.konto for b in cfg.konton.values()}
    ut: dict[str, set[str]] = {k: set() for k in konton}
    for e in entries:
        if hasattr(e, "postings") and e.meta and "id" in e.meta:
            for p in e.postings:
                if p.account in konton:
                    ut[p.account].add(e.meta["id"])
                    break
    return ut


def valj_konto(cfg: Config, bank: str, ids: set[str], per_konto: dict[str, set[str]], valt: str | None):
    """Vilket konto hör filen till? Flera konton kan ha samma filformat (t.ex. två SEB-konton)."""
    kandidater = [b for b in cfg.konton.values() if b.bank == bank]
    if valt:
        if (b := cfg.konton.get(valt)) and b.bank == bank:
            return b
        raise ValueError(f"Kontot '{valt}' passar inte en {bank}-fil")
    if len(kandidater) == 1:
        return kandidater[0]
    overlapp = sorted(((len(ids & per_konto.get(b.konto, set())), b) for b in kandidater), key=lambda x: -x[0])
    if overlapp and overlapp[0][0] > 0 and (len(overlapp) == 1 or overlapp[0][0] > overlapp[1][0]):
        return overlapp[0][1]
    namn = ", ".join(b.namn for b in kandidater) or "inget"
    raise ValueError(f"Välj vilket konto filen hör till ({namn})")


def importera(cfg: Config, filer: list[Path], entries=None, flytta: bool = True, konto: str | None = None) -> list[Resultat]:
    if entries is None:
        entries, _ = ladda_ledger(cfg)
    sett = befintliga_id(entries)
    per_konto = id_per_konto(entries, cfg)
    fm = motor(cfg, entries)
    nya: dict[str, list[tuple[dt.date, str]]] = {}
    resultat = []
    for fil in filer:
        res = Resultat(fil.name)
        resultat.append(res)
        try:
            bank, rader = las_fil(fil)
        except Exception as e:  # noqa: BLE001 – visa felet för användaren
            res.fel = str(e)
            continue
        try:
            bk = valj_konto(cfg, bank, {r.id for r in rader}, per_konto, konto)
        except ValueError as e:
            res.fel = str(e)
            continue
        res.bank = bk.namn
        for r in sorted(rader, key=lambda r: r.datum):
            if r.id in sett:
                res.dubbletter += 1
                continue
            if bk.start and r.datum <= bk.start:
                res.fore_start += 1
                continue
            sett.add(r.id)
            manad = r.datum.strftime("%Y-%m")
            nya.setdefault(manad, []).append((r.datum, transaktion(r, bk.konto, cfg, fm)))
            res.nya += 1
            res.per_manad[manad] = res.per_manad.get(manad, 0) + 1
        if flytta and fil.parent == cfg.inkorg:
            arkiv = cfg.inkorg / "importerat"
            arkiv.mkdir(exist_ok=True)
            shutil.move(fil, arkiv / f"{dt.datetime.now():%Y%m%d-%H%M%S}-{fil.name}")
    cfg.bokforing.mkdir(exist_ok=True)
    for manad, tx in nya.items():
        fil = cfg.bokforing / f"{manad}.beancount"
        text = "".join("\n" + t for _, t in sorted(tx, key=lambda x: x[0]))
        if not fil.exists():
            text = HUVUD + f"\n; Bokföring {manad}\n" + text
        with fil.open("a", encoding="utf-8") as f:
            f.write(text)
    return resultat


def transaktion(r: Rad, bankkonto: str, cfg: Config, fm) -> str:
    kort = cfg.kortmedlemmar.get(r.meta.get("kortmedlem", "").upper(), r.meta.get("kortmedlem", ""))
    f = fm.foresla(r.text, kort, r.meta.get("mcc", ""), r.belopp > 0)
    meta = {"id": r.id, "text": r.text, **r.meta, "forslag": f"{f.kalla} {f.sakerhet:.2f}"}
    if kort:
        meta["kortmedlem"] = kort
    poster = [(bankkonto, r.belopp), *motposter(r.belopp, f.konto, f.delning, cfg)]
    return formatera(r.datum, FLAGGA_GRANSKA, r.mottagare, meta, poster)


# ---------------------------------------------------------------- omskrivning
def _block(rader: list[str], start: int) -> int:
    """Index efter sista raden i posten som börjar på rad `start` (0-baserat)."""
    slut = start + 1
    while slut < len(rader) and rader[slut].strip() and rader[slut][0] in " \t":
        slut += 1
    return slut


def skriv_om(fil: Path, andringar: dict[int, str | None]) -> None:
    """andringar: radnummer (1-baserat, från entry.meta['lineno']) -> ny text (None = ta bort)."""
    rader = fil.read_text(encoding="utf-8").splitlines(keepends=True)
    for lineno in sorted(andringar, reverse=True):  # nerifrån så att radnummer inte förskjuts
        start = lineno - 1
        slut = _block(rader, start)
        ny = andringar[lineno]
        rader[start:slut] = [] if ny is None else [ny if ny.endswith("\n") else ny + "\n"]
    fil.write_text("".join(rader), encoding="utf-8")


def lagg_till_meta(fil: Path, lineno: int, nyckel: str, varde: str) -> None:
    rader = fil.read_text(encoding="utf-8").splitlines(keepends=True)
    rader.insert(lineno, f"  {nyckel}: {_q(varde)}\n")
    fil.write_text("".join(rader), encoding="utf-8")


def ta_bort_meta(fil: Path, lineno: int, nyckel: str) -> None:
    """Ta bort metadatarad `nyckel:` i posten som börjar på rad lineno."""
    rader = fil.read_text(encoding="utf-8").splitlines(keepends=True)
    slut = _block(rader, lineno - 1)
    rader[lineno - 1:slut] = [r for r in rader[lineno - 1:slut] if not r.strip().startswith(f"{nyckel}:")]
    fil.write_text("".join(rader), encoding="utf-8")


def lagg_till(fil: Path, text: str) -> None:
    with fil.open("a", encoding="utf-8") as f:
        f.write("\n" + text)


def _hitta_id(rader: list[str], id_: str) -> tuple[int, int]:
    """(start, slut) för posten med metadata id: "<id_>"."""
    mal = f'id: "{id_}"'
    for i, r in enumerate(rader):
        if r.strip() == mal:
            start = i
            while start > 0 and rader[start][:1] in (" ", "\t"):
                start -= 1
            return start, _block(rader, start)
    raise KeyError(f"Hittar inte transaktionen {id_}")


def hamta_id(fil: Path, id_: str) -> str:
    rader = fil.read_text(encoding="utf-8").splitlines(keepends=True)
    start, slut = _hitta_id(rader, id_)
    return "".join(rader[start:slut])


def ersatt_id(fil: Path, id_: str, ny: str) -> str:
    """Byt ut posten med givet id. Returnerar den gamla texten (för ångra)."""
    rader = fil.read_text(encoding="utf-8").splitlines(keepends=True)
    start, slut = _hitta_id(rader, id_)
    gammal = "".join(rader[start:slut])
    rader[start:slut] = [ny if ny.endswith("\n") else ny + "\n"]
    fil.write_text("".join(rader), encoding="utf-8")
    return gammal
