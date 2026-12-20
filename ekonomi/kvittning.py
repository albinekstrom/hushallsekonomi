"""Kvittning: kopplar pengar in till köpen de gäller (retur, ersatt utlägg, en väns Swish).

Kopplingen sparas på inbetalningen:  kvittar: "am-1 ogranskat 1295.00; se-2 nordtrip 260.00"
Slaget säger var pengarna bokförs:
  <fordran>   ett utlägg i ekonomi.yaml (nordtrip, andra …): fordran minskar
  kategori    ett bokfört köp: samma kategori och delning som köpet, så att de tar ut varandra
  ogranskat   ett köp som inte är bokfört än: läggs på Andra. Täcks hela köpet bokförs det också där och syns
              aldrig som utgift; annars granskas bara resten av köpet som vanligt.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from . import bok
from .forslag import OKATEGORISERAT, nyckel

KATEGORI, OGRANSKAT = "kategori", "ogranskat"
NOT_IN, NOT_UT = "Kvittat mot ", "Pengarna tillbaka"
DAGAR_BAK, DAGAR_FRAM = 365, 5  # köpet kan dyka upp på kortet några dagar efter en Swish
DAGAR_ANDEL = 30  # så nära i tid ska en Swish ligga för att gissas vara en del av köpet
FORVAL = 60  # från den här poängen är kandidaten förvald


def kop_nyckel(e) -> str:
    """Köpets id, eller en stabil nyckel för poster utan id (utlägg från tiden före appen)."""
    return str(e.meta.get("id") or "h-" + hashlib.sha1(f"{e.date}|{e.payee}|{e.narration}".encode()).hexdigest()[:10])


def lankar(e) -> list[tuple[str, str, Decimal]]:
    ut = []
    for del_ in (e.meta.get("kvittar") or "").split(";"):
        if del_.strip():
            n, slag, belopp = del_.split()
            ut.append((n, slag, Decimal(belopp)))
    return ut


def lankat(b, utom=None) -> dict[tuple[str, str], Decimal]:
    """Summa redan kvittat per (köp, slag)."""
    ut: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for e in b.tx():
        if e is not utom:
            for n, slag, belopp in lankar(e):
                ut[n, slag] += belopp
    return ut


def aterbetalt(b, e) -> Decimal:
    """Det som redan kommit tillbaka av ett köp innan det granskades."""
    return lankat(b)[kop_nyckel(e), OGRANSKAT] if b.bankpost(e).units.number < 0 else Decimal(0)


def _norm(s: str) -> str:
    return re.sub(r"[^a-zåäö0-9]", "", s.lower())


def _samma_part(a: str, c: str) -> bool:
    if a and a == c:
        return True
    na = nyckel(a)
    return bool(re.search(r"[A-Za-zÅÄÖåäö]{3}", na)) and na == nyckel(c)


def _kategoriposter(b, kop) -> list[tuple[str, Decimal]]:
    bp, foretag = b.bankpost(kop), set(b.cfg.fordringar.values())
    return [(p.account, p.units.number) for p in kop.postings if p is not bp and p.account not in foretag]


def _delpoang(e) -> int:
    """Delbelopp från samma part: en retur från en butik väljs åt dig, men samma Swish-nummer kan gälla vad som helst."""
    return 60 if re.search(r"[A-Za-zÅÄÖåäö]{3}", e.meta.get("text", "")) else 55


def _andel(kop, pengar, av: Decimal, belopp: Decimal) -> dict:
    """Någon swishar sin del av ett köp du nyss betalade: hälften, en tredjedel eller en fjärdedel.
    Poängen är under FORVAL: det kan vara en slump, så du väljer själv."""
    from .data import sek
    if abs((pengar.date - kop.date).days) <= DAGAR_ANDEL:
        for n, namn in ((2, "Hälften"), (3, "En tredjedel"), (4, "En fjärdedel")):
            if abs(av / n - belopp) <= max(1, av / n / 50):  # folk avrundar
                return {"poang": 52 - n, "skal": f"Ungefär {namn.lower()} av {sek(av)} kr" if av / n != belopp else f"{namn} av {sek(av)} kr"}
    return {}


def _kandidat(kop, slag: str, oppet: Decimal, **kw) -> dict:
    return {"nyckel": f"{kop_nyckel(kop)}|{slag}", "slag": slag, "datum": kop.date.isoformat(),
            "mottagare": kop.payee or kop.meta.get("text", ""), "oppet": oppet, "poang": 0, "skal": "", "kop": kop, **kw}


def kop_att_kvitta(b, e, delning: str = "") -> tuple[list[dict], list[str]]:
    """Köp som pengarna in (e) kan gälla, troligast först, och nycklarna som är förvalda."""
    belopp, text = b.bankpost(e).units.number, e.meta.get("text", "")
    redan, ut, har = lankat(b, e), [], set()
    betalare = None
    for f in b.foretagssaldon(utom=e):
        namn_passar = f["nyckel"] != "andra" and (_norm(f["namn"]) in _norm(text) or delning == f["nyckel"])
        if namn_passar:
            betalare = f["nyckel"]
        for o in f["oppna"]:
            if o["prel"] or o["kop"] is e:
                continue
            k = _kandidat(o["kop"], f["nyckel"], o["belopp"], etikett=f"Utlägg {f['namn']}", poang=30 if f["nyckel"] == "andra" else 0)
            per = o["per_person"]
            if namn_passar:
                k.update(poang=80, skal=f"Utlägg för {f['namn']}")
            elif o["belopp"] == belopp:
                k.update(poang=70, skal="Samma belopp")
            elif per and (n := next((n for n in (1, 2, 3) if abs(belopp - per * n) <= max(Decimal(2), per * n / 50)
                                     and belopp <= o["belopp"] + 2), 0)):
                k.update(poang=75, skal=f"{n} {'persons' if n == 1 else 'personers'} del ({o['delas']})")
            ut.append(k)
            har.add(kop_nyckel(o["kop"]))
    fran, till = e.date - dt.timedelta(days=DAGAR_BAK), e.date + dt.timedelta(days=DAGAR_FRAM)
    for kop in b.tx():
        if kop is e or "id" not in kop.meta or not fran <= kop.date <= till or kop_nyckel(kop) in har:
            continue
        bank = b.bankpost(kop).units.number
        if bank >= 0:
            continue
        rad = None
        if kop.flag == bok.FLAGGA_GRANSKA:
            if "andra" not in b.cfg.fordringar:
                continue
            k = _kandidat(kop, OGRANSKAT, -bank - redan[kop_nyckel(kop), OGRANSKAT], etikett="Ej granskat")
        else:
            poster = _kategoriposter(b, kop)
            if not any(a.startswith("Utgifter") for a, _ in poster):
                continue  # överföringar och sparande går inte att få tillbaka
            from .data import etikett
            k = _kandidat(kop, KATEGORI, sum((n for _, n in poster), Decimal(0)) - redan[kop_nyckel(kop), KATEGORI],
                          etikett=etikett(max(poster, key=lambda p: p[1])[0]))
            rad = _rad(b, kop, belopp) if len(poster) > 1 else None
        if k["oppet"] <= 0:
            continue
        samma = _samma_part(text, kop.meta.get("text", ""))
        if samma and k["oppet"] == belopp:
            k.update(poang=100, skal="Samma butik och belopp")
        elif samma and rad:
            from .data import etikett
            k.update(poang=90, skal=f"Samma butik, raden {etikett(rad[0])}")
        elif samma and k["oppet"] > belopp:
            k.update(poang=_delpoang(e), skal="Samma butik" if _delpoang(e) == 60 else "Samma nummer")
        elif k["oppet"] == belopp:
            k.update(poang=40, skal="Samma belopp")
        else:
            k.update(_andel(kop, e, -bank, belopp))
        ut.append(k)
    ut.sort(key=lambda k: (k["poang"], k["datum"]), reverse=True)

    if nu := lankar(e):  # redan kvittad: visa det som gäller nu
        nu_n = {n for n, _, _ in nu}
        return ut, [k["nyckel"] for k in ut if k["nyckel"].split("|")[0] in nu_n]
    if not ut or ut[0]["poang"] < FORVAL:
        return ut, []
    if ut[0]["slag"] != betalare:
        return ut, [ut[0]["nyckel"]]
    # Ett företag betalar: ett utlägg på exakt beloppet, annars de äldsta tills beloppet är täckt.
    egna = sorted((k for k in ut if k["slag"] == betalare), key=lambda k: k["datum"])
    if exakt := next((k for k in egna if k["oppet"] == belopp), None):
        return ut, [exakt["nyckel"]]
    val, summa = [], Decimal(0)
    for k in egna:
        if summa >= belopp:
            break
        val.append(k["nyckel"])
        summa += k["oppet"]
    return ut, val


def inbetalningar_for(b, kop) -> tuple[list[dict], list[str]]:
    """Pengar in som kan gälla köpet. Även redan bokförda går att välja (flaggade i etiketten), men de väljs aldrig åt dig."""
    if "andra" not in b.cfg.fordringar:
        return [], []
    bank = -b.bankpost(kop).units.number
    oppet = bank - sum((n for (nyckel_, _), n in lankat(b).items() if nyckel_ == kop_nyckel(kop)), Decimal(0))
    stangda = {m["ym"] for m in b.manader() if m["stangd"]}
    ut = []
    for e in b.tx():
        if "id" not in e.meta or e.date < kop.date - dt.timedelta(days=DAGAR_FRAM):
            continue
        bp = b.bankpost(e)
        belopp, granskad = bp.units.number, e.flag != bok.FLAGGA_GRANSKA
        if not 0 < belopp <= oppet:
            continue
        etikett_ = "Pengar in"
        if granskad:
            ovr = [p.account for p in e.postings if p is not bp]
            if e.meta.get("kvittar") or e.date.strftime("%Y-%m") in stangda or not all(
                    a.startswith(("Inkomster", "Utgifter")) or a in b.cfg.fordringar.values() for a in ovr):
                continue  # redan kvittad, stängd månad eller en överföring
            from .data import etikett
            etikett_ = f"Bokförd som {etikett(ovr[0])}"
        k = _kandidat(e, "in", belopp, etikett=etikett_)
        if not granskad:
            if _samma_part(e.meta.get("text", ""), kop.meta.get("text", "")):
                k.update(poang=100 if belopp == oppet else _delpoang(e), skal="Samma butik och belopp" if belopp == oppet else "Samma butik" if _delpoang(e) == 60 else "Samma nummer")
            elif belopp == oppet:
                k.update(poang=40, skal="Samma belopp")
            else:
                k.update(_andel(kop, e, bank, belopp))
        ut.append(k)
    ut.sort(key=lambda k: (k["poang"], k["datum"]), reverse=True)
    return ut, [k["nyckel"] for k in ut[:1] if k["poang"] >= FORVAL]


def kvitta_kop(b, id_: str, inbetalningar: list[str], **bokforing) -> list[dict]:
    """Från köpets kort: kvitta det mot pengarna som kommit och bokför resten i samma steg.
    bokforing = argumenten till godkann() för resten. Behövs bara när något är kvar att bokföra."""
    with b._lock:
        b.ladda()
        if not inbetalningar:
            raise ValueError("Välj pengarna som kommit in")
        fore: list[dict] = []
        try:
            for i in dict.fromkeys(inbetalningar):
                fore = kvitta_mot(b, i, [kop_nyckel(b.hitta(id_))]) + fore  # senast ändrat först, så att ångra slutar i originalet
            kop = b.hitta(id_)
            if kop.flag == bok.FLAGGA_GRANSKA and -b.bankpost(kop).units.number > aterbetalt(b, kop):
                fore = b.godkann(id_, **bokforing) + fore
            return fore
        except Exception:
            b.angra(id_, fore)
            raise


def for_webben(kandidater: list[dict]) -> list[dict]:
    return [{**{n: v for n, v in k.items() if n != "kop"}, "oppet": float(k["oppet"])} for k in kandidater[:400]]


def _rad(b, kop, belopp: Decimal) -> tuple[str, str] | None:
    """Raden i ett uppdelat köp som har samma belopp som returen, som (kategori, delning)."""
    rad = b._rad_i_kop(kop, belopp)
    return rad if rad and rad[0].startswith("Utgifter") else None


def _motposter(b, k: dict, belopp: Decimal) -> list[tuple[str, Decimal]]:
    if k["slag"] == OGRANSKAT:
        return [(b.cfg.fordringar["andra"], -belopp)]
    if k["slag"] != KATEGORI:
        return [(b.cfg.fordringar[k["slag"]], -belopp)]
    poster = _kategoriposter(b, k["kop"])
    if len(poster) > 1 and (rad := _rad(b, k["kop"], belopp)):
        return bok.motposter(belopp, *rad, b.cfg)
    total, ut, kvar = sum(n for _, n in poster), [], belopp
    for konto, n in poster[:-1]:
        v = bok.kr(belopp * n / total)
        ut.append((konto, -v))
        kvar -= v
    return [*ut, (poster[-1][0], -kvar)]


def ren_meta(e) -> dict:
    return {k: v for k, v in e.meta.items()
            if k not in ("filename", "lineno", "forslag", "uppfoljning", "parkerad", "parkerad_anledning", "hoppad", "kvittar", "kvittad", "bokford")
            and not k.startswith("__")}


def ren_notering(e) -> str:
    s = e.narration or ""
    return "" if s.startswith(NOT_IN) or s == NOT_UT else s


def bild(b, ids) -> list[dict]:
    """Transaktionernas text just nu, för ångra."""
    return [{"id": i, "text": bok.hamta_id(Path(b.hitta(i).meta["filename"]), i)} for i in dict.fromkeys(ids)]


def berorda(b, e) -> list[str]:
    """Köp som blev bokförda av att e kvittades och därför öppnas igen om kvittningen tas bort."""
    finns = {x.meta.get("id"): x for x in b.tx()}
    return [n for n, slag, _ in lankar(e) if slag == OGRANSKAT and n in finns and finns[n].meta.get("kvittad")]


def losgor(b, e) -> None:
    """Ta bort effekten av en tidigare kvittning på köpen: de blir ogranskade igen."""
    for n in berorda(b, e):
        kop = b.hitta(n)
        bp = b.bankpost(kop)
        bok.ersatt_id(Path(kop.meta["filename"]), n, bok.formatera(
            kop.date, bok.FLAGGA_GRANSKA, kop.payee or "", ren_meta(kop),
            [(bp.account, bp.units.number), (OKATEGORISERAT, -bp.units.number)], notering=ren_notering(kop)))
        b.ladda(tvinga=True)


def kvitta_mot(b, id_: str, mot: list[str], mottagare: str = "", manad: str = "") -> list[dict]:
    """Bokför pengar in (id_) mot köpen i `mot`. Returnerar de gamla texterna för ångra."""
    with b._lock:
        b.ladda()
        e = b.hitta(id_)
        belopp = b.bankpost(e).units.number
        if belopp <= 0:
            raise ValueError("Bara pengar in kan kvittas mot ett köp")
        if not mot:
            raise ValueError("Välj vad pengarna gäller")
        # Kontrollera valet innan något skrivs. Slaget kan ha ändrats sedan sidan laddades, köpet är detsamma.
        fore = bild(b, [id_, *berorda(b, e)])
        try:
            losgor(b, e)
            e = b.hitta(id_)
            alla = kop_att_kvitta(b, e)[0]
            valda = []
            for m in dict.fromkeys(mot):
                k = next((k for k in alla if k["nyckel"] == m), None) or \
                    next((k for k in alla if k["nyckel"].split("|")[0] == m.split("|")[0]), None)
                if not k:
                    raise ValueError("Ett av köpen är redan kvittat – ladda om sidan")
                if k not in valda:
                    valda.append(k)
            kvar, lank, poster, hela = belopp, [], defaultdict(Decimal), []
            for k in valda:
                a = min(kvar, k["oppet"])
                if a <= 0:
                    raise ValueError("Du har valt fler köp än pengarna räcker till")
                kvar -= a
                lank.append(f"{kop_nyckel(k['kop'])} {k['slag']} {a:.2f}")
                for konto, n in _motposter(b, k, a):
                    poster[konto] += n
                if a == k["oppet"]:
                    hela.append(k)
            if kvar:
                slag = {k["slag"] for k in valda}
                if len(slag) > 1 or not slag <= set(b.cfg.fordringar):
                    raise ValueError(f"{kvar:.2f} kr blir över".replace(".", ",") + " – välj fler köp")
                poster[b.cfg.fordringar[slag.pop()]] -= kvar  # betalt i förskott: täcker nästa utlägg

            fore += bild(b, [k["kop"].meta["id"] for k in hela if "id" in k["kop"].meta
                             and k["kop"].meta["id"] not in {f["id"] for f in fore}])
            parkerade = [k["kop"].meta["id"] for k in valda if k["slag"] == OGRANSKAT and k not in hela and k["kop"].meta.get("parkerad")]
            fore += bild(b, [i for i in parkerade if i not in {f["id"] for f in fore}])
            meta = ren_meta(e) | {"kvittar": "; ".join(lank)}
            datum = b.bokforingsdatum(e, manad, meta)
            namn = ", ".join(dict.fromkeys(k["mottagare"] for k in valda))
            bp = b.bankpost(e)
            bok.ersatt_id(Path(e.meta["filename"]), id_, bok.formatera(
                datum, "*", mottagare or e.payee or "", meta, [(bp.account, belopp), *((k, n) for k, n in poster.items() if n)],
                sorted(set(e.tags or ()) - {bok.TAGG_FOLJUPP}), ren_notering(e) or NOT_IN + namn))
            for k in hela:
                kop = k["kop"]
                if k["slag"] == OGRANSKAT:
                    kb = b.bankpost(kop)
                    bok.ersatt_id(Path(kop.meta["filename"]), kop.meta["id"], bok.formatera(
                        kop.date, "*", kop.payee or "", ren_meta(kop) | {"kvittad": "ja"},
                        [(kb.account, kb.units.number), (b.cfg.fordringar["andra"], -kb.units.number)],
                        notering=ren_notering(kop) or NOT_UT))
            b.ladda(tvinga=True)
            for i in parkerade:  # resten av köpet ska granskas nu
                b.ta_upp(i)
            oppna = {u["nyckel"] for u in b.uppfoljningar()}
            for k in hela:  # t.ex. "Återbetalning": allt har kommit tillbaka
                if k["kop"].meta.get("id") in oppna:
                    b.stang_uppfoljning(k["kop"].meta["id"])
            return fore
        except Exception:
            b.angra(id_, fore)
            raise
