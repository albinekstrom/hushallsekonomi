import datetime as dt
from decimal import Decimal
from pathlib import Path

from ekonomi import bok
from ekonomi.config import Bankkonto, Config, Partner, ladda, spara_partner
from ekonomi.forslag import Exempel, Forslagsmotor, delning_av, nyckel
from ekonomi.data import delningar, etikett, parter, tolka_snabb
from ekonomi.parsers import las_amex, las_seb, satt_id, tal


def cfg(tmp: Path = Path(".")) -> Config:
    return Config(
        rot=tmp,
        konton={"amex": Bankkonto("amex", "AMEX", "Skulder:AMEX", None)},
        kortmedlemmar={"KIM": "Kim"}, delning={"acme": "Acme AB (företaget betalar)"},
        fordringar={"acme": "Tillgångar:Fordringar:Acme"},
        partner=Partner("Kim", 0.4, "Tillgångar:Fordringar:Kim"),
        regler=[{"match": "BETALNING MOTTAGEN", "konto": "Tillgångar:Mellankonto"}],
    )


def test_tal():
    assert tal("516,00") == Decimal("516.00")
    assert tal("−12000,00") == Decimal("-12000.00")
    assert tal("-4000.000") == Decimal("-4000")
    assert tal("1 234,5") == Decimal("1234.5")


def test_amex():
    csv = (
        "Datum,Beskrivning,Kortmedlem,Konto #,Belopp\n"
        '12/05/2026,RESTAURANG EXEMPEL       STOCKHOLM,KIM K,-32003,"516,00"\n'
        '11/27/2026,"BETALNING MOTTAGEN, TACK",KIM K,-32003,"−12000,00"\n'
    )
    r = las_amex(csv)
    assert r[0].datum == dt.date(2026, 12, 5)
    assert r[0].belopp == Decimal("-516.00")
    assert r[0].mottagare == "RESTAURANG EXEMPEL"
    assert r[0].meta["kortmedlem"] == "KIM"
    assert r[1].belopp == Decimal("12000.00")


def test_seb():
    r = las_seb("Bokföringsdatum;Valutadatum;Verifikationsnummer;Text;Belopp;Saldo\n"
                "2026-11-25;2026-11-25;1234567890;LÖN;30000.000;35000.000\n")
    assert r[0].belopp == Decimal("30000") and r[0].text == "LÖN"


def test_id_skiljer_identiska_kop():
    csv = ("Datum,Beskrivning,Kortmedlem,Konto #,Belopp\n"
           '11/26/2026,WH STOCKHOLM,A,-1,"72,80"\n11/26/2026,WH STOCKHOLM,A,-1,"72,80"\n')
    a, b = las_amex(csv), las_amex(csv)
    satt_id(a), satt_id(b)
    assert a[0].id != a[1].id
    assert {r.id for r in a} == {r.id for r in b}  # stabilt mellan exporter


def test_motposter_delat():
    p = bok.motposter(Decimal("-100.01"), "Utgifter:Mat", "delat", cfg())
    assert p == [("Utgifter:Mat", Decimal("60.01")), ("Tillgångar:Fordringar:Kim", Decimal("40.00"))]
    assert sum(b for _, b in p) == Decimal("100.01")


def test_delning_av():
    c = cfg()
    assert delning_av([("Utgifter:Mat", Decimal(60)), ("Tillgångar:Fordringar:Kim", Decimal(40))], c) == ("Utgifter:Mat", "delat")
    assert delning_av([("Tillgångar:Fordringar:Kim", Decimal(40))], c) == ("Tillgångar:Fordringar:Kim", "partner")
    assert delning_av([("Utgifter:Mat", Decimal(40))], c) == ("Utgifter:Mat", "privat")


def test_forslag():
    idag = dt.date.today()
    m = Forslagsmotor(cfg(), [
        Exempel("MAXI ICA STORMARKNAD GO STOCKHOLM", "Utgifter:Mat", "delat", idag),
        Exempel("EPARK PERMIT1000001", "Utgifter:Bil", "privat", idag, mcc="PARKING"),
    ])
    assert m.foresla("BETALNING MOTTAGEN, TACK").kalla == "regel"
    f = m.foresla("MAXI ICA STORMARKNAD HO SOLNA")
    assert (f.konto, f.delning, f.kalla) == ("Utgifter:Mat", "delat", "historik")
    assert m.foresla("EPARK PERMIT1000002").konto == "Utgifter:Bil"
    assert m.foresla("OKAND BUTIK", mcc="PARKING").kalla == "bransch"
    assert m.foresla("HELT NY").kalla == "inget"


