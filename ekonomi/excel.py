"""Engångsimport av Excel-kassaboken (Hushållsdokument.xlsx).

Skapar:
  historik/kassabok-YYZZ.beancount  månadssummor per kategori (#historik)
  historik/lardata.csv              köp som kunnat matchas mot formlerna -> exempel för förslagen
  sparande.beancount                Sparande-bladet
  uppfoljning.beancount             anteckningar under senaste månaden
"""

from __future__ import annotations

import calendar
import csv
import datetime as dt
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import openpyxl

from .bok import HUVUD, _q, kr
from .config import Config
from .parsers import Rad, las_fil

KATEGORI = {
    "lön": "Inkomster:Lön", "övriga": "Inkomster:Övrigt", "studiemedel": "Inkomster:Studiemedel",
    "hyra": "Utgifter:Fast:Hyra", "mobiltelefon": "Utgifter:Fast:Mobil", "försäkring": "Utgifter:Fast:Försäkring",
    "bank": "Utgifter:Fast:Bank", "internet": "Utgifter:Fast:Internet", "studielån": "Utgifter:Fast:Studielån",
    "fackligt": "Utgifter:Fast:Fackligt",
    "hushåll & resturang": "Utgifter:Rörligt:Hushåll-Restaurang", "mat": "Utgifter:Rörligt:Hushåll-Restaurang",
    "mat & resturang (eget)": "Utgifter:Rörligt:Hushåll-Restaurang", "mat & hushåll": "Utgifter:Rörligt:Hushåll-Restaurang",
    "resturang & bar": "Utgifter:Rörligt:Hushåll-Restaurang", "hushållsutgifter": "Utgifter:Rörligt:Hushåll-Restaurang",
    "alkohol": "Utgifter:Rörligt:Alkohol", "alkohol (systembolaget)": "Utgifter:Rörligt:Alkohol",
    "bil": "Utgifter:Rörligt:Bil", "inredning & redskap": "Utgifter:Rörligt:Inredning-Redskap",
    "inredning": "Utgifter:Rörligt:Inredning-Redskap", "kläder & skor": "Utgifter:Rörligt:Kläder-Skor",
    "transport": "Utgifter:Rörligt:Transport", "träning & sport": "Utgifter:Rörligt:Träning-Sport",
    "träning": "Utgifter:Rörligt:Träning-Sport", "sport & fritid": "Utgifter:Rörligt:Fritid-Nöje",
    "hygien & hälsa": "Utgifter:Rörligt:Hygien-Hälsa", "teknik & prylar": "Utgifter:Rörligt:Teknik-Prylar",
    "kultur & böcker": "Utgifter:Rörligt:Kultur-Böcker", "studiematerial": "Utgifter:Rörligt:Kultur-Böcker",
    "arbete & studier": "Utgifter:Rörligt:Kultur-Böcker", "presenter & gåvor": "Utgifter:Rörligt:Presenter-Gåvor",
    "fritid & nöje": "Utgifter:Rörligt:Fritid-Nöje", "evenemang & nöje": "Utgifter:Rörligt:Fritid-Nöje",
    "resor": "Utgifter:Rörligt:Resor", "övrigt": "Utgifter:Rörligt:Övrigt",
}
HOPPA = {"nettointäkt", "sparande", "startsaldo", "förväntat saldo", "slutsaldo", "totala intäkter",
         "rörliga utgifter", "fasta utgifter", "delade utgifter"}
MANADER = ["Juli", "Augusti", "September", "Oktober", "November", "December",
           "Januari", "Februari", "Mars", "April", "Maj", "Juni"]
SUMMARAD = re.compile(r"^=\s*[A-Z]+\d+\s*\+\s*[A-Z]+\d+\s*$")
SPARANDE_NAMN = {"Aktievärdering": "Aktier", "Fondvärdering": "Fonder", "Likvidamedel": "Likvida medel",
                 "Låsta likvidamedel": "Låsta likvida medel", "Bostadsvärdering": "Bostad", "Bil": "Bil",
                 "Skulder": "Skulder"}


def _lbl(v) -> str:
    return str(v).strip() if v is not None else ""


def _num(v) -> Decimal | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return Decimal(str(v))
    return None


def _manad(ar0: int, i: int) -> tuple[int, int]:
    """i = 0 för juli i bokföringsåret som börjar ar0."""
    m = 7 + i
    return (ar0, m) if m <= 12 else (ar0 + 1, m - 12)


def _termer(formel) -> list[Decimal]:
    """Rena tal i en summaformel: '=92+157.57+(674-299)+18.9*2' -> [92, 157.57]."""
    if isinstance(formel, (int, float)):
        return [Decimal(str(formel))]
    if not isinstance(formel, str) or not formel.startswith("="):
        return []
    ut = []
    for t in formel[1:].replace(" ", "").split("+"):
        if re.fullmatch(r"\d+(\.\d+)?", t):
            ut.append(Decimal(t))
    return ut


