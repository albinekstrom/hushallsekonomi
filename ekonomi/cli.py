"""Kommandon:  uv run ekonomi start | importera [filer...] | excel <fil.xlsx> [bankfiler...]"""

from __future__ import annotations

import argparse
import atexit
import os
import signal
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from . import bok, config


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="ekonomi", description="Hushållsbokföring med Beancount + Fava")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for namn, hjalp in (("dev", "Starta appen med automatisk omladdning (för utveckling)"), ("start", "Starta appen")):
        s = sub.add_parser(namn, help=hjalp)
        s.add_argument("--port", type=int, default=8000)
        s.add_argument("--utan-fava", action="store_true", help="starta inte Fava (rapporter)")
        s.add_argument("--utan-webblasare", action="store_true", help="öppna inte webbläsaren")
    i = sub.add_parser("importera", help="Importera kontoutdrag (standard: allt i inkorg/)")
    i.add_argument("filer", nargs="*", type=Path)
    i.add_argument("--konto", help="nyckel i ekonomi.yaml, t.ex. seb_betal (behövs första gången för SEB)")
    x = sub.add_parser("excel", help="Engångsimport av Excel-kassaboken")
    x.add_argument("xlsx", type=Path)
    x.add_argument("bankfiler", nargs="*", type=Path, help="kontoutdrag att lära kategorier från")
    xp = sub.add_parser("excelposter", help="Läs in de enskilda talen ur Excel-kassaboken (för Transaktioner); rör inte bokföringen")
    xp.add_argument("xlsx", type=Path)
    sub.add_parser("kontroll", help="Kontrollera att bokföringen går ihop (bean-check)")
    a = ap.parse_args(argv)
    cfg = config.ladda()

    if a.cmd in ("dev", "start"):
        kor_webb(cfg, a.port, dev=a.cmd == "dev", fava=not a.utan_fava, oppna=not a.utan_webblasare)

    if a.cmd == "importera":
        filer = a.filer or [p for p in sorted(cfg.inkorg.iterdir()) if p.is_file() and not p.name.startswith(".")]
        for r in bok.importera(cfg, filer, konto=a.konto):
            print(f"✗ {r.fil}: {r.fel}" if r.fel else f"✓ {r.fil} ({r.bank}): {r.nya} nya, {r.dubbletter} dubbletter, {r.fore_start} före startdatum")

    if a.cmd == "excel":
        from .excel import importera_excel

        for v in importera_excel(cfg, a.xlsx, a.bankfiler):
            print(v)

    if a.cmd == "excelposter":
        from .excel import POSTFIL, skriv_excelposter

        print(f"{skriv_excelposter(cfg, a.xlsx)} poster i historik/{POSTFIL}")

    if a.cmd == "kontroll":
        _, fel = bok.ladda_ledger(cfg)
        for f in fel:
            print(f"{f.source.get('filename')}:{f.source.get('lineno')}: {f.message}")
        print("OK" if not fel else f"{len(fel)} fel")
        sys.exit(1 if fel else 0)


def kor_webb(cfg: config.Config, port: int, dev: bool, fava: bool, oppna: bool = True) -> None:
    from .webb import skapa_app

    fava_port = port + 1
    # EKONOMI_FAVA_URL: Favas adress utifrån, t.ex. via tailscale serve (annars localhost).
    fava_url = (os.environ.get("EKONOMI_FAVA_URL") or f"http://127.0.0.1:{fava_port}/") if fava else None
    # Med omladdning körs appen i en barnprocess som startas om vid ändringar;
    # Fava och webbläsaren startas bara en gång, i huvudprocessen.
    huvudprocess = os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    if huvudprocess:
        if fava:
            p = subprocess.Popen(
                [str(Path(sys.executable).with_name("fava")), "--host", "127.0.0.1", "--port", str(fava_port), str(cfg.rot / "main.beancount")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            atexit.register(p.terminate)
            signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # så att Fava också stängs
        url = f"http://127.0.0.1:{port}/"
        print(f"\n  Ekonomi:    {url}\n  Rapporter:  {fava_url or '(av)'}\n  {'Laddar om automatiskt när koden ändras. ' if dev else ''}Ctrl+C för att stänga.\n")
        if oppna:
            threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    app = skapa_app(cfg.rot, fava_url)
    extra = [str(p) for p in (cfg.rot / "ekonomi.yaml", cfg.rot / "regler.yaml")]
    app.run(host="127.0.0.1", port=port, debug=dev, use_reloader=dev, extra_files=extra if dev else None)


if __name__ == "__main__":
    main()
