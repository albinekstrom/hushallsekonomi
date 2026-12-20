"""Kvittning mot en liten riktig bokföring på disk."""

import datetime as dt
from decimal import Decimal

import pytest

from ekonomi import bok, kvittning
from ekonomi.data import Bok

KONTON = ["Tillgångar:Bank", "Tillgångar:Fordringar:Kim", "Tillgångar:Fordringar:Acme", "Tillgångar:Fordringar:Andra",
          "Utgifter:Mat", "Utgifter:Kläder", "Utgifter:Okategoriserat"]


@pytest.fixture
def b(tmp_path):
    (tmp_path / "ekonomi.yaml").write_text(
        "delar_med: {namn: Kim, andel: 0.4, konto: 'Tillgångar:Fordringar:Kim'}\n"
        "konton:\n  bank: {namn: Bank, konto: 'Tillgångar:Bank', start: 2026-01-01}\n"
        "delning: {acme: Acme (företag), andra: Andra}\n"
        "fordringar: {acme: 'Tillgångar:Fordringar:Acme', andra: 'Tillgångar:Fordringar:Andra'}\n", encoding="utf-8")
    (tmp_path / "main.beancount").write_text(bok.HUVUD + 'include "konton.beancount"\ninclude "bokforing/*.beancount"\n', encoding="utf-8")
    (tmp_path / "konton.beancount").write_text(bok.HUVUD + "".join(f"2020-01-01 open {k}\n" for k in KONTON), encoding="utf-8")
    (tmp_path / "uppfoljning.beancount").write_text("")
    (tmp_path / "bokforing").mkdir()
    (tmp_path / "bokforing" / "2026-11.beancount").write_text(bok.HUVUD, encoding="utf-8")
    return Bok(tmp_path)


def rad(b, id_, dag, text, belopp, *poster, flagga="!", taggar=(), **meta):
    belopp = Decimal(str(belopp))
    poster = [(k, Decimal(str(n))) for k, n in poster] or [("Utgifter:Okategoriserat", -belopp)]
    bok.lagg_till(b.rot / "bokforing" / "2026-11.beancount",
                  bok.formatera(dt.date(2026, 11, dag), flagga, text, {"id": id_, "text": text, **meta},
                                [("Tillgångar:Bank", belopp), *poster], list(taggar)))
    b.ladda(tvinga=True)


def saldo(b, konto):
    assert not b.fel
    return sum((p.units.number for e in b.tx() for p in e.postings if p.account == konto), Decimal(0))


def kort(b, id_):
    return next(k for k in b.att_granska() if k["id"] == id_)


def filtext(b):
    return (b.rot / "bokforing" / "2026-11.beancount").read_text(encoding="utf-8")


def test_retur_av_ogranskat_kop_och_angra(b):
    rad(b, "k1", 1, "GOLFBUTIKEN", -1295, parkerad="2026-11-02")
    rad(b, "i1", 9, "GOLFBUTIKEN", 1295)
    fore = filtext(b)
    assert kort(b, "i1")["kvitta"] == ["k1|ogranskat"]
    gammal = kvittning.kvitta_mot(b, "i1", ["k1|ogranskat"])
    assert b.att_granska() == [] and b.parkerade() == []
    assert saldo(b, "Tillgångar:Fordringar:Andra") == saldo(b, "Utgifter:Okategoriserat") == 0
    assert all(not f["oppna"] for f in b.foretagssaldon())
    b.angra("i1", gammal)
    assert filtext(b) == fore


def test_fran_kopets_kort(b):
    rad(b, "k1", 1, "GOLFBUTIKEN", -1295)
    rad(b, "i1", 9, "GOLFBUTIKEN", 1295)
    assert kort(b, "k1")["kvitta"] == ["i1|in"]


def test_delvis_retur_innan_kopet_granskats(b):
    rad(b, "a1", 1, "MIDDAG", -300, ("Tillgångar:Fordringar:Andra", 300), flagga="*")
    rad(b, "k1", 2, "KLADBUTIKEN", -2740)
    rad(b, "i1", 9, "KLADBUTIKEN", 1000)
    kvittning.kvitta_mot(b, "i1", ["k1|ogranskat"])
    k = kort(b, "k1")
    assert (k["belopp"], k["tillbaka"]) == (-1740, 1000)
    andra = lambda: next(f for f in b.foretagssaldon() if f["nyckel"] == "andra")["oppna"]  # noqa: E731
    assert [o["belopp"] for o in andra()] == [300]  # returen äter inte upp någon annans skuld
    b.godkann("k1", "Utgifter:Kläder", "delat")
    assert saldo(b, "Utgifter:Kläder") == 1044 and saldo(b, "Tillgångar:Fordringar:Kim") == 696
    assert [o["belopp"] for o in andra()] == [300]


