"""Läser bokföringen och räknar fram allt webbappen visar. Laddar om automatiskt när filer ändras."""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import re
import subprocess
import threading
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from beancount import loader

from . import bok, config, kvittning
from .forslag import OKATEGORISERAT, delning_av, motor

EXCELPOSTER = "excelposter.csv"  # historik/: varje tal i Excel-kassabokens formler, se excel.skriv_excelposter
MANADER = ["jul", "aug", "sep", "okt", "nov", "dec", "jan", "feb", "mar", "apr", "maj", "jun"]
MANADSNAMN = ["januari", "februari", "mars", "april", "maj", "juni", "juli",
              "augusti", "september", "oktober", "november", "december"]


def parter(cfg) -> dict[str, str]:
    """Ord som känns igen i snabb-uppföljningar ('Hotell acme 1200') -> partens namn."""
    ut = {"privat": "Privat", "företag": "Företag", "foretag": "Företag"}
    for k in cfg.fordringar:
        namn = cfg.delning.get(k, k).split(" (")[0]
        ut[k.lower()] = ut[namn.lower().replace(" ", "")] = namn
    if cfg.partner:
        ut[cfg.partner.namn.lower()] = cfg.partner.namn
    return ut


def sakert_forslag(k: dict) -> bool:
    """Minst 2 tidigare köp i samma butik, och alla bokförda med samma kategori och delning."""
    return k["kalla"] == "historik" and k["liknande"] >= 2 and k["sakerhet"] >= 0.999


def _bankdatum(e) -> dt.date:
    b = e.meta.get("bankdatum")
    return dt.date.fromisoformat(b) if isinstance(b, str) else (b or e.date)


def delningar(cfg) -> list[tuple[str, str]]:
    """Privat, delat och partnerns (om en partner är inställd) + ett val per fordran i ekonomi.yaml, t.ex. företag."""
    ut = [("privat", "Privat")]
    if p := cfg.partner:
        ut += [("delat", "Delat"), ("partner", p.genitiv)]
    return ut + [(k, cfg.delning.get(k, k).split(" (")[0]) for k in cfg.fordringar]


def sek(v, dec: int = 0) -> str:
    if v is None or v == "":
        return ""
    s = f"{float(v):,.{dec}f}".replace(",", " ").replace(".", ",")
    return s.replace("-", "−")


def etikett(konto: str) -> str:
    """Läsbart namn på ett konto: 'Utgifter:Rörligt:Hushåll-Restaurang' -> 'Hushåll & restaurang'."""
    delar = konto.split(":")
    sist = delar[-1]
    if konto == OKATEGORISERAT:
        return "Okategoriserat"
    if "Fordringar" in delar:
        return f"Fordran {sist}"
    if "Sparande" in delar:
        return f"Sparande {sist}"
    if sist == "Mellankonto":
        return "Överföring egna konton"
    if delar[0] == "Utgifter":
        d = sist.split("-")
        return d[0] + (" & " + " & ".join(x.lower() for x in d[1:]) if len(d) > 1 else "")
    return sist


def grupp(konto: str) -> str:
    if konto.startswith("Utgifter:Rörligt"):
        return "Rörligt"
    if konto.startswith("Utgifter:Fast"):
        return "Fast"
    if konto.startswith("Inkomster"):
        return "Inkomst"
    if konto.startswith(("Tillgångar", "Skulder")):
        return "Överföring & sparande"
    return "Övrigt"


def tolka_snabb(s: str, kanda: dict[str, str]) -> tuple[str, str, Decimal | None]:
    """'Hotell acme 1200,50' -> ('Hotell', 'Acme', 1200.50) om acme är en känd part."""
    ord_ = s.strip().split()
    belopp = None
    if ord_ and re.fullmatch(r"-?[\d\s.]*\d([,.]\d{1,2})?", ord_[-1]):
        t = ord_.pop().replace(" ", "")
        belopp = Decimal(t.replace(".", "").replace(",", ".") if "," in t else t)
    part = ""
    for i, o in enumerate(ord_):
        if o.lower() in kanda:
            part = kanda[o.lower()]
            del ord_[i]
            break
    return " ".join(ord_), part, belopp


