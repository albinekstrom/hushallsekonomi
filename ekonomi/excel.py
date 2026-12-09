"""Engångsimport av Excel-kassaboken (Hushållsdokument.xlsx).

Skapar:
  historik/kassabok-YYZZ.beancount  månadssummor per kategori (#historik)
  historik/excelposter.csv          varje tal i formlerna som en egen post (för Transaktioner)
  historik/lardata.csv              köp som kunnat matchas mot formlerna -> exempel för förslagen
  sparande.beancount                Sparande-bladet
  uppfoljning.beancount             anteckningar under senaste månaden
"""

from __future__ import annotations

import ast
import calendar
import csv
import datetime as dt
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

import openpyxl
import openpyxl.utils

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
                # delad rad + privat rad (utan etikett, ibland tom) + summarad
                if not nasta_b and not self._summarad(r + 1) and self._summerar(r + 2, r, r + 1):
                    self.rader.append((r, b, "delat"))
                    self.rader.append((r + 1, b, "privat"))
                    r += 3
                    continue
                self.rader.append((r, b, "privat"))
            r += 1

    def _summerar(self, r: int, a: int, b: int) -> bool:
        """Rad r är en summarad '=Xa+Xb' över just raderna a och b."""
        if not self._summarad(r):
            return False
        for c in self.kol:
            f = self.fs.cell(r, c).value
            if isinstance(f, str) and f.startswith("="):
                return sorted(int(m[2]) for m in CELL.finditer(f)) == [a, b]
        return False

    def _summarad(self, r: int) -> bool:
        f = [self.fs.cell(r, c).value for c in self.kol]
        f = [x for x in f if isinstance(x, str) and x.startswith("=")]
        return bool(f) and all(SUMMARAD.match(x) for x in f)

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


# ---------------------------------------------------------------- enskilda poster
POSTFIL = "excelposter.csv"
POSTFALT = ["datum", "konto", "delning", "belopp", "min_del", "kalla"]
CELL = re.compile(r"\$?([A-Z]{1,2})\$?(\d+)")


def _kolnr(bokstav: str) -> int:
    n = 0
    for ch in bokstav:
        n = n * 26 + ord(ch) - 64
    return n


def _konstant(n: ast.AST) -> Decimal | None:
    """Värdet av ett deluttryck med bara tal, annars None."""
    if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
        return Decimal(str(n.value))
    if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
        v = _konstant(n.operand)
        return None if v is None else (-v if isinstance(n.op, ast.USub) else v)
    if isinstance(n, ast.BinOp):
        a, b = _konstant(n.left), _konstant(n.right)
        if a is None or b is None:
            return None
        if isinstance(n.op, ast.Add):
            return a + b
        if isinstance(n.op, ast.Sub):
            return a - b
        if isinstance(n.op, ast.Mult):
            return a * b
        if isinstance(n.op, ast.Div) and b:
            return a / b
    return None


def poster_i_formel(formel, uppslag=lambda *_: []) -> list[tuple[Decimal, str | None]]:
    """Dela en cell i de enskilda köp den består av: '=92+157.57+(674-299)+18.9*2' -> 92, 157.57, 375, 37.8.
    '(a+b)/2' blir a/2 och b/2. uppslag(kolumn, rad, faktor) tar hand om cellreferenser och returnerar poster
    ([] för att hoppa över). Returnerar (belopp, delning), där delning None betyder radens egen."""
    if isinstance(formel, (int, float)) and not isinstance(formel, bool):
        return [(Decimal(str(formel)), None)] if formel else []
    if not isinstance(formel, str) or not formel.startswith("="):
        return []
    uttryck = formel[1:].replace(" ", "")
    if re.search(r"[A-Z]+\(", uttryck):  # SUM(…) o.d.: en summarad, inga egna köp
        return []
    try:
        trad = ast.parse(CELL.sub(lambda m: f"_{m[1]}_{m[2]}", uttryck), mode="eval").body
    except SyntaxError:
        return []

    def kedja(n) -> bool:
        """'a+b+…' (eller 'a+b-c'): flera köp i följd, inte ett enskilt '(674-299)'."""
        return isinstance(n, ast.BinOp) and (isinstance(n.op, ast.Add) or (isinstance(n.op, ast.Sub) and kedja(n.left)))

    def platta(n, faktor: Decimal) -> list[tuple[Decimal, str | None]]:
        if kedja(n):
            return platta(n.left, faktor) + platta(n.right, -faktor if isinstance(n.op, ast.Sub) else faktor)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Mult, ast.Div)):
            kh = _konstant(n.right)
            kv = _konstant(n.left) if isinstance(n.op, ast.Mult) else None
            if kh is not None and kh and (kedja(n.left) or isinstance(n.left, ast.Name)):
                return platta(n.left, faktor * kh if isinstance(n.op, ast.Mult) else faktor / kh)
            if kv is not None and (kedja(n.right) or isinstance(n.right, ast.Name)):
                return platta(n.right, faktor * kv)
        if (v := _konstant(n)) is not None:
            return [(v * faktor, None)] if v else []
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return platta(n.operand, -faktor if isinstance(n.op, ast.USub) else faktor)
        if isinstance(n, ast.Name) and (m := re.fullmatch(r"_([A-Z]+)_(\d+)", n.id)):
            return uppslag(_kolnr(m[1]), int(m[2]), faktor)
        return []

    return platta(trad, Decimal(1))