def test_foretag_betalar_ratt_utlagg(b):
    for i, n in enumerate((260, 500), 1):
        rad(b, f"k{i}", i, f"KOP {i}", -n, ("Tillgångar:Fordringar:Acme", n), flagga="*")
    rad(b, "i1", 9, "ACME AB", 500)
    assert kort(b, "i1")["kvitta"] == ["k2|acme"]  # exakt belopp, inte det äldsta
    kvittning.kvitta_mot(b, "i1", ["k2|acme"])
    assert [(o["id"], o["belopp"]) for o in b.foretagssaldon()[0]["oppna"]] == [("k1", 260)]


def test_foretag_betalar_flera_och_lite_till(b):
    for i, n in enumerate((260, 500), 1):
        rad(b, f"k{i}", i, f"KOP {i}", -n, ("Tillgångar:Fordringar:Acme", n), flagga="*")
    rad(b, "i1", 9, "ACME AB", 800)
    val = kort(b, "i1")["kvitta"]
    assert val == ["k1|acme", "k2|acme"]
    kvittning.kvitta_mot(b, "i1", val)
    assert saldo(b, "Tillgångar:Fordringar:Acme") == -40 and not b.foretagssaldon()[0]["oppna"]


def test_swish_for_delat_kop_minskar_bada_delarna(b):
    rad(b, "k1", 1, "RESTAURANG", -500, ("Utgifter:Mat", 300), ("Tillgångar:Fordringar:Kim", 200), flagga="*")
    rad(b, "i1", 3, "46700000000", 100)
    assert kort(b, "i1")["kvitta"] == []  # ingen gissning, men köpet går att välja
    kvittning.kvitta_mot(b, "i1", ["k1|kategori"])
    assert saldo(b, "Utgifter:Mat") == 240 and saldo(b, "Tillgångar:Fordringar:Kim") == 160
    rad(b, "i2", 4, "46700000000", 50)
    assert kort(b, "i2")["kandidater"][0]["oppet"] == 400


def test_retur_av_en_rad_stanger_inte_uppfoljningen_men_hela_gor(b):
    rad(b, "k1", 1, "SPORTBUTIKEN", -900, ("Utgifter:Kläder", 600), ("Utgifter:Mat", 300), flagga="*",
        taggar=["foljupp"], uppfoljning="Återbetalning")
    rad(b, "i1", 3, "SPORTBUTIKEN", 600)
    kvittning.kvitta_mot(b, "i1", kort(b, "i1")["kvitta"])
    assert saldo(b, "Utgifter:Kläder") == 0 and saldo(b, "Utgifter:Mat") == 300
    assert len(b.uppfoljningar()) == 1
    rad(b, "i2", 4, "SPORTBUTIKEN", 300)
    kvittning.kvitta_mot(b, "i2", ["k1|kategori"])
    assert not b.uppfoljningar()


def test_for_mycket_pengar_andrar_inget(b):
    rad(b, "k1", 1, "GOLFBUTIKEN", -100)
    rad(b, "i1", 9, "GOLFBUTIKEN", 150)
    fore = filtext(b)
    with pytest.raises(ValueError, match="blir över"):
        kvittning.kvitta_mot(b, "i1", ["k1|ogranskat"])
    assert filtext(b) == fore


def test_andra_sig_oppnar_kopet_igen(b):
    rad(b, "k1", 1, "GOLFBUTIKEN", -100)
    rad(b, "i1", 9, "GOLFBUTIKEN", 100)
    kvittning.kvitta_mot(b, "i1", ["k1|ogranskat"])
    assert b.att_granska(andra_id="i1")[0]["kvitta"] == ["k1|andra"]  # visar vad den är kvittad mot
    with pytest.raises(ValueError, match="kvittat"):
        b.godkann("k1", "Utgifter:Mat", "privat")
    kvittning.kvitta_mot(b, "i1", ["k1|andra"])  # spara utan ändring
    fore = b.godkann("i1", "Utgifter:Mat", "privat")
    assert kort(b, "k1")["belopp"] == -100 and "kvittar" not in b.hitta("i1").meta
    b.angra("i1", fore)
    assert b.att_granska() == []


def test_api(b):
    from ekonomi.webb import skapa_app
    rad(b, "k1", 1, "GOLFBUTIKEN", -100)
    rad(b, "i1", 9, "GOLFBUTIKEN", 100)
    c = skapa_app(b.rot).test_client()
    assert c.get("/api/granska").json["kort"]
    j = c.post("/api/kvitta-mot", json={"id": "i1", "mot": ["k1|ogranskat"]}).json
    assert j["ok"] and c.get("/api/granska").json["kort"] == []
    assert c.post("/api/angra", json={"id": "i1", "tidigare": j["tidigare"]}).json["ok"]
    assert len(c.get("/api/granska").json["kort"]) == 2