class Bok:
    def __init__(self, rot: Path):
        self.rot = rot
        self._lock = threading.RLock()
        self._stampel = None
        self.entries: list = []
        self.fel: list = []
        self.ladda()

    # ------------------------------------------------------------ laddning
    def _filer(self) -> list[Path]:
        return sorted([*self.rot.glob("*.beancount"), *self.rot.glob("*/*.beancount"),
                       *self.rot.glob("*.yaml"), self.rot / "historik" / "lardata.csv", self.rot / "historik" / EXCELPOSTER])

    def ladda(self, tvinga: bool = False) -> None:
        with self._lock:
            stampel = tuple((str(p), p.stat().st_mtime_ns) for p in self._filer() if p.exists())
            if stampel == self._stampel and not tvinga:
                return
            self.cfg = config.ladda(self.rot)
            self.entries, self.fel, _ = loader.load_file(str(self.rot / "main.beancount"))
            self._stampel = stampel
            self._motor = None
            self._excel = None

    def spara_partner(self, namn: str, andel_procent, konto: str = "") -> None:
        """Ställer in (eller tar bort) partnern i ekonomi.yaml och öppnar fordringskontot om det saknas."""
        namn = " ".join(namn.split())
        if not namn:
            config.spara_partner(self.rot, None)
            self.ladda(tvinga=True)
            return
        try:
            andel = float(str(andel_procent).replace(",", ".")) / 100
        except ValueError:
            raise ValueError("Andelen måste vara ett tal i procent, t.ex. 40") from None
        if not 0 < andel < 1:
            raise ValueError("Andelen måste vara mellan 1 och 99 %")
        konto = konto.strip() or config.standardkonto(namn)
        if not re.fullmatch(r"(Tillgångar|Skulder)(:[A-ZÅÄÖ0-9][\wÅÄÖåäö-]*)+", konto):
            raise ValueError(f"Ogiltigt kontonamn '{konto}' – t.ex. Tillgångar:Fordringar:{namn.title()}")
        tidigare = self.cfg.partner
        historik = tidigare.historik if tidigare and tidigare.namn == namn else ""
        with self._lock:
            config.spara_partner(self.rot, config.Partner(namn, andel, konto, historik))
            if not any(type(e).__name__ == "Open" and e.account == konto for e in self.entries):
                forsta = min((e.date for e in self.tx()), default=dt.date.today())
                bok.lagg_till(self.rot / "konton.beancount", f"{forsta} open {konto}  SEK\n")
        self.ladda(tvinga=True)

    @property
    def motor(self):
        if self._motor is None:
            self._motor = motor(self.cfg, self.entries)
        return self._motor

    def tx(self):
        return [e for e in self.entries if type(e).__name__ == "Transaction"]

    def bankkonton(self) -> dict[str, str]:
        return {k.konto: k.namn for k in self.cfg.konton.values()}

    def bankpost(self, e):
        bk = self.bankkonton()
        return next((p for p in e.postings if p.account in bk), e.postings[0])

    def hitta(self, id_: str):
        return next(e for e in self.tx() if e.meta.get("id") == id_)

    # ------------------------------------------------------------ kategorier
    def kategorier(self) -> list[dict]:
        bk = self.bankkonton()
        anv = Counter(ex.konto for ex in self.motor.exakt_alla())
        ut = []
        for e in self.entries:
            if type(e).__name__ == "Open" and not e.account.startswith("Eget-kapital") and e.account not in bk:
                ut.append({"konto": e.account, "namn": etikett(e.account), "grupp": grupp(e.account), "anv": anv[e.account]})
        return ut

    # ------------------------------------------------------------ granska
    def _rad_i_kop(self, kop, belopp: Decimal) -> tuple[str, str] | None:
        """Raden i ett uppdelat köp som har samma belopp som returen, som (kategori, delning)."""
        behall = Decimal(1) - Decimal(str(self.cfg.andel_partner))
        foretag = {v: k for k, v in self.cfg.fordringar.items()}
        for p in kop.postings:
            n = p.units.number
            if p.account.startswith("Utgifter"):
                if n == belopp:
                    return p.account, "privat"
                if abs(n / behall - belopp) <= Decimal("0.02"):  # din 60 % av en delad rad
                    return p.account, "delat"
            elif p.account in foretag and n == belopp:
                return p.account, foretag[p.account]
        return None

    def att_granska(self, manad: str | None = None, andra_id: str | None = None) -> list[dict]:
        """Korten i Granska. Med andra_id=<id>: bara den transaktionen, även om den redan är bokförd."""
        ut = []
        for e in self.tx():
            if andra_id:
                if e.meta.get("id") != andra_id:
                    continue
            else:
                if e.flag != bok.FLAGGA_GRANSKA or "id" not in e.meta:
                    continue
                if manad and e.date.strftime("%Y-%m") != manad:
                    continue
                if e.meta.get("parkerad"):
                    continue
            bp = self.bankpost(e)
            hela, tillbaka = bp.units.number, kvittning.aterbetalt(self, e)
            belopp = hela + tillbaka  # har en del redan kommit tillbaka granskas bara resten
            kort = e.meta.get("kortmedlem", "")
            # Förslaget räknas om varje gång så att det du nyss godkänt påverkar resten direkt.
            f = self.motor.foresla(e.meta.get("text", ""), kort, e.meta.get("mcc", ""), belopp > 0)
            if f.kalla == "inget":
                res = delning_av([(p.account, p.units.number) for p in e.postings if p is not bp], self.cfg)
                if res and res[0] != OKATEGORISERAT:
                    f.konto, f.delning = res
            kandidater, forval = [], []
            if f.kalla != "regel" or andra_id:
                kandidater, forval = (kvittning.kop_att_kvitta(self, e, f.delning) if belopp > 0
                                      else kvittning.inbetalningar_for(self, e))
            delar = None
            if andra_id and e.flag != bok.FLAGGA_GRANSKA:
                # Redan bokförd: visa det som står i bokföringen, inte ett nytt förslag.
                ovr = [(p.account, p.units.number) for p in e.postings if p is not bp]
                res = delning_av(ovr, self.cfg)
                if res:
                    f.konto, f.delning = res
                f.kalla, f.sakerhet = "bokford", 1.0
                forval = forval if e.meta.get("kvittar") else []
                kat = [(k, n) for k, n in ovr if not k.startswith("Tillgångar:Fordringar")]
                if len(kat) > 1:  # uppdelat köp: visa raderna
                    delar = [{"konto": k, "delning": "privat", "belopp": f"{abs(n):.2f}".replace(".", ",")} for k, n in kat]
            if forval:
                f.kalla, f.sakerhet = ("bokford", 1.0) if f.kalla == "bokford" else ("kvitta", 0.9)
            if f.konto == OKATEGORISERAT:
                f.konto = ""  # inget förval: användaren måste välja
            liknande = len(self.motor.exakt.get((self._nyckel(e), belopp > 0), []))
            namn = self.motor.namn_for(e.meta.get("text", ""))
            ut.append({
                "id": e.meta["id"], "datum": e.date.isoformat(), "mottagare": namn or e.payee or "",
                "text": e.meta.get("text", ""), "ort": e.meta.get("ort", ""), "mcc": (e.meta.get("mcc") or "").title(),
                "valuta": e.meta.get("valuta", ""), "belopp": float(belopp), "belopp_text": sek(belopp, 2),
                "bank": self.bankkonton().get(bp.account, bp.account), "kort": kort,
                "konto": f.konto, "delning": f.delning, "kalla": f.kalla, "sakerhet": f.sakerhet, "liknande": liknande,
                "notering": e.narration or "", "hoppad": e.meta.get("hoppad", ""),
                "kandidater": kvittning.for_webben(kandidater), "kvitta": forval,
                "tillbaka": float(tillbaka), "hela_text": sek(abs(hela), 2), **({"delar": delar} if delar else {}),
                **({"andras": True, "bankmanad": e.meta.get("bankdatum", str(e.date))[:7]} if andra_id else {}),
            })
        rang = {"regel": 0, "historik": 1, "kvitta": 2, "liknande": 3, "bransch": 4, "inget": 5}

        def ordning(r):
            sakert = sakert_forslag(r)
            return (r["hoppad"], 0 if sakert else 1, rang.get(r["kalla"], 5), -r["sakerhet"], r["datum"])

        return sorted(ut, key=ordning)

    def _nyckel(self, e) -> str:
        from .forslag import nyckel
        return nyckel(e.meta.get("text", ""))

    def godkann(self, id_: str, konto: str, delning: str, folj: str = "", mottagare: str = "", notering: str = "",
                auto: bool = False, manad: str = "", delar: list[dict] | None = None,
                personer: dict | None = None) -> list[dict]:
        """Bokför en granskad transaktion. Returnerar de gamla texterna så att det går att ångra."""
        with self._lock:
            self.ladda()
            e = self.hitta(id_)
            fore = kvittning.bild(self, [id_, *kvittning.berorda(self, e)])
            bp = self.bankpost(e)
            meta = kvittning.ren_meta(e)
            tillbaka = kvittning.aterbetalt(self, e)
            bank = bp.units.number + tillbaka
            if not bank:
                raise ValueError("Hela köpet är kvittat. Ändra på inbetalningen i stället.")
            if delar:
                poster = [*self._uppdelade_poster(bank, delar)]
            elif personer and int(personer.get("antal") or 1) > 1:
                poster = [*self._delat_med_andra(bank, konto, delning, personer, meta)]
            else:
                if not konto and delning == "partner" and self.cfg.partner:
                    konto = self.cfg.partner.konto
                if not konto:
                    if delning not in self.cfg.fordringar:
                        raise ValueError("Välj en kategori")
                    konto = self.cfg.fordringar[delning]
                poster = [*bok.motposter(bank, konto, delning, self.cfg)]
            if tillbaka:
                poster.append((self.cfg.fordringar["andra"], tillbaka))
            poster.insert(0, (bp.account, bp.units.number))
            if auto:
                meta["bokford"] = "regel"
            folj = (folj or "").strip()
            if folj:
                meta["uppfoljning"] = folj
            taggar = sorted((set(e.tags or ()) - {bok.TAGG_FOLJUPP}) | ({bok.TAGG_FOLJUPP} if folj else set()))
            datum = self.bokforingsdatum(e, manad, meta)
            ny = bok.formatera(datum, "*", mottagare or e.payee or "", meta, poster, taggar, notering or kvittning.ren_notering(e))
            kvittning.losgor(self, e)  # var den kvittad gäller inte det längre
            bok.ersatt_id(Path(e.meta["filename"]), id_, ny)
            self.ladda(tvinga=True)
            return fore

    def bokforingsdatum(self, e, manad: str, meta: dict) -> dt.date:
        """Datumet i vald månad. Bankens datum sparas i meta så att inläsningen stämmer."""
        if not manad or manad == e.date.strftime("%Y-%m"):
            return e.date
        start, slut = self.granser(manad)
        meta.setdefault("bankdatum", e.date.isoformat())
        return start.replace(day=min(e.date.day, slut.day))

    def _delat_med_andra(self, bank: Decimal, konto: str, delning: str, personer: dict, meta: dict) -> list:
        """Du betalade för fler, t.ex. en middag för 6: hushållets del blir utgift, resten en fordran på Andra
        som de swishar tillbaka."""
        n, m = int(personer["antal"]), int(personer.get("hushall") or 1)
        if not 1 <= m < n:
            raise ValueError("Hushållet måste vara färre än alla som delar")
        if delning == "andra":
            raise ValueError("Hushållets del kan inte vara Andra – välj en kategori och Privat eller Delat")
        if not konto and delning not in self.cfg.fordringar:
            raise ValueError("Välj en kategori för hushållets del")
        if not konto:
            konto = self.cfg.fordringar[delning]
        total = abs(bank)
        hush = (total * m / n).quantize(Decimal("0.01"))
        tecken = -1 if bank < 0 else 1
        meta["delas"] = f"{n} personer, {m} i hushållet"
        meta["per_person"] = f"{(total / n).quantize(Decimal('0.01'))}"
        return [*bok.motposter(tecken * hush, konto, delning, self.cfg),
                (self.cfg.fordringar["andra"], -tecken * (total - hush))]

    def _uppdelade_poster(self, bank: Decimal, delar: list[dict]) -> list[tuple[str, Decimal]]:
        """Ett köp uppdelat på flera rader: varje rad har eget belopp, egen kategori och egen delning."""
        poster, summa = [], Decimal(0)
        for d in delar:
            belopp = Decimal(str(d.get("belopp") or 0).replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))
            if belopp <= 0:
                raise ValueError("Varje rad i uppdelningen behöver ett belopp större än 0")
            konto, delning = d.get("konto") or "", d.get("delning") or "privat"
            if not konto:
                if delning not in self.cfg.fordringar:
                    raise ValueError("Välj en kategori på varje rad i uppdelningen")
                konto = self.cfg.fordringar[delning]
            poster += bok.motposter(belopp if bank > 0 else -belopp, konto, delning, self.cfg)
            summa += belopp
        if summa != abs(bank):
            raise ValueError(f"Raderna blir {sek(summa, 2)} kr men köpet är {sek(abs(bank), 2)} kr")
        return poster

    # ------------------------------------------------------------ manuella konton (Revolut)
    def ny_manuell(self, nyckel: str, datum: str, mottagare: str, belopp: str) -> None:
        """Ett köp som skrivs in för hand. '149,90' är en utgift, '+200' är pengar in. Hamnar i Granska."""
        from .parsers import Rad
        b = self.cfg.konton.get(nyckel)
        if not b or not b.manuell:
            raise ValueError("Okänt manuellt konto")
        mottagare = mottagare.strip()
        if not mottagare:
            raise ValueError("Skriv vem köpet gjordes hos")
        t = belopp.replace(" ", "").replace("\u2212", "-").replace(",", ".")
        try:
            v = Decimal(t.lstrip("+-"))
        except Exception:
            raise ValueError(f"Förstår inte beloppet '{belopp}'") from None
        if v <= 0:
            raise ValueError("Beloppet måste vara större än 0")
        d = dt.date.fromisoformat(datum)
        if b.start and d <= b.start:
            raise ValueError(f"{b.namn} bokförs från och med {b.start + dt.timedelta(days=1)}")
        with self._lock:
            self.ladda()
            r = Rad(nyckel, d, mottagare, v if t.startswith("+") else -v, mottagare, {"inmatad": dt.date.today().isoformat()})
            sett, n = bok.befintliga_id(self.entries), 0
            while not r.id or r.id in sett:
                n += 1
                r.id = nyckel[:2] + "-" + hashlib.sha1(f"{nyckel}|{d}|{mottagare.upper()}|{r.belopp:.2f}|{n}".encode()).hexdigest()[:10]
            fil = self.cfg.bokforing / f"{d:%Y-%m}.beancount"
            text = "\n" + bok.transaktion(r, b.konto, self.cfg, self.motor)
            if not fil.exists():
                text = bok.HUVUD + f"\n; Bokföring {d:%Y-%m}\n" + text
            with fil.open("a", encoding="utf-8") as f:
                f.write(text)
            self.ladda(tvinga=True)

    def ta_bort_manuell(self, id_: str) -> None:
        with self._lock:
            self.ladda()
            e = self.hitta(id_)
            if e.flag != bok.FLAGGA_GRANSKA or "inmatad" not in e.meta:
                raise ValueError("Bara ogranskade, handinmatade köp kan tas bort")
            bok.ersatt_id(Path(e.meta["filename"]), id_, "")
            self.ladda(tvinga=True)

    def parkera(self, id_: str, anledning: str = "") -> None:
        """Lägg en ogranskad transaktion åt sidan: den lämnar Granska och hindrar inte att månaden stängs."""
        with self._lock:
            self.ladda()
            e = self.hitta(id_)
            fil, rad = Path(e.meta["filename"]), e.meta["lineno"]
            if anledning.strip():
                bok.lagg_till_meta(fil, rad, "parkerad_anledning", anledning.strip())
            bok.lagg_till_meta(fil, rad, "parkerad", dt.date.today().isoformat())
            self.ladda(tvinga=True)

    def hoppa_over(self, id_: str) -> None:
        """Lägg kortet sist i Granska. Det ligger kvar där tills det granskas, även efter omladdning."""
        with self._lock:
            self.ladda()
            e = self.hitta(id_)
            if e.flag != bok.FLAGGA_GRANSKA:
                return
            bok.ta_bort_meta(Path(e.meta["filename"]), e.meta["lineno"], "hoppad")
            self.ladda(tvinga=True)
            e = self.hitta(id_)
            bok.lagg_till_meta(Path(e.meta["filename"]), e.meta["lineno"], "hoppad", dt.datetime.now().isoformat())
            self.ladda(tvinga=True)

    def senast_inlast(self) -> list[dict]:
        """Senaste transaktionen per bankkonto, så att det syns om ett köp kan saknas än."""
        sist: dict[str, dt.date] = {}
        for e in self.tx():
            if "id" in e.meta:
                konto = self.bankpost(e).account
                dag = dt.date.fromisoformat(str(e.meta.get("bankdatum", e.date)))
                sist[konto] = max(dag, sist.get(konto, dag))
        namn = self.bankkonton()
        return [{"namn": namn[k], "datum": d.isoformat()} for k, d in sorted(sist.items(), key=lambda x: x[1]) if k in namn]

    def ta_upp(self, id_: str) -> None:
        with self._lock:
            self.ladda()
            e = self.hitta(id_)
            for nyckel in ("parkerad", "parkerad_anledning"):
                bok.ta_bort_meta(Path(e.meta["filename"]), e.meta["lineno"], nyckel)
            self.ladda(tvinga=True)

    def excelposter(self) -> list[dict]:
        """De enskilda posterna från Excel-kassaboken (utan mottagare). Tom lista om filen saknas."""
        if self._excel is None:
            f = self.rot / "historik" / EXCELPOSTER
            self._excel = []
            if f.exists():
                with f.open(encoding="utf-8") as fh:
                    for r in csv.DictReader(fh):
                        self._excel.append({**r, "datum": dt.date.fromisoformat(r["datum"]), "belopp": Decimal(r["belopp"]),
                                            "min_del": Decimal(r.get("min_del") or r["belopp"])})
        return self._excel

    def transaktioner(self, fran: str, till: str | None = None, delning: str = "", kategori: str = "", konto: str = "") -> list[dict]:
        """Transaktioner från månad fran till och med till, för listan där man kan söka och ändra i efterhand.
        Tiden före appen kommer från Excel-kassaboken: en rad per tal i formlerna, utan mottagare och inte ändringsbar.
        Filter: delning (privat|delat|partner|…), kategori (konto) och konto (bankkontots namn eller 'Excel')."""
        start, slut = self.granser(fran)[0], self.granser(till or fran)[1]
        bk = self.bankkonton()
        namn = dict(delningar(self.cfg))
        pk = self.cfg.partner.konto if self.cfg.partner else None
        ut = []
        for e in self.tx():
            if not start <= e.date <= slut or "id" not in e.meta:
                continue
            bp = self.bankpost(e)
            ovr = [(p.account, p.units.number) for p in e.postings if p is not bp]
            res = delning_av(ovr, self.cfg) or ("", "privat")
            konton = [k for k, _ in ovr if k != pk]
            ut.append({"id": e.meta["id"], "datum": e.date, "mottagare": e.payee or e.meta.get("text", ""),
                       "kategori": " + ".join(dict.fromkeys(etikett(k) for k in konton)), "konton": konton,
                       "inkomst": any(k.startswith("Inkomster") for k, _ in ovr),
                       "delning_nyckel": res[1], "delning": namn.get(res[1], ""), "bank": bk.get(bp.account, ""),
                       "belopp": bp.units.number, "status": "parkerad" if e.meta.get("parkerad")
                       else "ogranskad" if e.flag == bok.FLAGGA_GRANSKA else "regel" if e.meta.get("bokford") == "regel" else "",
                       "notering": e.narration or e.meta.get("uppfoljning", "")})
        for x in self.excelposter():
            if start <= x["datum"] <= slut:
                partner = x["delning"] == "partner"
                ut.append({"id": None, "datum": x["datum"], "mottagare": "Okänd", "kategori": "" if partner else etikett(x["konto"]),
                           "konton": [] if partner else [x["konto"]], "inkomst": x["konto"].startswith("Inkomster"),
                           "delning_nyckel": x["delning"], "delning": namn.get(x["delning"], x["delning"]), "bank": "Excel",
                           "belopp": x["belopp"], "status": "excel", "notering": x["kalla"]})
        ut = [r for r in ut if (not delning or r["delning_nyckel"] == delning) and (not kategori or kategori in r["konton"])
              and (not konto or r["bank"] == konto)]
        return sorted(ut, key=lambda r: (r["datum"], r["id"] is not None, r["mottagare"]), reverse=True)

    def forsta_manad(self) -> str:
        """Första månaden det finns något att visa, Excel-tiden inräknad."""
        d = min([x["datum"] for x in self.excelposter()] + [k.start for k in self.cfg.konton.values() if k.start],
                default=None)
        return d.strftime("%Y-%m") if d else self.aktuell_manad()

    def parkerade(self) -> list[dict]:
        return [{"id": e.meta["id"], "datum": e.date, "mottagare": e.payee or e.meta.get("text", ""),
                 "belopp": self.bankpost(e).units.number, "anledning": e.meta.get("parkerad_anledning", ""),
                 "sedan": e.meta["parkerad"]}
                for e in self.tx() if e.meta.get("parkerad") and e.flag == bok.FLAGGA_GRANSKA]

    def autobokfor(self) -> int:
        """Bokför allt som träffar en fast regel (regler.yaml) utan att fråga: överföringar, lön, sparande …"""
        with self._lock:
            n = 0
            for k in self.att_granska():
                if k["kalla"] == "regel" and k["konto"]:
                    self.godkann(k["id"], k["konto"], k["delning"], auto=True)
                    n += 1
            return n

    def angra(self, id_: str, fore: list[dict]) -> None:
        """Återställ transaktionerna till texterna från godkann() eller kvitta_mot()."""
        with self._lock:
            for f in fore:
                bok.ersatt_id(Path(self.hitta(f["id"]).meta["filename"]), f["id"], f["text"])
            self.ladda(tvinga=True)

    # ------------------------------------------------------------ översikt
    def senast_bokfort(self) -> list[dict]:
        ut = []
        for b in self.cfg.konton.values():
            kandidater = [e for e in self.tx() if "id" in e.meta and any(p.account == b.konto for p in e.postings)]
            s = max(kandidater, key=lambda e: (e.date, e.meta.get("lineno", 0)), default=None)
            ut.append({"namn": b.namn, "datum": s.date if s else b.start,
                       "mottagare": s.payee if s else "bokfört i Excel",
                       "belopp": sek(self.bankpost(s).units.number, 2) if s else ""})
        return ut

    def partner(self) -> dict:
        dm = self.cfg.partner
        if not dm:
            self._partner_man = {}
            return {"saldo": Decimal(0), "manader": [], "andel": 0, "namn": ""}
        fordran, andel, konton = dm.konto, dm.andel, dm.konton
        man: dict[str, dict] = defaultdict(lambda: {"delat": Decimal(0), "eget": Decimal(0), "betalt": Decimal(0), "prel": False})
        saldo = Decimal(0)
        for e in self.tx():
            utg = any(q.account.startswith("Utgifter") for q in e.postings)
            for p in e.postings:
                # Excel-tiden ligger på historikkontot: räknas per månad men inte i saldot.
                if p.account not in konton:
                    continue
                n = p.units.number
                if p.account == fordran:
                    saldo += n
                m = man[e.date.strftime("%Y-%m")]
                if n < 0 and not utg:
                    m["betalt"] += -n
                elif utg:
                    m["delat"] += n
                else:
                    m["eget"] += n
                m["prel"] |= e.flag == bok.FLAGGA_GRANSKA
        self._partner_man = man
        rader = []
        for k in sorted(man)[-6:][::-1]:
            m = man[k]
            y, mm = map(int, k.split("-"))
            rader.append({"manad": f"{MANADSNAMN[mm - 1]} {y}", **m,
                          "delat_totalt": m["delat"] / Decimal(str(andel)) if andel else 0})
        return {"saldo": saldo, "manader": rader, "andel": round(andel * 100), "namn": dm.namn}

    def kvitta(self, nyckel: str, datum: str, beskrivning: str, belopp: str, konto: str, delning: str = "privat") -> None:
        """Någon som är skyldig dig betalar en utgift åt dig i stället för att betala tillbaka.
        Inget syns på ditt konto, så utgiften bokförs direkt mot fordran: utgiften upp, skulden till dig ner."""
        fordran = self.cfg.fordringar.get(nyckel)
        if not fordran:
            raise ValueError("Okänd fordran")
        if not konto:
            raise ValueError("Välj vilken kategori utgiften hör till")
        beskrivning = beskrivning.strip() or "Kvittning"
        try:
            v = Decimal(belopp.replace(" ", "").replace(",", ".")).quantize(Decimal("0.01"))
        except Exception:
            raise ValueError(f"Förstår inte beloppet '{belopp}'") from None
        if v <= 0:
            raise ValueError("Beloppet måste vara större än 0")
        d = dt.date.fromisoformat(datum)
        poster = [(fordran, -v), *bok.motposter(-v, konto, delning, self.cfg)]
        namn = self.cfg.delning.get(nyckel, nyckel).split(" (")[0]
        text = bok.formatera(d, "*", beskrivning, {"kvittning": namn}, poster, notering=f"Kvittat mot fordran {namn}")
        fil = self.cfg.bokforing / f"{d:%Y-%m}.beancount"
        with self._lock:
            if not fil.exists():
                text = bok.HUVUD + f"\n; Bokföring {d:%Y-%m}\n\n" + text
            else:
                text = "\n" + text
            with fil.open("a", encoding="utf-8") as f:
                f.write(text)
            self.ladda(tvinga=True)

    def foretagssaldon(self, utom=None) -> list[dict]:
        """Utlägg att få tillbaka per företag, med de köp som ännu inte täckts av en inbetalning.
        utom: en inbetalning som inte ska räknas (när man väljer vad den gäller)."""
        ut = []
        for nyckel, konto in self.cfg.fordringar.items():
            poster = sorted(((e, p.units.number) for e in self.tx() if e is not utom for p in e.postings if p.account == konto),
                            key=lambda t: t[0].date)
            saldo = sum((n for _, n in poster), Decimal(0))
            # Kvittade inbetalningar täcker just sina köp. Övriga täcker de äldsta utläggen först.
            slag = {nyckel, kvittning.OGRANSKAT} if nyckel == "andra" else {nyckel}
            lank: dict[str, Decimal] = defaultdict(Decimal)
            for (kop, s), n in kvittning.lankat(self, utom).items():
                if s in slag:
                    lank[kop] += n
            kvar, rester = -sum((n for _, n in poster if n < 0), Decimal(0)), []
            for e, n in poster:
                if n > 0:
                    k = kvittning.kop_nyckel(e)
                    direkt = min(lank[k], n) if e.flag != bok.FLAGGA_GRANSKA else Decimal(0)
                    lank[k] -= direkt
                    kvar -= direkt
                    rester.append((e, n - direkt))
            # Delvis återbetalda köp som inte granskats än: pengarna väntar på sitt köp.
            kvar -= sum((lank[kvittning.kop_nyckel(e)] for e in self.tx()
                         if e.flag == bok.FLAGGA_GRANSKA and lank.get(kvittning.kop_nyckel(e))), Decimal(0))
            oppna = []
            for e, n in rester:
                tackt = max(min(kvar, n), Decimal(0))
                kvar -= tackt
                if n - tackt:
                    oppna.append({"datum": e.date, "mottagare": e.payee or e.meta.get("text", ""), "belopp": n - tackt,
                                  "prel": e.flag == bok.FLAGGA_GRANSKA, "id": e.meta.get("id", ""), "kop": e,
                                  "per_person": Decimal(e.meta["per_person"]) if e.meta.get("per_person") else None,
                                  "delas": e.meta.get("delas", "")})
            ut.append({"nyckel": nyckel, "namn": self.cfg.delning.get(nyckel, nyckel).split(" (")[0],
                       "saldo": saldo, "oppna": oppna})
        return ut

    # ------------------------------------------------------------ uppföljning
    def _partner_betalt_sedan(self, d: dt.date) -> Decimal:
        if not self.cfg.partner:
            return Decimal(0)
        k = self.cfg.partner.konto
        return -sum((p.units.number for e in self.tx() if e.date >= d and e.flag == "*"
                     for p in e.postings if p.account == k and p.units.number < 0
                     and self.bankpost(e).units.number > 0), Decimal(0))

    def uppfoljningar(self, klara: bool = False) -> list[dict]:
        ut = []
        for e in self.entries:
            klar = e.meta.get("klar") if e.meta else None
            if not klar and e.meta and e.meta.get("partner_manad"):
                # Stängs av sig själv när partnerns Swish har kommit.
                v = e.values[2].value.number if len(e.values) > 2 else Decimal(0)
                if self._partner_betalt_sedan(e.date) >= v - 1:
                    klar = "betald"
            if bool(klar) != klara:
                continue
            nyckel = self._folj_nyckel(e)
            if type(e).__name__ == "Custom" and e.type == "följupp":
                v = [x.value for x in e.values]
                belopp = v[2].number if len(v) > 2 and hasattr(v[2], "number") else None
                ut.append({"nyckel": nyckel, "datum": e.date, "text": v[0], "part": v[1] if len(v) > 1 else "",
                           "belopp": belopp, "klar": klar, "vantar": e.meta.get("vantar")})
            elif type(e).__name__ == "Transaction" and bok.TAGG_FOLJUPP in (e.tags or ()):
                ut.append({"nyckel": nyckel, "datum": e.date, "text": e.meta.get("uppfoljning") or "",
                           "part": e.payee, "belopp": -self.bankpost(e).units.number, "klar": klar,
                           "vantar": e.meta.get("vantar")})
        return sorted(ut, key=lambda r: r["datum"], reverse=True)

    def ny_uppfoljning(self, text: str) -> None:
        sak, part, belopp = tolka_snabb(text, parter(self.cfg))
        if not sak:
            raise ValueError("Skriv t.ex. 'Hotell acme 1200,50'")
        rad = f'{dt.date.today()} custom "följupp" {bok._q(sak)} {bok._q(part)}'
        rad += f" {belopp:.2f} SEK\n" if belopp is not None else "\n"
        bok.lagg_till(self.rot / "uppfoljning.beancount", rad)
        self.ladda(tvinga=True)

    @staticmethod
    def _folj_nyckel(e) -> str:
        """Stabil nyckel som inte ändras när rader läggs till i filen."""
        if e.meta.get("id"):
            return str(e.meta["id"])
        text = f"{e.date}|{getattr(e, 'values', '')}"
        return "u" + hashlib.sha1(text.encode()).hexdigest()[:12]

    def _folj_plats(self, nyckel: str) -> tuple[Path, int]:
        for e in self.entries:
            if (type(e).__name__ == "Custom" and e.type == "följupp") or (e.meta or {}).get("uppfoljning"):
                if self._folj_nyckel(e) == nyckel:
                    return Path(e.meta["filename"]), e.meta["lineno"]
        raise ValueError("Hittade inte uppföljningen – ladda om sidan.")

    def stang_uppfoljning(self, nyckel: str) -> None:
        with self._lock:
            fil, rad = self._folj_plats(nyckel)
            bok.lagg_till_meta(fil, rad, "klar", dt.date.today().isoformat())
            self.ladda(tvinga=True)

    def vanta(self, nyckel: str, anledning: str | None) -> None:
        """Väntar på något utanför din kontroll (en prövning, en Swish senare). Hindrar inte att månaden stängs."""
        with self._lock:
            fil, rad = self._folj_plats(nyckel)
            bok.ta_bort_meta(fil, rad, "vantar")
            if anledning is not None:
                fil, rad = self._folj_plats(nyckel)
                bok.lagg_till_meta(fil, rad, "vantar", anledning.strip() or "väntar")
            self.ladda(tvinga=True)

    def oppna_uppfoljning(self, nyckel: str) -> None:
        with self._lock:
            fil, rad = self._folj_plats(nyckel)
            bok.ta_bort_meta(fil, rad, "klar")
            self.ladda(tvinga=True)

    # ------------------------------------------------------------ kassabok
    def kassabok(self, ar0: int, visa: str = "alla", hela: bool = False) -> dict:
        """visa: alla | delat (bara delade köp) | privat (allt utom delade köp).
        hela: delade köp med hela beloppet i stället för din del."""
        start, slut = dt.date(ar0, 7, 1), dt.date(ar0 + 1, 7, 1)
        partner_k = self.cfg.partner.konton if self.cfg.partner else set()
        noll = lambda: [Decimal(0)] * 12  # noqa: E731
        rader: dict[str, list[Decimal]] = defaultdict(noll)
        s = {k: noll() for k in ("ink", "fast", "rorligt", "sparande", "delat", "partner", "eget", "ejgranskat")}
        prel = [False] * 12
        # Excel-tiden: de enskilda posterna (historik/excelposter.csv) i stället för månadssummorna, så att
        # delat och privat går att skilja åt. De summerar till samma belopp som #historik-transaktionerna.
        excel = self.excelposter()
        for x in excel:
            if not (start <= x["datum"] < slut):
                continue
            i = (x["datum"].year - ar0) * 12 + x["datum"].month - 7
            a, d, hel, min_ = x["konto"], x["delning"], -x["belopp"], -x["min_del"]
            if d == "partner":
                if visa != "delat":
                    s["eget"][i] += hel
                continue
            if (visa == "delat") != (d == "delat"):
                if visa != "alla":
                    continue
            if a.startswith("Inkomster"):
                rader[a][i] -= hel
                s["ink"][i] -= hel
                continue
            n = hel if hela else min_
            rader[a][i] += n
            s["fast" if a.startswith("Utgifter:Fast") else "rorligt"][i] += n
            if d == "delat":
                s["delat"][i] += hel
                s["partner"][i] += hel - min_
        for e in self.tx():
            if not (start <= e.date < slut) or (excel and "historik" in e.tags):
                continue
            i = (e.date.year - ar0) * 12 + e.date.month - 7
            prel[i] |= e.flag == bok.FLAGGA_GRANSKA
            if e.meta.get("parkerad") and e.flag == bok.FLAGGA_GRANSKA:
                s["ejgranskat"][i] -= self.bankpost(e).units.number
                continue
            partner_del = sum((p.units.number for p in e.postings if p.account in partner_k and p.units.number > 0), Decimal(0))
            delad = bool(partner_del) and any(p.account.startswith("Utgifter") for p in e.postings)
            if (visa == "delat" and not delad) or (visa == "privat" and delad):
                continue
            utg_min = sum((p.units.number for p in e.postings if p.account.startswith("Utgifter")), Decimal(0))
            skala = (utg_min + partner_del) / utg_min if hela and delad and utg_min else Decimal(1)
            partner_del = utg = Decimal(0)
            for p in e.postings:
                a, n = p.account, p.units.number
                if a.startswith("Utgifter"):
                    n = n * skala
                if a == OKATEGORISERAT:  # ogranskat och okänt: hålls utanför summorna
                    s["ejgranskat"][i] += n
                elif a.startswith("Inkomster"):
                    rader[a][i] -= n
                    s["ink"][i] -= n
                elif a.startswith("Utgifter"):
                    rader[a][i] += n
                    utg += n
                    s["fast" if a.startswith("Utgifter:Fast") else "rorligt"][i] += n
                elif a.startswith("Tillgångar:Sparande"):
                    s["sparande"][i] += n
                elif a in partner_k and n > 0:
                    partner_del += n
            s["partner" if utg else "eget"][i] += partner_del  # utan utgift: partnerns egna köp som du lade ut för
            if partner_del and utg:
                s["delat"][i] += utg if skala != 1 else utg + partner_del  # med hela beloppet är partnerns del redan i utg
        rader.pop(OKATEGORISERAT, None)
        ordning = [k["konto"] for k in self.kategorier()]
        ordning = [k for k in ordning if k in rader] + sorted(k for k in rader if k not in ordning)
        tot = [s["fast"][i] + s["rorligt"][i] for i in range(12)]

        def rad(namn, v, klass="", konto=""):
            aktiva = [x for x in v if x]
            return {"namn": namn, "v": v, "tot": sum(v), "medel": sum(v) / len(aktiva) if aktiva else 0, "klass": klass, "konto": konto}

        return {
            "ar0": ar0, "manader": MANADER, "prel": prel, "visa": visa, "hela": hela,
            "ym": [f"{ar0 + (i + 6) // 12}-{(i + 6) % 12 + 1:02d}" for i in range(12)],
            "ejgranskat": rad("Ej granskat (räknas inte med)", s["ejgranskat"], "ejgranskat"),
            "grupper": [
                ("Inkomster", [rad(etikett(k), rader[k], konto=k) for k in ordning if k.startswith("Inkomster")]),
                ("Fasta utgifter", [rad(etikett(k), rader[k], konto=k) for k in ordning if k.startswith("Utgifter:Fast")]),
                ("Rörliga utgifter", [rad(etikett(k), rader[k], konto=k) for k in ordning
                                      if k.startswith("Utgifter") and not k.startswith("Utgifter:Fast")
                                      and k != OKATEGORISERAT]),
                ("Summa", [
                    rad("Totala intäkter", s["ink"], "summa"),
                    rad("Totala utgifter (hela delade belopp)" if hela else "Totala utgifter (min del)", tot, "summa"),
                    rad("Nettointäkt", [s["ink"][i] - tot[i] for i in range(12)], "netto"),
                    rad("Sparande", s["sparande"]),
                    *([rad("Delade utgifter (totalt)", s["delat"]),
                       rad(f"{self.cfg.partner.genitiv} andel av delat", s["partner"]),
                       rad(f"{self.cfg.partner.genitiv} egna köp (du lade ut)", s["eget"]),
                       rad(f"{self.cfg.partner.namn} totalt att betala", [s["partner"][i] + s["eget"][i] for i in range(12)], "summa")]
                     if self.cfg.partner else []),
                ]),
            ],
        }

    # ------------------------------------------------------------ sparande
    def sparande(self) -> dict:
        per: dict[dt.date, dict[str, Decimal]] = defaultdict(dict)
        noter: dict[dt.date, str] = {}
        for e in self.entries:
            if type(e).__name__ == "Custom" and e.type == "sparande":
                v = [x.value for x in e.values]
                per[e.date][v[0]] = v[1].number if hasattr(v[1], "number") else Decimal(str(v[1]))
                if e.meta.get("notering"):
                    noter[e.date] = e.meta["notering"]
        rader = []
        for d in sorted(per):
            t = sum((b for k, b in per[d].items() if k != "Skulder"), Decimal(0))
            rader.append({"datum": d, "v": per[d], "tillg": t, "netto": t - per[d].get("Skulder", 0),
                          "notering": noter.get(d, ""), "forandring": None})
        for a, b in zip(rader, rader[1:]):
            b["forandring"] = b["netto"] - a["netto"]
        # posterna i ekonomi.yaml först, sedan andra namn som finns i datan
        poster = list(dict.fromkeys([*self.cfg.sparposter, *(k for r in rader for k in r["v"])]))
        if "Skulder" in poster:  # skulder sist
            poster.append(poster.pop(poster.index("Skulder")))
        return {"rader": rader[::-1], "poster": poster, "senaste": rader[-1]["v"] if rader else {},
                "graf": [{"datum": r["datum"].isoformat(), "netto": float(r["netto"]), "tillg": float(r["tillg"])} for r in rader]}

    def ny_sparande(self, datum: str, varden: dict, notering: str = "") -> None:
        d = dt.date.fromisoformat(datum)
        rader = [f'{d} custom "sparande" {bok._q(k)} {Decimal(str(v).replace(" ", "").replace(",", ".")):.2f} SEK'
                 for k, v in varden.items() if str(v).strip()]
        if not rader:
            raise ValueError("Fyll i minst ett värde")
        if notering:
            rader[-1] += f"\n  notering: {bok._q(notering)}"
        bok.lagg_till(self.rot / "sparande.beancount", "\n".join(rader) + "\n")
        self.ladda(tvinga=True)

    # ------------------------------------------------------------ månader
    MANADSFIL = "manader.beancount"

    @staticmethod
    def granser(ym: str) -> tuple[dt.date, dt.date]:
        y, m = map(int, ym.split("-"))
        start = dt.date(y, m, 1)
        return start, (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)

    @staticmethod
    def manadsnamn(ym: str) -> str:
        y, m = map(int, ym.split("-"))
        return f"{MANADSNAMN[m - 1]} {y}"

    def _marken(self) -> dict[str, set[str]]:
        ut: dict[str, set[str]] = defaultdict(set)
        for e in self.entries:
            if type(e).__name__ == "Custom" and e.type == "manad":
                v = [x.value for x in e.values]
                ut[v[0]].add(v[1])
        return ut

    def markera(self, ym: str, marke: str, pa: bool = True) -> None:
        if not re.fullmatch(r"\d{4}-\d{2}", ym) or not re.fullmatch(r"[\w:]+", marke):
            raise ValueError("Ogiltig markering")
        fil = self.rot / self.MANADSFIL
        rad = f'{self.granser(ym)[1]} custom "manad" "{ym}" "{marke}"\n'
        with self._lock:
            text = fil.read_text(encoding="utf-8") if fil.exists() else bok.HUVUD
            if pa and rad not in text:
                text += rad
            elif not pa:
                text = text.replace(rad, "")
            fil.write_text(text, encoding="utf-8")
            self.ladda(tvinga=True)
            if marke == "partner":
                self._partner_uppfoljning(ym, pa)

    def _partner_uppfoljning(self, ym: str, pa: bool) -> None:
        """Avräknad = du har skickat en Swish-förfrågan. Nästa månad följer upp att pengarna kommer."""
        ff = self.rot / "uppfoljning.beancount"
        for e in self.entries:  # ta bort en tidigare för samma månad
            if type(e).__name__ == "Custom" and e.type == "följupp" and e.meta.get("partner_manad") == ym:
                bok.skriv_om(Path(e.meta["filename"]), {e.meta["lineno"]: None})
        if pa and self.cfg.partner:
            namn = self.cfg.partner.namn
            self.partner()
            m = self._partner_man.get(ym, {"delat": 0, "eget": 0, "betalt": 0})
            belopp = Decimal(m["delat"] + m["eget"] - m["betalt"]).quantize(Decimal("0.01"))
            if belopp > 0:
                d = self.granser(ym)[1] + dt.timedelta(days=1)
                bok.lagg_till(ff, f'{d} custom "följupp" {bok._q(f"Swish från {namn} för " + self.manadsnamn(ym).split()[0])} '
                                  f'{bok._q(namn)} {belopp:.2f} SEK\n  partner_manad: "{ym}"\n')
        self.ladda(tvinga=True)

    def manader(self, idag: dt.date | None = None) -> list[dict]:
        idag = idag or dt.date.today()
        forsta = min((k.start for k in self.cfg.konton.values() if k.start), default=idag)
        marken = self._marken()
        ut, d = [], forsta.replace(day=1)
        while d <= idag:
            ym = d.strftime("%Y-%m")
            ut.append({"ym": ym, "namn": self.manadsnamn(ym), "kort": MANADSNAMN[d.month - 1][:3], "stangd": "stängd" in marken[ym],
                       "pagar": self.granser(ym)[1] >= idag})
            d = (d + dt.timedelta(days=32)).replace(day=1)
        return ut

    def bokforingsmanader(self) -> list[tuple[str, str]]:
        """Månader en transaktion kan bokföras i: alla öppna fram till nu plus tre framåt."""
        idag = dt.date.today()
        ut = [(m["ym"], m["namn"]) for m in self.manader(idag) if not m["stangd"]]
        d = idag.replace(day=1)
        for _ in range(3):
            d = (d + dt.timedelta(days=32)).replace(day=1)
            ut.append((d.strftime("%Y-%m"), self.manadsnamn(d.strftime("%Y-%m"))))
        return ut

    def aktuell_manad(self) -> str:
        lista = self.manader()
        return next((m["ym"] for m in lista if not m["stangd"]), lista[-1]["ym"])

    def manad(self, ym: str, idag: dt.date | None = None) -> dict:
        idag = idag or dt.date.today()
        start, slut = self.granser(ym)
        marken = self._marken()[ym]
        pagar = slut >= idag
        tx = [e for e in self.tx() if "id" in e.meta]
        uppg = []

        # 1. kontoutdrag
        konton = []
        for b in self.cfg.konton.values():
            if b.start > slut:
                continue
            if b.manuell:  # inga utdrag: du skriver in månadens köp och markerar kontot klart
                poster = [{"id": e.meta["id"], "datum": e.date, "mottagare": e.payee or "",
                           "belopp": self.bankpost(e).units.number, "granskad": e.flag != bok.FLAGGA_GRANSKA}
                          for e in tx if start <= e.date <= slut and any(p.account == b.konto for p in e.postings)
                          and "inmatad" in e.meta]
                konton.append({"nyckel": b.nyckel, "namn": b.namn, "manuellt": True, "poster": poster,
                               "klar": f"utdrag:{b.nyckel}" in marken, "manuell": f"utdrag:{b.nyckel}" in marken})
                continue
            senaste = max((_bankdatum(e) for e in tx if any(p.account == b.konto for p in e.postings)), default=b.start)
            manuell = f"utdrag:{b.nyckel}" in marken
            konton.append({"nyckel": b.nyckel, "namn": b.namn, "senaste": senaste,
                           "klar": senaste >= slut or manuell, "manuell": manuell and senaste < slut})
        saknas = [k for k in konton if not k["klar"]]
        uppg.append({"id": "utdrag", "titel": "Läs in kontoutdrag", "klar": not saknas,
                     "status": "klart" if not saknas else f"{len(saknas)} av {len(konton)} saknas",
                     "konton": konton})

        # 2. granska
        att = [e for e in tx if e.flag == bok.FLAGGA_GRANSKA and start <= e.date <= slut and not e.meta.get("parkerad")]
        auto = [e for e in tx if e.meta.get("bokford") == "regel" and start <= e.date <= slut]
        uppg.append({"id": "granska", "titel": "Granska transaktioner", "klar": not att, "antal": len(att),
                     "parkerade": (park := [p for p in self.parkerade() if p["datum"] <= slut]),
                     "status": (f"{len(att)} kvar" if att else "klart") + (f" · {len(park)} parkerad" if park else ""),
                     "auto": [{"datum": e.date, "mottagare": e.payee or e.meta.get("text", ""),
                               "belopp": sek(self.bankpost(e).units.number, 2),
                               "konto": etikett(next((p.account for p in e.postings if p is not self.bankpost(e)), ""))}
                              for e in sorted(auto, key=lambda e: e.date)]})

        # 3. uppföljningar
        alla = self.uppfoljningar()
        oppna = [u for u in alla if u["datum"] <= slut and u["vantar"] is None]
        vantar = [u for u in alla if u["vantar"] is not None]
        uppg.append({"id": "uppfoljning", "titel": "Följ upp", "klar": not oppna, "oppna": oppna, "vantar": vantar,
                     "status": f"{len(oppna)} öppna" if oppna else (f"klart · {len(vantar)} väntar" if vantar else "klart")})

        # 4. avräkning med partnern
        if self.cfg.partner:
            self.partner()
            m = self._partner_man.get(ym, {"delat": 0, "eget": 0, "betalt": 0})
            att_fa = m["delat"] + m["eget"]
            avraknad = "partner" in marken
            uppg.append({"id": "partner", "titel": f"Avräkna med {self.cfg.partner.namn}", "klar": avraknad or not att_fa,
                         "manuell": avraknad, "delat": m["delat"], "eget": m["eget"], "betalt": m["betalt"], "summa": att_fa,
                         "status": "inget delat" if not att_fa else f"{sek(att_fa)} kr" + (" · avräknad" if avraknad else "")})

        # 5. sparande
        bilder = [r["datum"] for r in self.sparande()["rader"] if start <= r["datum"] <= slut + dt.timedelta(days=10)]
        uppg.append({"id": "sparande", "titel": "Uppdatera sparandet", "klar": bool(bilder),
                     "status": str(bilder[0]) if bilder else "saknas"})

        # siffror från kassaboken
        ar0 = start.year if start.month >= 7 else start.year - 1
        kb = self.kassabok(ar0)
        i = (start.year - ar0) * 12 + start.month - 7
        summa = {r["namn"]: r for _, rader in kb["grupper"] for r in rader}
        rorliga = dict(kb["grupper"])["Rörliga utgifter"]
        topp = sorted(((r["namn"], r["v"][i], r["medel"]) for r in rorliga if r["v"][i]), key=lambda t: -t[1])[:6]
        siffror = {k: (summa[n]["v"][i], summa[n]["medel"]) for k, n in
                   (("ink", "Totala intäkter"), ("utg", "Totala utgifter (min del)"), ("netto", "Nettointäkt"), ("spar", "Sparande"))}

        klara = sum(u["klar"] for u in uppg)
        lista = self.manader(idag)
        idx = next((j for j, x in enumerate(lista) if x["ym"] == ym), None)
        return {"ym": ym, "namn": self.manadsnamn(ym), "start": start, "slut": slut, "pagar": pagar,
                "stangd": "stängd" in marken, "uppgifter": uppg, "klara": klara, "kan_stangas": klara == len(uppg) and not pagar,
                "siffror": siffror, "topp": topp, "ejgranskat": kb["ejgranskat"]["v"][i],
                "foreg": lista[idx - 1]["ym"] if idx else None,
                "nasta": lista[idx + 1]["ym"] if idx is not None and idx + 1 < len(lista) else None,
                "lista": lista}

    def stang_manad(self, ym: str) -> str:
        m = self.manad(ym)
        if not m["kan_stangas"]:
            raise ValueError("Alla uppgifter måste vara klara och månaden slut innan den kan stängas.")
        self.markera(ym, "stängd")
        ut = self.git_spara(f"Stäng {m['namn']}", push=False)
        if self.git_status()["remote"]:
            kod, fel = self.git("push")
            ut += "\n" + ("Pushat till GitHub." if kod == 0 else f"Kunde inte pusha: {fel}")
        return ut

    # ------------------------------------------------------------ import & git
    def importera(self, filer: list[Path], konto: str | None) -> list[dict]:
        with self._lock:
            self.ladda()
            res = bok.importera(self.cfg, filer, self.entries, konto=konto)
            self.ladda(tvinga=True)
            auto = self.autobokfor()
            ut = [r.__dict__ for r in res]
            if ut:
                ut[0]["auto"] = auto
            return ut

    def git(self, *args: str) -> tuple[int, str]:
        p = subprocess.run(["git", *args], cwd=self.rot, capture_output=True, text=True)
        return p.returncode, (p.stdout + p.stderr).strip()

    def git_status(self) -> dict:
        _, ut = self.git("status", "--porcelain")
        _, remote = self.git("remote")
        _, senaste = self.git("log", "-1", "--date=format:%Y-%m-%d %H:%M", "--format=%cd")
        return {"andrade": [r[3:] for r in ut.splitlines() if r.strip()], "remote": bool(remote.strip()),
                "senaste": senaste.strip()}

    def git_spara(self, meddelande: str, push: bool) -> str:
        self.git("add", "-A")
        kod, ut = self.git("commit", "-m", meddelande or f"Bokföring {dt.date.today()}")
        if kod != 0 and "nothing to commit" not in ut:
            raise RuntimeError(ut)
        if push and self.git_status()["remote"]:
            kod, ut2 = self.git("push")
            if kod != 0:
                raise RuntimeError(ut2)
            ut += "\n" + ut2
        return ut


def bokforingsar(idag: dt.date | None = None) -> int:
    idag = idag or dt.date.today()
    return idag.year if idag.month >= 7 else idag.year - 1