class Blad:
    """En 'Kassabok YYZZ'-flik tolkad till rader."""

    def __init__(self, wv, wf, namn: str, partnerrad: str = ""):
        self.namn = namn
        self.ar0 = 2000 + int(namn.split()[-1][:2])
        vs, fs = wv[namn], wf[namn]
        self.vs, self.fs = vs, fs
        hdr = next(r for r in range(1, 15) if _lbl(vs.cell(r, 3).value).upper() == "JUL")
        self.kol = list(range(3, 15))
        # rader: (rad, etikett, delning) delning = privat | delat
        self.rader: list[tuple[int, str, str]] = []
        self.partner_rad: int | None = None  # raden "<partners> utgifter"
        r, sektion, maxr = hdr + 1, "", vs.max_row
        while r <= maxr:
            a, b = _lbl(vs.cell(r, 1).value), _lbl(vs.cell(r, 2).value)
            if a:
                sektion = a.lower()
            if partnerrad and b.lower() == partnerrad:
                self.partner_rad = r
                break
            if b.lower() == "totala utgifter":
                if partnerrad and self.partner_rad is None and _lbl(vs.cell(r + 1, 2).value).lower() == partnerrad:
                    self.partner_rad = r + 1
                break
            if b and b.lower() not in HOPPA and ("inkomst" in sektion or "utgift" in sektion or "delade" in sektion):
                nasta_b = _lbl(vs.cell(r + 1, 2).value)
                har_privat = not nasta_b and not self._summarad(r + 1) and self._har_data(r + 1)
                if har_privat and self._summarad(r + 2):
                    self.rader.append((r, b, "delat"))
                    self.rader.append((r + 1, b, "privat"))
                    r += 3
                    continue
                self.rader.append((r, b, "privat"))
            r += 1

    def _summarad(self, r: int) -> bool:
        f = [self.fs.cell(r, c).value for c in self.kol]
        f = [x for x in f if isinstance(x, str) and x.startswith("=")]
        return bool(f) and all(SUMMARAD.match(x) for x in f)

    def _har_data(self, r: int) -> bool:
        return any(self.fs.cell(r, c).value not in (None, "") for c in self.kol)

    def manadsdatum(self, i: int) -> dt.date:
        y, m = _manad(self.ar0, i)
        return dt.date(y, m, calendar.monthrange(y, m)[1])


def historik(blad: Blad, andel_partner: Decimal, historikkonto: str, varningar: list[str]) -> str:
    ut = [HUVUD + f"\n; Månadssummor inlästa från Excel-fliken '{blad.namn}'. Rör ej – ändra i Excel-arkivet om något är fel.\n"]
    for i, c in enumerate(blad.kol):
        datum = blad.manadsdatum(i)
        if datum > dt.date.today():
            continue
        grupper: dict[str, list[tuple[str, Decimal]]] = {"privat": [], "delat": []}
        for r, etikett, delning in blad.rader:
            v = _num(blad.vs.cell(r, c).value)
            if not v:
                continue
            konto = KATEGORI.get(etikett.lower())
            if konto is None:
                varningar.append(f"{blad.namn}: okänd rad '{etikett}' -> Övrigt")
                konto = "Utgifter:Rörligt:Övrigt"
            belopp = -v if konto.startswith("Inkomster") else v
            grupper[delning].append((konto, belopp))
        namn = f"{MANADER[i]} {datum.year}"
        if grupper["privat"]:
            ut.append(_tx(datum, f"{namn} – privat", grupper["privat"], {}))
        if grupper["delat"]:
            poster = [(k, kr(b * (1 - andel_partner))) for k, b in grupper["delat"]]
            total = sum(b for _, b in grupper["delat"])
            poster.append((historikkonto, total - sum(b for _, b in poster)))
            ut.append(_tx(datum, f"{namn} – delat", poster, {"delning": "delat"}))
    return "\n".join(ut)


def _tx(datum, notering, poster, meta) -> str:
    rader = [f"{datum} * \"Kassabok (Excel)\" {_q(notering)} #historik"]
    rader += [f"  {k}: {_q(v)}" for k, v in meta.items()]
    bredd = max(len(k) for k, _ in poster) + 4
    rader += [f"  {k:<{bredd}}{b:>12.2f} SEK" for k, b in poster]
    rader.append("  Eget-kapital:Historik")
    return "\n".join(rader) + "\n"