def test_nyckel():
    assert nyckel("Q*PENSTORE") == "PENSTORE"
    assert nyckel("HEMKOP STOCKHOLM VASA 07 STOCKHOLM") == nyckel("HEMKOP STOCKHOLM MAST 09 STOCKHOLM")


def test_tolka_snabb():
    k = parter(cfg())
    assert tolka_snabb("Hotell acme 1200,50", k) == ("Hotell", "Acme AB", Decimal("1200.50"))
    assert tolka_snabb("Bio kim 120", k) == ("Bio", "Kim", Decimal("120"))
    assert tolka_snabb("Biljetter 900", k) == ("Biljetter", "", Decimal("900"))
    assert tolka_snabb("undersök taxi", k) == ("undersök taxi", "", None)


def test_skriv_om(tmp_path):
    f = tmp_path / "x.beancount"
    f.write_text("2026-01-01 ! \"A\" \"\"\n  X 1\n  Y\n\n2026-01-02 ! \"B\" \"\"\n  X 2\n  Y\n")
    bok.skriv_om(f, {1: "2026-01-01 * \"A\" \"\"\n  X 1\n  Z 0\n  Y\n", 5: None})
    assert f.read_text() == "2026-01-01 * \"A\" \"\"\n  X 1\n  Z 0\n  Y\n\n"


def test_etikett():
    assert etikett("Utgifter:Rörligt:Hushåll-Restaurang") == "Hushåll & restaurang"
    assert etikett("Tillgångar:Fordringar:Kim") == "Fordran Kim"
    assert etikett("Tillgångar:Mellankonto") == "Överföring egna konton"


def test_namn_lars_per_butik():
    import datetime as dt
    from ekonomi.forslag import Exempel, Forslagsmotor
    from ekonomi.config import Config
    cfg = Config(rot=None, konton={}, kortmedlemmar={}, delning={}, fordringar={}, regler=[])
    m = Forslagsmotor(cfg, [
        Exempel("WH STOCKHOLM ODENPL 88", "Utgifter:Rörligt:Hushåll-Restaurang", "delat", dt.date(2026, 11, 2), namn="Willys Odenplan"),
        Exempel("ICA NARA X", "Utgifter:Rörligt:Hushåll-Restaurang", "delat", dt.date(2026, 11, 2), namn="ICA NARA X"),
    ])
    assert m.namn_for("WH STOCKHOLM ODENPL 12") == "Willys Odenplan"  # annat kvitto-/kassanummer
    assert m.namn_for("WH STOCKHOLM SOFO 12") == ""                     # annan butik
    assert m.namn_for("ICA NARA X") == ""                                  # banktexten igen är inget namnval
    m2 = Forslagsmotor(cfg, [Exempel("MAXI ICA STORMARKNAD GO STOCKHOLM", "x", "delat", dt.date(2026, 11, 2),
                                     namn="MAXI ICA STORMARKNAD GO")])
    assert m2.namn_for("MAXI ICA STORMARKNAD GO STOCKHOLM") == ""            # avkortad banktext


def test_sakert_forslag_kraver_tva_likadana():
    from ekonomi.data import sakert_forslag
    assert not sakert_forslag({"kalla": "historik", "liknande": 1, "sakerhet": 0.8})
    assert not sakert_forslag({"kalla": "historik", "liknande": 3, "sakerhet": 0.67})
    assert sakert_forslag({"kalla": "historik", "liknande": 2, "sakerhet": 1.0})
    assert not sakert_forslag({"kalla": "liknande", "liknande": 5, "sakerhet": 1.0})


def test_foretagsutlagg():
    from ekonomi.bok import motposter
    from ekonomi.forslag import delning_av
    c = cfg()
    c.fordringar["exempel"] = "Tillgångar:Fordringar:Exempel"
    assert motposter(Decimal("-503.30"), "", "exempel", c) == [("Tillgångar:Fordringar:Exempel", Decimal("503.30"))]
    assert delning_av([("Tillgångar:Fordringar:Exempel", Decimal("503.30"))], c) == ("Tillgångar:Fordringar:Exempel", "exempel")


def test_delningar_med_och_utan_partner():
    c = cfg()
    assert [k for k, _ in delningar(c)] == ["privat", "delat", "partner", "acme"]
    assert dict(delningar(c))["delat"] == "Delat"
    c.partner = None
    assert [k for k, _ in delningar(c)] == ["privat", "acme"]
    assert bok.motposter(Decimal(-100), "Utgifter:Mat", "privat", c) == [("Utgifter:Mat", Decimal(100))]
    import pytest
    with pytest.raises(ValueError):
        bok.motposter(Decimal(-100), "Utgifter:Mat", "delat", c)


