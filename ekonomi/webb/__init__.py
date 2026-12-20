"""Webbappen: ekonomi dev  (laddar om automatiskt vid kodändringar)."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from flask import Flask, jsonify, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

from .. import kvittning
from ..data import Bok, bokforingsar, delningar, sakert_forslag, sek


def skapa_app(rot: Path, fava_url: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
    b = Bok(rot)
    try:  # regelträffar (överföringar, lön …) bokförs direkt och visas aldrig i Granska
        if n := b.autobokfor():
            app.logger.info("Bokförde %d transaktioner automatiskt", n)
    except Exception:
        app.logger.exception("Automatisk bokföring misslyckades")

    app.jinja_env.filters["sek"] = sek
    app.jinja_env.filters["todate"] = lambda v: dt.date.fromisoformat(v) if isinstance(v, str) else v
    app.jinja_env.globals.update(fava_url=fava_url, idag=lambda: dt.date.today().isoformat())

    @app.before_request
    def _ladda():
        b.ladda()  # billigt: läser bara om när någon fil ändrats
        # Första start: partner-delen saknas i ekonomi.yaml -> fråga först.
        if not b.cfg.partner_installd and request.endpoint not in ("installningar", "api_installningar", "static"):
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "meddelande": "Gör klart inställningarna först"}), 400
            return redirect("/installningar")

    @app.context_processor
    def _gemensamt():
        return {"antal_granska": sum(1 for e in b.tx() if e.flag == "!" and "id" in e.meta and not e.meta.get("parkerad")),
                "fel": b.fel, "sida": request.endpoint, "git": b.git_status(),
                "vecka": dt.date.today().isocalendar()[1]}

    def ok(**kw):
        return jsonify({"ok": True, **kw})

    @app.errorhandler(Exception)
    def _fel(e):
        if isinstance(e, HTTPException):  # 404 m.m. är vanliga svar, inte fel
            return e
        if request.path.startswith("/api/"):
            if not isinstance(e, (ValueError, KeyError)):
                app.logger.exception("API-fel")
            return jsonify({"ok": False, "meddelande": str(e)}), 400
        raise e

    # ------------------------------------------------------------ sidor
    @app.get("/")
    def start():
        return redirect(f"/manad/{b.aktuell_manad()}")

    @app.get("/manad/<ym>")
    def manad(ym):
        if not re.fullmatch(r"\d{4}-\d{2}", ym):
            return redirect("/")
        return render_template("manad.html", m=b.manad(ym), s=b.partner(), foretag=b.foretagssaldon(), gs=b.git_status(),
                               kategorier=[k for k in b.kategorier() if k["konto"].startswith("Utgifter:")
                                           and k["konto"] != "Utgifter:Okategoriserat"],
                               bankval=[(k, v.namn) for k, v in b.cfg.konton.items() if not v.manuell])

    @app.get("/granska")
    def granska():
        ym = request.args.get("manad") or ""
        # Öppnad från Transaktioner men inte granskad än: visa den först i den vanliga kön, där det går att hoppa över.
        if (andra := request.args.get("andra")) and any(k["id"] == andra for k in b.att_granska()):
            return redirect(url_for("granska", id=andra))
        return render_template("granska.html", delningar=delningar(b.cfg), partner={"namn": b.cfg.partner.namn, "andel": round(b.cfg.partner.andel * 100)} if b.cfg.partner else None,
                               ym=ym, manadsnamn=b.manadsnamn(ym) if ym else "", andra=request.args.get("andra") or "")

    @app.get("/transaktioner/<ym>")
    def transaktioner_manad(ym):
        return redirect(f"/transaktioner?fran={ym}&till={ym}")

    @app.get("/transaktioner")
    def transaktioner():
        a = request.args
        def manad(v):
            try:
                return dt.date.fromisoformat(v + "-01").strftime("%Y-%m") if v and re.fullmatch(r"\d{4}-\d{2}", v) else None
            except ValueError:
                return None

        fran = manad(a.get("fran")) or b.aktuell_manad()
        till = manad(a.get("till")) or fran
        if till < fran:
            fran, till = till, fran
        f = {"delning": a.get("delning", ""), "kategori": a.get("kategori", ""), "konto": a.get("konto", "")}
        manader, d = [], dt.date.fromisoformat(b.forsta_manad() + "-01")
        while d <= dt.date.today():
            manader.append((d.strftime("%Y-%m"), b.manadsnamn(d.strftime("%Y-%m"))))
            d = (d + dt.timedelta(days=32)).replace(day=1)
        rader = b.transaktioner(fran, till, **f)
        return render_template("transaktioner.html", fran=fran, till=till, f=f, rader=rader, manader=manader[::-1],
                               delningar=delningar(b.cfg), konton=[*b.bankkonton().values(), "Excel"],
                               kategorier=[k for k in b.kategorier() if k["konto"].startswith(("Utgifter", "Inkomster"))],
                               behall=1 - b.cfg.partner.andel if b.cfg.partner else 1,
                               namn=b.manadsnamn(fran) if fran == till else f"{b.manadsnamn(fran)} – {b.manadsnamn(till)}")

    @app.get("/uppfoljning")
    @app.get("/oversikt")
    def gammal():
        return redirect("/")

    @app.get("/kassabok")
    def kassabok():
        visa = request.args.get("visa") if request.args.get("visa") in ("delat", "privat") else "alla"
        return render_template("kassabok.html", kb=b.kassabok(int(request.args.get("ar") or bokforingsar()), visa,
                                                              hela=request.args.get("hela") == "1"))

    @app.get("/sparande")
    def sparande():
        return render_template("sparande.html", sp=b.sparande())

    @app.get("/installningar")
    def installningar():
        p = b.cfg.partner
        return render_template("installningar.html", forsta=not b.cfg.partner_installd, p=p,
                               andel=round(p.andel * 100) if p else 40)

    @app.get("/fava")
    def fava():
        return redirect(fava_url or "/")

    # ------------------------------------------------------------ API
    @app.get("/api/granska")
    def api_granska():
        return ok(kort=b.att_granska(request.args.get("manad") or None, request.args.get("andra") or None),
                  kategorier=b.kategorier(), manader=b.bokforingsmanader(), parkerade=b.parkerade(), inlast=b.senast_inlast())

    @app.post("/api/godkann")
    def api_godkann():
        """Med "kvitta" (id på pengar in) kvittas köpet mot dem först, och resten bokförs."""
        d = request.get_json()
        val = dict(konto=d["konto"], delning=d["delning"], folj=d.get("folj", ""), mottagare=d.get("mottagare", ""),
                   notering=d.get("notering", ""), manad=d.get("manad", ""), delar=d.get("delar") or None,
                   personer=d.get("personer") or None)
        if d.get("kvitta"):
            return ok(tidigare=kvittning.kvitta_kop(b, d["id"], d["kvitta"], **val))
        return ok(tidigare=b.godkann(d["id"], **val))

    @app.post("/api/godkann-alla")
    def api_godkann_alla():
        ids = set(request.get_json()["ids"])
        klara = []
        for k in b.att_granska():
            if k["id"] in ids and sakert_forslag(k):
                klara.append({"id": k["id"], "tidigare": b.godkann(k["id"], k["konto"], k["delning"])})
        return ok(klara=klara)

    @app.post("/api/kvitta-mot")
    def api_kvitta_mot():
        """Pengar in (id) kvittas mot ett eller flera köp."""
        d = request.get_json()
        return ok(tidigare=kvittning.kvitta_mot(b, d["id"], d.get("mot") or [], d.get("mottagare", ""), d.get("manad", "")))

    @app.post("/api/kvitta")
    def api_kvitta():
        d = request.get_json()
        b.kvitta(d["fordran"], d["datum"], d.get("beskrivning", ""), str(d.get("belopp", "")), d.get("konto", ""),
                 d.get("delning", "privat"))
        return ok()

    @app.post("/api/manuell")
    def api_manuell():
        d = request.get_json()
        if d.get("ta_bort"):
            b.ta_bort_manuell(d["ta_bort"])
        else:
            b.ny_manuell(d["konto"], d["datum"], d.get("mottagare", ""), str(d.get("belopp", "")))
        return ok()

    @app.post("/api/parkera")
    def api_parkera():
        d = request.get_json()
        if d.get("ta_upp"):
            b.ta_upp(d["id"])
        else:
            b.parkera(d["id"], d.get("anledning", ""))
        return ok()

    @app.post("/api/hoppa")
    def api_hoppa():
        b.hoppa_over(request.get_json()["id"])
        return ok()

    @app.post("/api/angra")
    def api_angra():
        d = request.get_json()
        b.angra(d["id"], d["tidigare"])
        return ok()

    @app.post("/api/importera")
    def api_importera():
        inkorg = b.cfg.inkorg
        inkorg.mkdir(exist_ok=True)
        filer = []
        for f in request.files.getlist("filer"):
            namn = Path(f.filename or "").name
            if namn:
                f.save(inkorg / namn)
                filer.append(inkorg / namn)
        if not filer:
            raise ValueError("Inga filer valda")
        return ok(resultat=b.importera(filer, request.form.get("konto") or None))

    @app.post("/api/uppfoljning")
    def api_uppfoljning():
        d = request.get_json()
        if d.get("stang"):
            b.stang_uppfoljning(d["stang"])
        elif d.get("vanta"):
            b.vanta(d["vanta"], d.get("anledning"))
        elif d.get("sluta_vanta"):
            b.vanta(d["sluta_vanta"], None)
        elif d.get("oppna"):
            b.oppna_uppfoljning(d["oppna"])
        else:
            b.ny_uppfoljning(d.get("text", ""))
        return ok()

    @app.post("/api/manad")
    def api_manad():
        d = request.get_json()
        if d.get("stang"):
            return ok(meddelande=b.stang_manad(d["ym"]))
        b.markera(d["ym"], d["marke"], bool(d.get("pa", True)))
        return ok()

    @app.post("/api/sparande")
    def api_sparande():
        d = request.get_json()
        b.ny_sparande(d["datum"], d["varden"], d.get("notering", ""))
        return ok()

    @app.post("/api/installningar")
    def api_installningar():
        d = request.get_json()
        b.spara_partner(d.get("namn", "") if d.get("har_partner") else "", d.get("andel", ""), d.get("konto", ""))
        return ok()

    @app.post("/api/git")
    def api_git():
        d = request.get_json() or {}
        return ok(meddelande=b.git_spara((d.get("meddelande") or "").strip(), bool(d.get("push"))))

    return app