# ---------------------------------------------------------------- lärdata
def lardata(blad: Blad, rader: list[Rad], cfg: Config) -> list[dict]:
    """Matcha banktransaktioner mot talen i månadsformlerna -> (text, kategori, delning)."""
    # Bara kortköp: SEB-överföringar med jämna belopp ger falska träffar.
    kvar = [r for r in rader if r.belopp < 0 and r.bank in ("amex", "norwegian")]
    ut = []
    for i, c in enumerate(blad.kol):
        y, m = _manad(blad.ar0, i)
        kandidater: list[tuple[Decimal, str, str]] = []
        for r, etikett, delning in blad.rader:
            konto = KATEGORI.get(etikett.lower())
            if konto and konto.startswith("Utgifter"):
                kandidater += [(t, konto, delning) for t in _termer(blad.fs.cell(r, c).value)]
        if blad.partner_rad and cfg.partner:
            kandidater += [(t, cfg.partner.konto, "partner") for t in _termer(blad.fs.cell(blad.partner_rad, c).value)]
        antal = Counter(t for t, _, _ in kandidater)
        kandidater = [k for k in kandidater if antal[k[0]] == 1]  # samma tal i flera rader = tvetydigt
        manadens = [r for r in kvar if (r.datum.year, r.datum.month) == (y, m)]
        for tal, konto, delning in kandidater:
            traff = [r for r in manadens if -r.belopp == tal] or [
                r for r in manadens if tal == int(tal) and int(-r.belopp) == tal and -r.belopp != int(-r.belopp)
            ]
            if len({t.text for t in traff}) != 1:
                continue  # ingen eller tvetydig träff
            r = traff[0]
            manadens.remove(r)
            kvar.remove(r)
            ut.append({"text": r.text, "konto": konto, "delning": delning, "datum": r.datum.isoformat(),
                       "kort": cfg.kortmedlemmar.get(r.meta.get("kortmedlem", "").upper(), ""), "mcc": r.meta.get("mcc", "")})
    return ut


# ---------------------------------------------------------------- sparande & uppföljning
def sparande(wv, extra: list[str] = ()) -> str:
    """extra: fler kolumnrubriker (t.ex. ett eget bolag) som läses in med samma namn."""
    kanda = {**SPARANDE_NAMN, **{n: n for n in extra}}
    ws = wv["Sparande"]
    hdr = next(r for r in range(1, 10) if _lbl(ws.cell(r, 1).value) == "Datum")
    namn = {c: _lbl(ws.cell(hdr, c).value) for c in range(2, ws.max_column + 1)}
    ut = ["; Sparande och tillgångar – en ögonblicksbild per tillfälle. Nya läggs till via Hushåll › Sparande.\n"]
    for r in range(hdr + 1, ws.max_row + 1):
        d = ws.cell(r, 1).value
        if not isinstance(d, dt.datetime):
            continue
        rader = []
        for c, n in namn.items():
            if n in kanda and (v := _num(ws.cell(r, c).value)) is not None:
                rader.append(f"{d.date()} custom \"sparande\" {_q(kanda[n])} {kr(v)} SEK")
            elif not n and isinstance(ws.cell(r, c).value, str):
                rader[-1:] = [rader[-1] + f"\n  notering: {_q(ws.cell(r, c).value)}"] if rader else []
        ut.append("\n".join(rader) + "\n")
    return "\n".join(ut)


def uppfoljningar(blad: Blad) -> str:
    ut = ["; Saker att följa upp. Lägg till/stäng via Hushåll › Uppföljning.\n"]
    if not blad.partner_rad:
        return ut[0]
    for i, c in enumerate(blad.kol):
        datum = blad.manadsdatum(i)
        for r in range(blad.partner_rad + 1, blad.vs.max_row + 1):
            v = blad.vs.cell(r, c).value
            if isinstance(v, dt.datetime):
                datum = v.date()
            elif isinstance(v, str) and (b := _num(blad.vs.cell(r, c + 1).value)) is not None:
                ut.append(f"{datum} custom \"följupp\" {_q(v.strip())} \"\" {kr(b)} SEK\n  kalla: \"Excel {blad.namn}\"\n")
    return "\n".join(ut)


def importera_excel(cfg: Config, xlsx: Path, bankfiler: list[Path]) -> list[str]:
    wv = openpyxl.load_workbook(xlsx, data_only=True)
    wf = openpyxl.load_workbook(xlsx)
    if not cfg.partner:
        raise SystemExit("Excel-importen räknar med delade utgifter – ställ in vem du delar med under Inställningar först.")
    andel = Decimal(str(cfg.partner.andel))
    historikkonto = cfg.partner.historik or f"Eget-kapital:Historik:{cfg.partner.namn}"
    varningar: list[str] = []
    blad = [Blad(wv, wf, n, f"{cfg.partner.genitiv.lower()} utgifter") for n in wv.sheetnames if n.startswith("Kassabok")]
    (cfg.rot / "historik").mkdir(exist_ok=True)
    for b in blad:
        (cfg.rot / "historik" / f"kassabok-{b.namn.split()[-1]}.beancount").write_text(historik(b, andel, historikkonto, varningar), encoding="utf-8")
    senaste = max(blad, key=lambda b: b.ar0)

    rader = [r for f in bankfiler for r in las_fil(f)[1]]
    unika = {r.id: r for r in rader}.values()
    lard = [x for b in blad for x in lardata(b, list(unika), cfg)]
    with (cfg.rot / "historik" / "lardata.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, ["text", "konto", "delning", "datum", "kort", "mcc"])
        w.writeheader()
        w.writerows(lard)
    varningar.append(f"Lärdata: {len(lard)} av {len(unika)} banktransaktioner matchade mot Excel-formlerna")

    if "Sparande" in wv.sheetnames:
        (cfg.rot / "sparande.beancount").write_text(sparande(wv, cfg.sparposter), encoding="utf-8")
    (cfg.rot / "uppfoljning.beancount").write_text(uppfoljningar(senaste), encoding="utf-8")
    return varningar