def test_hoppa_over_sparas_sist(b):
    for i in (1, 2, 3):
        rad(b, f"k{i}", i, f"BUTIK {i}", -100 * i)
    ids = lambda: [k["id"] for k in Bok(b.rot).att_granska()]  # ny läsning från disk, som efter omladdning
    assert ids() == ["k1", "k2", "k3"]
    b.hoppa_over("k1")
    assert ids() == ["k2", "k3", "k1"]
    b.hoppa_over("k2")
    b.hoppa_over("k1")
    assert ids() == ["k3", "k2", "k1"]
    b.godkann("k1", "Utgifter:Mat", "privat")
    b.hoppa_over("k1")  # redan granskad: inget händer
    assert filtext(b).count("hoppad") == 1 and not b.fel


def test_swish_for_halva_kopet_foreslas_men_valjs_inte(b):
    rad(b, "k1", 10, "RESTAURANG", -808)
    rad(b, "i1", 12, "46700000000", 404)
    k = kort(b, "i1")
    assert k["kandidater"][0]["nyckel"] == "k1|ogranskat" and k["kandidater"][0]["skal"].startswith("Hälften av 808")
    assert k["kvitta"] == []
    assert kort(b, "k1")["kandidater"][0]["skal"].startswith("Hälften")
    kvittning.kvitta_mot(b, "i1", ["k1|ogranskat"])
    b.godkann("k1", "Utgifter:Mat", "privat")
    assert saldo(b, "Utgifter:Mat") == 404 and saldo(b, "Tillgångar:Fordringar:Andra") == 0


def test_kvitta_fran_kopet_och_bokfor_resten_i_ett_steg(b):
    rad(b, "k1", 15, "PUBEN", -818)
    rad(b, "i1", 15, "46700000000", 404)
    fore = filtext(b)
    assert kort(b, "k1")["kandidater"][0]["skal"].startswith("Ungefär hälften")
    gammal = kvittning.kvitta_kop(b, "k1", ["i1"], konto="Utgifter:Mat", delning="privat")
    assert saldo(b, "Utgifter:Mat") == 414 and saldo(b, "Tillgångar:Fordringar:Andra") == 0
    assert b.att_granska() == []
    b.angra("k1", gammal)
    assert filtext(b) == fore


def test_kvitta_fran_kopet_flera_swishar_och_allt_tillbaka(b):
    rad(b, "k1", 10, "PUBEN", -300)
    rad(b, "i1", 11, "46700000001", 100)
    rad(b, "i2", 12, "46700000002", 200, ("Utgifter:Mat", -200), flagga="*")  # redan bokförd som något annat
    fore = filtext(b)
    assert {k["nyckel"] for k in kort(b, "k1")["kandidater"]} == {"i1|in", "i2|in"}
    gammal = kvittning.kvitta_kop(b, "k1", ["i1", "i2"], konto="", delning="privat")
    assert saldo(b, "Utgifter:Mat") == 0 and saldo(b, "Tillgångar:Fordringar:Andra") == 0 and b.att_granska() == []
    b.angra("k1", gammal)
    assert filtext(b) == fore


def test_kvitta_fran_kopet_utan_kategori_andrar_inget(b):
    rad(b, "k1", 10, "PUBEN", -300)
    rad(b, "i1", 11, "46700000001", 100)
    fore = filtext(b)
    with pytest.raises(ValueError):
        kvittning.kvitta_kop(b, "k1", ["i1"], konto="", delning="privat")
    assert filtext(b) == fore


def test_kvitta_bokfort_kop_fran_kopets_kort(b):
    rad(b, "k1", 10, "PUBEN", -300, ("Utgifter:Mat", 300), flagga="*")
    rad(b, "i1", 11, "46700000001", 100)
    assert b.att_granska(andra_id="k1")[0]["kandidater"][0]["nyckel"] == "i1|in"
    kvittning.kvitta_kop(b, "k1", ["i1"], konto="", delning="privat")
    assert saldo(b, "Utgifter:Mat") == 200


def test_parkerat_kop_tas_upp_nar_en_del_kvittas(b):
    rad(b, "k1", 10, "46700000001", -1900, parkerad="2026-11-10")
    rad(b, "i1", 12, "46700000001", 1000)
    assert [k["id"] for k in b.att_granska()] == ["i1"] and kort(b, "i1")["kvitta"] == []  # samma nummer räcker inte
    fore = filtext(b)
    gammal = kvittning.kvitta_mot(b, "i1", ["k1|ogranskat"])
    assert kort(b, "k1")["belopp"] == -900
    b.angra("i1", gammal)
    assert filtext(b) == fore


def test_ogranskad_fran_transaktioner_oppnas_i_kon(b):
    from ekonomi.webb import skapa_app
    rad(b, "k1", 1, "PUBEN", -100)
    rad(b, "k2", 2, "PUBEN", -100, ("Utgifter:Mat", 100), flagga="*")
    c = skapa_app(b.rot).test_client()
    assert c.get("/granska?andra=k1&manad=2026-11").location.endswith("/granska?id=k1")
    assert c.get("/granska?andra=k2&manad=2026-11").status_code == 200  # redan bokförd: ändra som vanligt