def excelposter(blad: Blad, partnerkonto: str | None, behall: Decimal = Decimal("0.6")) -> list[dict]:
    """Varje tal i kassabokens formler som en egen post (utan mottagare), så att man ser vad månadssummorna bestod av.
    Belopp har samma tecken som på ett bankkonto: utgifter negativa, inkomster positiva.
    Delade köp anges med hela beloppet och delning 'delat', precis som köp från banken; min_del är din del.
    behall: din andel för delade rader där formeln inte själv anger den (rad-par i 26/27).
    Det som inte går att dela upp (SUM(…), okända referenser …) blir en restpost, så att varje cell summerar
    till sitt värde i Excel – samma belopp som månadssummorna i bokföringen."""
    # 'Delade utgifter' utan egen etikett (som i 25/26) räknas in i en annan rad via t.ex. '+D22*0.6'.
    delade_rader = {r for r in range(1, blad.vs.max_row + 1)
                    if _lbl(blad.vs.cell(r, 1).value).lower() == "delade utgifter" and not _lbl(blad.vs.cell(r, 2).value)}
    utskrivna: set[tuple[int, int]] = set()  # delade celler vars köp redan är med (om flera rader pekar på samma)

    def uppslag(kol: int, rad: int, faktor: Decimal, delning: str) -> list:
        if rad in delade_rader and delning != "partner" and 0 < faktor < 1 and (kol, rad) not in utskrivna:
            utskrivna.add((kol, rad))
            cell = f"{openpyxl.utils.get_column_letter(kol)}{rad}"
            return [(b, {"delning": "delat", "cell": cell, "faktor": faktor})
                    for b, _ in poster_i_formel(blad.fs.cell(rad, kol).value)]
        # Räknas på sin egen rad (summor, partnerns del av det delade): inte en egen post, men med i kontrollsumman.
        return [((_num(blad.vs.cell(rad, kol).value) or Decimal(0)) * faktor, {"hoppa": True})]

    rader = [(r, KATEGORI.get(e.lower(), "Utgifter:Rörligt:Övrigt"), d) for r, e, d in blad.rader]
    if blad.partner_rad and partnerkonto:
        rader.append((blad.partner_rad, partnerkonto, "partner"))
    ut = []
    for i, c in enumerate(blad.kol):
        datum = blad.manadsdatum(i)
        if datum > dt.date.today():
            continue
        for r, konto, delning in rader:
            kalla = f"{blad.namn} {openpyxl.utils.get_column_letter(c)}{r}"
            inkomst = konto.startswith("Inkomster")
            behall_rad = behall if delning == "delat" else Decimal(1)  # rad-par: hela delade belopp i cellen
            kontroll = Decimal(0)  # det cellen räknar: din del (eller hela, för delade rad-par)

            def lagg(belopp: Decimal, d: str, min_del: Decimal, kalla: str) -> None:
                belopp, min_del = belopp.quantize(Decimal("0.01")), min_del.quantize(Decimal("0.01"))
                if belopp:
                    tecken = 1 if inkomst else -1
                    ut.append({"datum": datum.isoformat(), "konto": konto, "delning": d, "belopp": tecken * belopp,
                               "min_del": Decimal(0) if d == "partner" else tecken * min_del, "kalla": kalla})

            for belopp, meta in poster_i_formel(blad.fs.cell(r, c).value, lambda k, rr, f, d=delning: uppslag(k, rr, f, d)):
                meta = meta or {}
                if meta.get("hoppa"):
                    kontroll += belopp
                elif meta.get("delning") == "delat":
                    kontroll += belopp * meta["faktor"]
                    lagg(belopp, "delat", belopp * meta["faktor"], f"{blad.namn} {meta['cell']}")
                else:
                    kontroll += belopp
                    lagg(belopp, delning, belopp * behall_rad, kalla)
            varde = _num(blad.vs.cell(r, c).value) or Decimal(0)
            if abs(varde - kontroll) >= Decimal("0.01"):
                rest = varde - kontroll
                lagg(rest, delning, rest * behall_rad, f"{kalla} (rest)")
    return ut


def skriv_excelposter(cfg: Config, xlsx: Path) -> int:
    """Läser in de enskilda posterna ur Excel-kassaboken till historik/excelposter.csv. Rör inte bokföringen."""
    wv = openpyxl.load_workbook(xlsx, data_only=True)
    wf = openpyxl.load_workbook(xlsx)
    p = cfg.partner
    blad = [Blad(wv, wf, n, f"{p.genitiv.lower()} utgifter" if p else "") for n in wv.sheetnames if n.startswith("Kassabok")]
    behall = 1 - Decimal(str(p.andel)) if p else Decimal(1)
    poster = [x for b in blad for x in excelposter(b, p.konto if p else None, behall)]
    (cfg.rot / "historik").mkdir(exist_ok=True)
    with (cfg.rot / "historik" / POSTFIL).open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, POSTFALT)
        w.writeheader()
        w.writerows(sorted(poster, key=lambda x: (x["datum"], x["kalla"])))
    return len(poster)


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
    varningar.append(f"Excel-poster: {skriv_excelposter(cfg, xlsx)} enskilda poster i historik/{POSTFIL}")
    return varningar
