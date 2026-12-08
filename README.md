# ekonomi (verktyg)

Webbapp och CLI för hushållsbokföring med Beancount + Fava. Datan ligger i ett separat repo
(`~/Developer/ekonomi`); verktyget letar upp den via `ekonomi.yaml` i aktuell mapp eller dess föräldrar.

```sh
uv tool install --editable .   # gör kommandot `ekonomi` tillgängligt överallt
cd ~/Developer/ekonomi && ekonomi dev
uv run pytest
```

Första gången appen startas frågar den om du delar utgifter med någon annan (sambo, vän …) eller använder
den själv. Det går att ändra under **Inställningar** och sparas som `delar_med:` i `ekonomi.yaml`.