def test_spara_partner(tmp_path):
    f = tmp_path / "ekonomi.yaml"
    f.write_text("# huvud\nkonton: {}\n# behålls\nfordringar:\n  acme: Tillgångar:Fordringar:Acme\n")
    assert not ladda(tmp_path).partner_installd
    spara_partner(tmp_path, Partner("Kim", 0.35, "Tillgångar:Fordringar:Kim"))
    c = ladda(tmp_path)
    assert c.partner_installd and c.partner.namn == "Kim" and c.partner.andel == 0.35
    spara_partner(tmp_path, None)
    c = ladda(tmp_path)
    assert c.partner_installd and c.partner is None
    assert f.read_text().count("delar_med") == 1 and "# behålls" in f.read_text()


def test_poster_i_formel():
    from ekonomi.excel import poster_i_formel

    belopp = lambda f, u=lambda *_: []: [b for b, _ in poster_i_formel(f, u)]  # noqa: E731
    assert belopp("=92+157.57+(674-299)+18.9*2") == [92, Decimal("157.57"), 375, Decimal("37.8")]
    assert belopp("=1+(10+20)/2") == [1, 5, 10]
    assert belopp("=5+100-30") == [5, 100, -30]
    assert belopp("=SUM(C1:C3)") == [] and belopp(500.0) == [500]
    ref = poster_i_formel("=7+D22*0.6", lambda k, r, f: [(Decimal(r), "delat")] if (k, r, f) == (4, 22, Decimal("0.6")) else [])
    assert ref == [(7, None), (22, "delat")]


def _kassabok(celler: dict[str, tuple]):
    """Två arbetsböcker som openpyxl läser dem: formler (wf) och uträknade värden (wv)."""
    import openpyxl

    wf, wv = openpyxl.Workbook(), openpyxl.Workbook()
    for wb in (wf, wv):
        wb.active.title = "Kassabok 2324"
    for ref, (formel, varde) in celler.items():
        wf.active[ref] = formel
        wv.active[ref] = varde
    return wv, wf


def test_excelposter_rest_dubbletter_och_par():
    from ekonomi.excel import Blad, excelposter

    wv, wf = _kassabok({
        "C1": ("JUL", "JUL"), "A2": ("Utgifter", "Utgifter"),
        "B3": ("Mat", "Mat"), "C3": ("=10+20+C10*0.6", 90),
        "B4": ("Hobby", "Hobby"), "C4": ("=SUM(C9:C9)+5", 55),       # okänd rad, går inte att dela upp
        "B5": ("Kläder", "Kläder"), "C5": ("=C10*0.6", 60),           # samma delade cell en gång till
        "B6": ("Bil", "Bil"), "C6": (40, 40),
        "C8": ("=C3+C4", 145),                                          # ser ut som summarad men inte över 6+7
        "B9": ("Totala utgifter", "Totala utgifter"),
        "A10": ("Delade utgifter", "Delade utgifter"), "C10": ("=40+60", 100),
    })
    blad = Blad(wv, wf, "Kassabok 2324")
    assert [d for _, _, d in blad.rader] == ["privat"] * 4  # Bil blir inte delad
    p = [(x["konto"].split(":")[-1], x["delning"], x["belopp"], x["min_del"], x["kalla"]) for x in excelposter(blad, None)]
    assert p == [
        ("Hushåll-Restaurang", "privat", -10, -10, "Kassabok 2324 C3"),
        ("Hushåll-Restaurang", "privat", -20, -20, "Kassabok 2324 C3"),
        ("Hushåll-Restaurang", "delat", -40, Decimal("-24"), "Kassabok 2324 C10"),
        ("Hushåll-Restaurang", "delat", -60, Decimal("-36"), "Kassabok 2324 C10"),
        ("Övrigt", "privat", -55, -55, "Kassabok 2324 C4 (rest)"),
        ("Bil", "privat", -40, -40, "Kassabok 2324 C6"),
    ]


def test_transaktioner_utan_historik_och_ogiltig_manad(tmp_path):
    from ekonomi.webb import skapa_app

    (tmp_path / "main.beancount").write_text('option "operating_currency" "SEK"\n', encoding="utf-8")
    (tmp_path / "ekonomi.yaml").write_text("konton: {}\ndelar_med: null\n", encoding="utf-8")
    c = skapa_app(tmp_path).test_client()
    assert c.get("/transaktioner").status_code == 200
    assert c.get("/transaktioner?fran=2025-13&till=2025-00").status_code == 200
