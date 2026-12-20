// Granska transaktioner ett kort i taget (Tinder-stil).
(() => {
  const FOLJ = ["Undersök", "Väntar på retur"];
  const KALLA = {
    regel: ["grön", "Fast regel"],
    historik: ["grön", "Känt köp"],
    kvitta: ["grön", "Hittade vad det hör till"],
    bokford: ["grön", "Bokförd – ändra och spara"],
    liknande: ["gul", "Liknande köp"],
    bransch: ["orange", "Gissning från branschkod"],
    inget: ["röd", "Okänt – välj kategori"],
  };
  const el = (id) => document.getElementById(id);
  const kortlek = el("kortlek");

  let kort = [];          // kvar att granska
  let kategorier = [];
  let manader = [];       // [ym, namn] som går att bokföra i
  const forst = new URLSearchParams(location.search).get("id");  // kort att visa först (från "Ta upp")
  let totalt = 0;
  let klara = 0;
  const angra = [];       // [{id, tidigare, kort}]
  let visaAlla = false;
  let sok = "";

  const namn = (konto) => kategorier.find((k) => k.konto === konto)?.namn || konto.split(":").pop();

  let parkerade = [];
  let inlast = [];        // senaste transaktionen per bankkonto
  const tillbaka = () => window.ANDRA ? "/transaktioner/" + (window.MANAD || "") : window.MANAD ? "/manad/" + window.MANAD : "/";

  async function ladda() {
    const j = await api.get("/api/granska" + (window.ANDRA ? "?andra=" + window.ANDRA : window.MANAD ? "?manad=" + window.MANAD : ""));
    kort = j.kort;
    parkerade = j.parkerade || [];
    inlast = j.inlast || [];
    if (forst) kort.sort((a, b) => (b.id === forst) - (a.id === forst));
    kategorier = j.kategorier;
    manader = j.manader;
    totalt = kort.length + klara;
    rita();
  }

  function sakra() {
    // Samma regel som sakert_forslag() i data.py: minst 2 tidigare köp, alla bokförda likadant.
    return kort.filter((k) => k.kalla === "historik" && k.liknande >= 2 && k.sakerhet >= 0.999);
  }

  function rita() {
    const n = klara + kort.length;
    el("framsteg-text").textContent = kort.length ? `${klara + 1} av ${n}` : `Klart – ${klara} granskade`;
    el("framsteg-stapel").style.width = `${n ? (klara / n) * 100 : 100}%`;
    el("angra").disabled = !angra.length;
    const s = sakra();
    el("banner").hidden = s.length < 2;
    el("banner-text").textContent = `${s.length} säkra förslag`;
    el("alla-sakra").textContent = `Godkänn alla ${s.length}`;

    if (!kort.length) {
      kortlek.innerHTML = `<div class="kort tomt"><svg class="stor-ikon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>
        <h2>${window.ANDRA ? "Ändringen är sparad" : "Allt är granskat"}</h2>
        ${!window.ANDRA && parkerade.length ? `<table class="parkerade"><thead><tr><th colspan="3">Parkerade</th><th></th></tr></thead>
          ${parkerade.map((p) => `<tr><td class="datum">${esc(p.datum)}</td><td>${esc(p.mottagare)}</td><td class="n">${fmt(Math.abs(p.belopp))} kr</td>
            <td class="n"><a href="/granska?id=${encodeURIComponent(p.id)}" data-ta-upp-granska="${esc(p.id)}">Ta upp</a></td></tr>`).join("")}</table>` : ""}
        <a class="knapp primar" href="${tillbaka()}">${window.ANDRA ? "Tillbaka till transaktionerna" : "Tillbaka till månaden"}</a></div>`;
      kortlek.querySelectorAll("[data-ta-upp-granska]").forEach((a) => a.onclick = async (e) => {
        e.preventDefault();
        await api.post("/api/parkera", { id: a.dataset.taUppGranska, ta_upp: true });
        location.href = a.href;
      });
      return;
    }
    const k = kort[0];
    const [farg, kallaText] = KALLA[k.kalla] || KALLA.inget;
    const klar = kanGodkannas(k);
    el("uppläsning").textContent = `${k.mottagare}, ${k.belopp_text} kronor. ${kallaText}.`;
    const ut = k.belopp < 0;
    const P = window.PARTNER;
    const val = valda(k);

    kortlek.innerHTML = `
      <article class="kort" id="kort">
        <div class="kort-huvud">
          <span>${esc(k.bank)}${k.kort && k.kort === P?.namn ? ` · <span class="tagg lila">${esc(k.kort)}s kort</span>` : ""}</span>
          <span>${datum(k.datum)}</span>
        </div>
        <input class="mottagare" id="mottagare" value="${esc(k.mottagare)}" title="Klicka för att byta namn">
        <div class="detalj">${[k.text !== k.mottagare ? k.text : "", k.ort, k.mcc, k.valuta].filter(Boolean).map(esc).join(" · ")}</div>
        <div class="belopp ${ut ? "" : "plus"}">${ut ? "" : "+"}${esc(k.belopp_text.replace("−", ""))} kr</div>
        <div class="kalla"><span class="prick ${farg}"></span>${kallaText + (k.liknande && k.kalla !== "kvitta" ? ` · ${k.liknande} tidigare` : "")}</div>
        ${k.tillbaka ? `<p class="tillbaka">${fmt(k.tillbaka)} kr av ${esc(k.hela_text)} kr har redan kommit tillbaka. Bokför resten.</p>` : ""}
        <div class="segment lagen" role="group" aria-label="Vad är det här?">
          ${lagen(k).map(([v, t]) => `<button data-lage="${v}" class="${v === lage(k) ? "vald" : ""}" aria-pressed="${v === lage(k)}">${t}</button>`).join("")}
        </div>
        ${{ utgift: utgiftFalt, utlagg: utlaggFalt, kvitta: kvittaFalt }[lage(k)](k)}
        ${flerFalt(k)}

        <div class="knappar">
          <button class="hoppa" id="hoppa"><kbd>←</kbd> ${k.andras ? "Avbryt" : "Hoppa över"}</button>
          <button class="primar godkann" id="godkann" ${klar ? "" : "disabled"}>${val.length ? "Kvitta" : k.andras ? "Spara" : "Godkänn"} <kbd>→</kbd></button>
        </div>
      </article>`;
    koppla(k);
  }

  // ---------------------------------------------------------------- kvittning
  const UTLAGG = (d) => !["privat", "delat", "partner"].includes(d);
  const delningsnamn = (d) => window.DELNINGAR.find(([v]) => v === d)?.[1] || d;
  const iFordran = (konto) => (konto || "").includes(":Fordringar:");
  const HUSHALL = window.DELNINGAR.filter(([v]) => !UTLAGG(v));
  const FORDRINGAR = window.DELNINGAR.filter(([v]) => UTLAGG(v));

  // Ett kort är alltid en av de här sakerna. Läget styr vilka fält som visas och vad som bokförs.
  // Pengar in från en känd vän: gissa inte åt användaren att köpet saknas, låt hen välja köpet.
  const osaker = (k) => k.belopp > 0 && !k.rord && k.kalla !== "bokford" && k.kalla !== "regel" && !(k.liknande >= 2 && k.sakerhet >= 0.999);
  const lagen = (k) => k.belopp < 0 ? [["utgift", "Utgift"], ["utlagg", "Utlägg"], ["kvitta", "Kvitta"]].filter(([v]) => v !== "utlagg" || FORDRINGAR.length)
    : [["kvitta", "Kvitta"], ["utgift", "Inkomst"]];
  function lage(k) {
    if (k.lage) return k.lage;
    if (osaker(k) && (UTLAGG(k.delning) || iFordran(k.konto))) { k.delning = "privat"; k.konto = ""; }
    if (k.kvitta?.length) return "kvitta";
    if (k.delar) return "utgift";  // uppdelat på flera kategorier
    const fordran = UTLAGG(k.delning) || iFordran(k.konto);
    if (k.belopp < 0) return fordran && FORDRINGAR.length ? "utlagg" : "utgift";
    return fordran || !k.konto ? "kvitta" : "utgift";
  }
  function bytLage(k, v) {
    k.lage = v;
    k.rord = true;
    k.delar = null;
    k.personer = k.hushall = 1;
    if (iFordran(k.konto)) k.konto = "";
    if (v === "utlagg" ? !UTLAGG(k.delning) : UTLAGG(k.delning)) k.delning = v === "utlagg" ? "" : "privat";
    kvittaSok = ""; kvittaAlla = false;
    rita();
  }
  const valda = (k) => lage(k) !== "kvitta" ? [] : (k.kandidater || []).filter((c) => (k.kvitta || []).includes(c.nyckel));
  // Köpets kort i läget Kvitta: det som är kvar att bokföra. Redan bokförda köp justeras av kvittningen själv.
  const rest = (k) => k.belopp < 0 && valda(k).length && k.kalla !== "bokford" ? avrunda(-k.belopp - summa(valda(k))) : 0;

  function delningFalt(k, val, rubrik, belopp) {
    const P = window.PARTNER, d = k.delning;
    const del = !P ? 0 : d === "delat" ? belopp * P.andel / 100 : d === "partner" ? belopp : 0;
    return val.length < 2 ? "" : `<div class="falt">
          <label>${rubrik}</label>
          <div class="segment" style="grid-template-columns: repeat(${val.length}, 1fr)">
            ${val.map(([v, t]) => `<button data-delning="${v}" class="${v === d ? "vald" : ""}">${esc(t)}</button>`).join("")}
          </div>
          ${del ? `<div class="dampat liten">${esc(P.namn)}: ${fmt(del)} kr</div>` : ""}
        </div>`;
  }

  function kategoriFalt(k, rubrik) {
    return `<div class="falt">
          <label>${rubrik}${k.konto || k.delning === "partner" ? "" : ' <span class="krav">välj en</span>'}</label>
          <div class="chips" id="kat-chips">${kategoriChips(k)}</div>
          <div class="rad">
            <input type="search" id="kat-sok" placeholder="Sök kategori (/)" value="${esc(sok)}">
            <button class="lank" id="visa-alla">${visaAlla ? "Färre" : "Alla kategorier"}</button>
          </div>
        </div>`;
  }

  const utgiftFalt = (k) => k.delar ? uppdelning(k)
    : kategoriFalt(k, "Kategori") + delningFalt(k, HUSHALL, k.belopp < 0 ? "Vem betalar?" : "Vems pengar?", Math.abs(k.belopp));

  // Utlägg: någon annan ska betala tillbaka, allt eller sin del.
  function utlaggFalt(k) {
    const vem = `<div class="falt">
          <label>Vem ska betala tillbaka?${UTLAGG(k.delning) && k.delning ? "" : ' <span class="krav">välj en</span>'}</label>
          <div class="segment" style="grid-template-columns: repeat(${FORDRINGAR.length}, 1fr)">
            ${FORDRINGAR.map(([v, t]) => `<button data-delning="${v}" class="${v === k.delning ? "vald" : ""}">${v === "andra" ? "Vän / annan" : esc(t)}</button>`).join("")}
          </div>`;
    if (k.delning !== "andra") return `${vem}${k.delning ? `<div class="dampat liten">${fmt(-k.belopp)} kr väntar på ${esc(delningsnamn(k.delning))}. Räknas inte som din utgift.</div>` : ""}</div>`;
    const pers = k.personer || 1, hus = Math.min(k.hushall || 1, pers - 1 || 1);
    const min = pers > 1 ? avrunda(-k.belopp * hus / pers) : 0;
    const egen = { ...k, delning: k.egen || "privat" };
    return `${vem}
          <div class="personer">
            <span>Delas på</span>
            <button class="steg-knapp" data-pers="-1" aria-label="Färre personer" ${pers < 2 ? "disabled" : ""}>−</button>
            <b>${pers}</b>
            <button class="steg-knapp" data-pers="1" aria-label="Fler personer">+</button>
            <span>${pers === 1 ? "(de betalar allt)" : "personer"}</span>
            ${pers > 2 ? `<span class="dampat">varav</span>
              <button class="steg-knapp" data-hus="-1" aria-label="Färre i hushållet" ${hus < 2 ? "disabled" : ""}>−</button>
              <b>${hus}</b>
              <button class="steg-knapp" data-hus="1" aria-label="Fler i hushållet" ${hus >= pers - 1 ? "disabled" : ""}>+</button>
              <span class="dampat">i hushållet</span>` : ""}
          </div>
          <div class="liten">Du ska få tillbaka <b>${fmt(-k.belopp - min)} kr</b>${min ? ` · Din del <b>${fmt(min)} kr</b>` : ""}</div>
        </div>
        ${pers > 1 ? kategoriFalt(egen, "Kategori för din del") + delningFalt(egen, HUSHALL.filter(([v]) => v !== "partner"), "Vem betalar din del?", min).replaceAll("data-delning", "data-egen") : ""}`;
  }

  function flerFalt(k) {
    const r = rest(k), bara = lage(k) === "kvitta" && k.belopp < 0 && !r;  // bara en kvittning: inget eget att bokföra
    const andrat = k.folj || (k.manad && k.manad !== (k.bankmanad || k.datum.slice(0, 7)));
    return `<details class="falt fler" id="fler" ${flerOppen || andrat ? "open" : ""}>
          <summary>Fler val</summary>
          ${lage(k) === "utgift" && !k.delar ? `<button class="lank dela-upp" id="dela-upp">Dela upp på flera kategorier</button>` : ""}
          <div class="rad" ${bara ? "hidden" : ""}><label for="manad-val">Bokförs i</label>
            <select id="manad-val">${manadsval(k)}</select></div>
          <div class="chips" ${valda(k).length && !r ? "hidden" : ""}><span class="dampat liten">Påminn mig:</span>
            ${FOLJ.map((f) => `<button class="chip ${k.folj === f ? "vald" : ""}" data-folj="${f}">${f}</button>`).join("")}</div>
          <input type="text" id="folj" placeholder="Anteckning" value="${esc(k.folj || "")}">
          ${k.andras ? "" : `<button class="lank dela-upp" id="parkera">Parkera: ta bort ur kön tills jag tar upp den (P)</button>`}
        </details>`;
  }
  const summa = (lista) => avrunda(lista.reduce((s, c) => s + c.oppet, 0));
  let kvittaSok = "", kvittaAlla = false, flerOppen = false;

  function kvittaRader(k) {
    const q = kvittaSok.trim().toLowerCase();
    const val = valda(k);
    const traff = (c) => `${c.mottagare} ${c.etikett} ${c.datum} ${datum(c.datum)} ${fmt(c.oppet)} ${c.oppet}`.toLowerCase().includes(q);
    // Troliga först, sedan det som ligger närmast i tid.
    const avstand = (c) => Math.abs(new Date(c.datum) - new Date(k.datum));
    const ovriga = k.kandidater.filter((c) => !val.includes(c) && (!q || traff(c)))
      .sort((a, b) => (b.poang > 0) - (a.poang > 0) || (a.poang > 0 ? b.poang - a.poang : avstand(a) - avstand(b)));
    const visas = ovriga.slice(0, kvittaAlla ? 60 : Math.max(2, 6 - val.length));
    const rader = [...val, ...visas].map((c) => `<button class="kvitta-rad ${val.includes(c) ? "vald" : ""}" data-kvitta="${esc(c.nyckel)}" aria-pressed="${val.includes(c)}">
        <span class="kvitta-vad"><b>${esc(c.mottagare)}</b><small>${datum(c.datum)} · ${esc(c.etikett)}${c.skal && c.skal !== c.etikett ? ` · <em>${esc(c.skal)}</em>` : ""}</small></span>
        <span class="kvitta-kr">${fmt(c.oppet)} kr</span></button>`).join("");
    const fler = ovriga.length - visas.length;
    return (rader || `<span class="dampat liten">${q ? "Inget matchar." : k.belopp < 0 ? "Inga insättningar som ryms i köpet." : "Inga köp att kvitta mot."}</span>`)
      + (fler > 0 && !kvittaAlla ? `<button class="lank dela-upp" data-kvitta-fler>Visa fler (${fler})</button>` : "");
  }

  function kvittaLage(k) {
    const val = valda(k), belopp = Math.abs(k.belopp), s = summa(val);
    if (k.belopp < 0) return k.kalla === "bokford" ? "Köpets utgift minskar med det som kommit tillbaka."
      : rest(k) > 0 ? `Din del är <b>${fmt(rest(k))} kr</b>. Välj kategori för den nedan.` : "Allt är tillbaka. Köpet syns inte som utgift.";
    if (s === belopp) return "Går jämnt upp.";
    if (s > belopp) return val.some((c) => c.slag === "ogranskat") ? `${fmt(s - belopp)} kr är kvar av köpet. Du bokför det på nästa kort.`
      : `${fmt(s - belopp)} kr är kvar av ${val.length > 1 ? "köpen" : "köpet"} efteråt.`;
    return forskott(val) ? `${fmt(belopp - s)} kr mer än utläggen. Det räknas av mot nästa utlägg.`
      : `<span class="neg">${fmt(belopp - s)} kr blir över. Välj ett köp till.</span>`;
  }

  // Alla valda är utlägg för samma part: då får pengarna vara fler än utläggen.
  const forskott = (val) => val.length && val.every((c) => c.slag === val[0].slag) && !["kategori", "ogranskat", "in"].includes(val[0].slag);
  const kvittaOk = (k) => k.belopp < 0 || summa(valda(k)) >= Math.abs(k.belopp) || forskott(valda(k));

  function kvittaFalt(k) {
    const val = valda(k), ut = k.belopp < 0, r = rest(k);
    return `<div class="falt">
          <label for="kvitta-sok">${ut ? "Vilka pengar har du fått för köpet?" : "Vilket köp gäller pengarna?"}</label>
          <input type="search" id="kvitta-sok" placeholder="Sök namn, belopp eller datum (K)" value="${esc(kvittaSok)}">
          <div class="kvitta-lista" id="kvitta-lista">${kvittaRader(k)}</div>
          ${val.length ? `<div class="liten" id="kvitta-lage">${kvittaLage(k)}</div>` : ""}
          ${val.length || !inlast.length ? "" : `<div class="dampat liten">Senast inläst: ${inlast.map((i) => `${esc(i.namn)} ${kortDatum(i.datum)}`).join(", ")}</div>`}
        </div>
        ${!ut && !val.length && FORDRINGAR.length ? `<div class="falt">
          <label>Finns inte köpet i listan? Välj vem som betalat, så räknas det av mot nästa utlägg.</label>
          <div class="chips">${FORDRINGAR.map(([v, t]) => `<button class="chip ${v === k.delning ? "vald" : ""}" data-delning="${v}">${v === "andra" ? "Vän / annan" : esc(t)}</button>`).join("")}</div>
        </div>` : ""}
        ${r > 0 ? kategoriFalt(k, `Kategori för din del, ${fmt(r)} kr`) + delningFalt(k, HUSHALL, "Vem betalar din del?", r) : ""}`;
  }

  function valjKvitta(k, nyckel) {
    const val = valda(k), ny = k.kandidater.find((c) => c.nyckel === nyckel), total = Math.abs(k.belopp);
    k.lage = "kvitta";
    if (val.includes(ny)) k.kvitta = val.filter((c) => c !== ny).map((c) => c.nyckel);
    // Får det inte plats ett till byter klicket val. Annars läggs det till.
    else if (k.belopp < 0 ? summa([...val, ny]) > total : summa(val) >= total) k.kvitta = [nyckel];
    else k.kvitta = [...val.map((c) => c.nyckel), nyckel];
    if (UTLAGG(k.delning)) k.delning = "privat";
    if (iFordran(k.konto)) k.konto = "";
    k.rord = true;
    kvittaSok = "";
    rita();
  }

  function kopplaKvitta(k) {
    const rader = () => {
      kortlek.querySelectorAll("[data-kvitta]").forEach((b) => b.onclick = () => valjKvitta(k, b.dataset.kvitta));
      const fler = kortlek.querySelector("[data-kvitta-fler]");
      if (fler) fler.onclick = () => { kvittaAlla = true; el("kvitta-lista").innerHTML = kvittaRader(k); rader(); };
    };
    rader();
    const s = el("kvitta-sok");
    if (!s) return;
    s.oninput = () => { kvittaSok = s.value; el("kvitta-lista").innerHTML = kvittaRader(k); rader(); };
    s.onkeydown = (e) => {
      if (e.key === "Escape") { kvittaSok = ""; rita(); }
      if (e.key !== "Enter") return;
      e.preventDefault();
      e.stopPropagation();  // Enter väljer den första träffen, den godkänner inte kortet
      const forsta = kvittaSok && kortlek.querySelector("[data-kvitta]:not(.vald)");
      if (forsta) valjKvitta(k, forsta.dataset.kvitta);
    };
  }

  // ---------------------------------------------------------------- uppdelning på flera kategorier
  const tal = (v) => parseFloat(String(v ?? "").replace(/\s/g, "").replace(",", ".")) || 0;
  const avrunda = (v) => Math.round(v * 100) / 100;

  function delaUpp(k) {
    k.lage = "utgift";
    const total = Math.abs(k.belopp);
    k.delar = [{ konto: k.konto, delning: k.delning, belopp: total }, { konto: "", delning: "privat", belopp: 0 }];
    k.rord = true;
    rita();
    kortlek.querySelector('[data-del-belopp="1"]')?.focus();
  }

  // Första raden får det som blir kvar, så du bara skriver beloppen för de andra.
  function rakna(k) {
    const total = Math.abs(k.belopp);
    const ovriga = k.delar.slice(1).reduce((s, d) => s + tal(d.belopp), 0);
    k.delar[0].belopp = avrunda(total - ovriga);
    return k.delar[0].belopp;
  }

  function uppdelning(k) {
    rakna(k);
    const grupper = {};
    kategorier.filter((c) => c.konto !== "Utgifter:Okategoriserat").forEach((c) => (grupper[c.grupp] ||= []).push(c));
    const katVal = (vald) => `<option value="">Välj kategori</option>` + Object.entries(grupper).map(([g, cs]) =>
      `<optgroup label="${esc(g)}">${cs.map((c) => `<option value="${esc(c.konto)}" ${c.konto === vald ? "selected" : ""}>${esc(c.namn)}</option>`).join("")}</optgroup>`).join("");
    const delVal = (vald) => window.DELNINGAR.map(([v, t]) => `<option value="${v}" ${v === vald ? "selected" : ""}>${esc(t)}</option>`).join("");
    return `
        <div class="falt">
          <label>Uppdelning <button class="lank" id="sluta-dela">Avbryt</button></label>
          <table class="delar">
            ${k.delar.map((d, i) => `<tr>
              <td><select data-del-konto="${i}" aria-label="Kategori rad ${i + 1}">${katVal(d.konto)}</select></td>
              <td><select data-del-delning="${i}" aria-label="Delning rad ${i + 1}">${delVal(d.delning)}</select></td>
              <td class="n"><input data-del-belopp="${i}" inputmode="decimal" aria-label="Belopp rad ${i + 1}"
                value="${i === 0 ? fmt(d.belopp) : (d.belopp ? String(d.belopp).replace(".", ",") : "")}" ${i === 0 ? 'readonly title="Resten av beloppet"' : ""}></td>
              <td>${i > 1 ? `<button class="lank" data-del-bort="${i}" aria-label="Ta bort rad ${i + 1}">Ta bort</button>` : ""}</td>
            </tr>`).join("")}
          </table>
          <div class="rad"><button class="dampad" id="ny-del">Lägg till rad</button>
            <span class="dampat liten" id="del-info"></span></div>
        </div>`;
  }

  function kopplaDelar(k) {
    const uppdatera = () => {
      const forsta = rakna(k);
      kortlek.querySelector('[data-del-belopp="0"]').value = fmt(forsta);
      el("del-info").textContent = forsta < 0 ? `Raderna är ${fmt(-forsta)} kr för mycket` : "Första raden får det som blir kvar";
      el("godkann").disabled = !kanGodkannas(k);
    };
    kortlek.querySelectorAll("[data-del-konto]").forEach((x) => x.onchange = () => { k.delar[+x.dataset.delKonto].konto = x.value; uppdatera(); });
    kortlek.querySelectorAll("[data-del-delning]").forEach((x) => x.onchange = () => { k.delar[+x.dataset.delDelning].delning = x.value; uppdatera(); });
    kortlek.querySelectorAll("[data-del-belopp]").forEach((x) => x.oninput = () => { k.delar[+x.dataset.delBelopp].belopp = tal(x.value); uppdatera(); });
    kortlek.querySelectorAll("[data-del-bort]").forEach((x) => x.onclick = () => { k.delar.splice(+x.dataset.delBort, 1); rita(); });
    el("ny-del").onclick = () => { k.delar.push({ konto: "", delning: "privat", belopp: 0 }); rita(); kortlek.querySelector(`[data-del-belopp="${k.delar.length - 1}"]`)?.focus(); };
    el("sluta-dela").onclick = () => { k.delar = null; rita(); };
    uppdatera();
  }

  function manadsval(k) {
    const bank = k.bankmanad || k.datum.slice(0, 7);
    k.manad ||= k.datum.slice(0, 7);
    const lista = manader.some(([ym]) => ym === bank) ? manader : [[bank, ""], ...manader];
    return lista.map(([ym, n]) => `<option value="${ym}" ${ym === k.manad ? "selected" : ""}>${
      esc(n ? n.charAt(0).toUpperCase() + n.slice(1) : ym)}${ym === bank ? " (bankens datum)" : ""}</option>`).join("");
  }

  function kategoriChips(k) {
    const q = sok.trim().toLowerCase();
    let lista;
    if (q) {
      lista = kategorier.filter((c) => c.namn.toLowerCase().includes(q) || c.konto.toLowerCase().includes(q));
    } else if (visaAlla) {
      const grupper = {};
      kategorier.forEach((c) => (grupper[c.grupp] ||= []).push(c));
      return Object.entries(grupper).map(([g, cs]) =>
        `<div class="chip-grupp"><small>${esc(g)}</small>${cs.map((c) => chip(c, k)).join("")}</div>`).join("");
    } else {
      const vanliga = [...kategorier]
        .filter((c) => c.konto === k.konto || (c.anv > 0 && !c.konto.includes(":Fordringar:") && c.konto !== "Utgifter:Okategoriserat"))
        .sort((a, b) => (b.konto === k.konto) - (a.konto === k.konto) || b.anv - a.anv);
      // Pengar in: inkomstkategorierna först, så att lön, återbäring m.m. ligger nära till hands.
      const inkomster = k.belopp > 0 ? kategorier.filter((c) => c.konto.startsWith("Inkomster:")).sort((a, b) => b.anv - a.anv) : [];
      lista = [...new Set([...vanliga.filter((c) => c.konto === k.konto), ...inkomster.slice(0, 4), ...vanliga])].slice(0, 8);
      if (!lista.length) lista = kategorier.filter((c) => c.grupp === "Rörligt").slice(0, 8);
    }
    return lista.map((c) => chip(c, k)).join("") || `<span class="dampat">Ingen kategori matchar</span>`;
  }

  const chip = (c, k) => `<button class="chip ${c.konto.startsWith("Inkomster:") ? "inkomst" : ""} ${c.konto === k.konto ? "vald" : ""}" data-konto="${esc(c.konto)}">${esc(c.namn)}</button>`;

  function valjDelning(k, d) {
    k.delning = d;
    if (d !== "andra") k.personer = k.hushall = 1;
    k.rord = true;
    rita();
  }

  function koppla(k) {
    kortlek.querySelectorAll("[data-konto]").forEach((b) => b.onclick = () => { k.konto = b.dataset.konto; k.rord = true; sok = ""; rita(); });
    kortlek.querySelectorAll("[data-lage]").forEach((b) => b.onclick = () => bytLage(k, b.dataset.lage));
    kortlek.querySelectorAll("[data-egen]").forEach((b) => b.onclick = () => { k.egen = b.dataset.egen; k.rord = true; rita(); });
    el("fler").ontoggle = () => { flerOppen = el("fler").open; };
    kortlek.querySelectorAll("[data-delning]").forEach((b) => b.onclick = () => valjDelning(k, b.dataset.delning));
    kortlek.querySelectorAll("[data-folj]").forEach((b) => b.onclick = () => {
      k.folj = k.folj === b.dataset.folj ? "" : b.dataset.folj;
      k.rord = true;
      rita();
    });
    el("folj").oninput = (e) => { k.folj = e.target.value; k.rord = true; };
    el("manad-val").onchange = (e) => { k.manad = e.target.value; k.rord = true; };
    kortlek.querySelectorAll("[data-pers]").forEach((b) => b.onclick = () => {
      k.personer = Math.max(1, (k.personer || 1) + +b.dataset.pers);
      k.hushall = Math.min(k.hushall || 1, Math.max(1, k.personer - 1));
      k.rord = true; rita();
    });
    kortlek.querySelectorAll("[data-hus]").forEach((b) => b.onclick = () => {
      k.hushall = Math.max(1, Math.min((k.hushall || 1) + +b.dataset.hus, (k.personer || 1) - 1));
      k.rord = true; rita();
    });
    kopplaKvitta(k);
    el("mottagare").oninput = (e) => { k.mottagare = e.target.value; k.rord = true; };
    if (k.delar && lage(k) === "utgift") kopplaDelar(k);
    if (el("dela-upp")) el("dela-upp").onclick = () => delaUpp(k);
    if (el("kat-sok")) kopplaKategori(k);
    el("hoppa").onclick = hoppa;
    if (el("parkera")) el("parkera").onclick = parkera;
    el("godkann").onclick = godkann;
    swipe(el("kort"));
  }

  function kopplaKategori(k) {
    el("visa-alla").onclick = () => { visaAlla = !visaAlla; rita(); };
    const s = el("kat-sok");
    s.oninput = (e) => {
      sok = e.target.value;
      el("kat-chips").innerHTML = kategoriChips(k);
      kortlek.querySelectorAll("#kat-chips [data-konto]").forEach((b) => b.onclick = () => { k.konto = b.dataset.konto; k.rord = true; sok = ""; rita(); });
    };
    s.onkeydown = (e) => {
      if (e.key === "Enter") {
        const forsta = kortlek.querySelector("#kat-chips [data-konto]");
        if (forsta) { k.konto = forsta.dataset.konto; k.rord = true; sok = ""; rita(); }
        e.preventDefault();
      }
      if (e.key === "Escape") { sok = ""; rita(); }
    };
  }

  async function godkann() {
    const k = kort[0];
    if (!k) return;
    if (!kanGodkannas(k)) return api.status(saknas(k), true);
    const val = valda(k);
    await flyg("hoger");
    try {
      if (val.length) {
        const ut = k.belopp < 0;
        const j = ut ? await api.post("/api/godkann", { ...bokforing(k), kvitta: val.map((c) => c.nyckel.split("|")[0]) })
          : await api.post("/api/kvitta-mot", { id: k.id, mot: k.kvitta.filter((n) => val.some((c) => c.nyckel === n)), mottagare: k.mottagare, manad: bokforing(k).manad });
        angra.push({ id: k.id, tidigare: j.tidigare, kort: k, kvittad: true });
        kvittaSok = ""; kvittaAlla = false;
        klara++;
        if (window.ANDRA) { kort.shift(); rita(); }
        // Är en del av ett ogranskat köp kvar kommer det som nästa kort.
        else await uppdateraForslag(ut ? "" : val.find((c) => c.slag === "ogranskat")?.nyckel.split("|")[0]);
        api.status(`Kvittat: ${ut ? k.mottagare : val.map((c) => c.mottagare).join(", ")}. Ångra med Z.`);
        return;
      }
      const j = await api.post("/api/godkann", bokforing(k));
      angra.push({ id: k.id, tidigare: j.tidigare, kort: k });
      kort.shift();
      klara++;
      kvittaSok = ""; kvittaAlla = false;
      await uppdateraForslag();
    } catch (e) {
      api.status(e.message, true);
      rita();
    }
  }

  // Det du nyss godkände kan ändra förslagen för resten (samma butik).
  async function uppdateraForslag(nast = "") {
    const j = await api.get("/api/granska" + (window.MANAD ? "?manad=" + window.MANAD : ""));
    const nya = Object.fromEntries(j.kort.map((x) => [x.id, x]));
    if (nya[nast]) kort = [nya[nast], ...kort.filter((k) => k.id !== nast)];  // kan ha varit parkerat
    kategorier = j.kategorier;
    kort = kort.filter((k) => nya[k.id]).map((k) => {
      const ny = nya[k.id];
      // Beloppet ändras när en del av köpet kvittats, och kandidaterna när något annat kvittats.
      return k.rord && k.belopp === ny.belopp ? { ...k, kandidater: ny.kandidater } : { ...ny, folj: k.folj };
    });
    rita();
  }

  // Det som bokförs för kortet, enligt läget.
  function bokforing(k) {
    const l = lage(k), delas = l === "utlagg" && k.delning === "andra" && (k.personer || 1) > 1;
    const hela = UTLAGG(k.delning) && !delas;  // hela beloppet är en fordran, ingen kategori
    return { id: k.id, konto: hela ? "" : k.konto, delning: delas ? k.egen || "privat" : k.delning, folj: k.folj || "", mottagare: k.mottagare,
      manad: k.manad && k.manad !== k.datum.slice(0, 7) ? k.manad : "",
      personer: delas ? { antal: k.personer, hushall: Math.min(k.hushall || 1, k.personer - 1) } : null,
      delar: l === "utgift" && k.delar ? k.delar.map((d) => ({ konto: d.konto, delning: d.delning, belopp: tal(d.belopp) })) : null };
  }

  // Vad som fattas för att kunna godkänna, eller tomt.
  function saknas(k) {
    const l = lage(k), val = valda(k), kategori = "Välj en kategori först (tryck /).";
    const harKategori = k.konto || k.delning === "partner";
    if (l === "kvitta") {
      if (k.belopp < 0) return !val.length ? "Välj pengarna du fått." : rest(k) > 0 && !harKategori ? kategori : "";
      return val.length ? (kvittaOk(k) ? "" : "Välj köp som täcker hela beloppet.") : k.delning && UTLAGG(k.delning) ? "" : "Välj köpet som pengarna gäller.";
    }
    if (l === "utlagg") return !k.delning || !UTLAGG(k.delning) ? "Välj vem som ska betala tillbaka." : (k.personer || 1) > 1 && !k.konto ? kategori : "";
    if (k.delar) return k.delar.every((d) => (d.konto || !["privat", "delat"].includes(d.delning)) && tal(d.belopp) > 0) && rakna(k) > 0 ? "" : "Fyll i alla rader.";
    return harKategori ? "" : kategori;
  }
  const kanGodkannas = (k) => !saknas(k);

  async function parkera() {
    const k = kort[0];
    if (!k) return;
    await flyg("vanster");
    try {
      await api.post("/api/parkera", { id: k.id, anledning: k.folj || "" });
      angra.push({ id: k.id, parkerad: true, kort: k });
      kort.shift();
      totalt--;
      api.status(`${k.mottagare} parkerad. Den finns under Granska i månadsvyn.`);
      rita();
    } catch (e) {
      api.status(e.message, true);
      rita();
    }
  }

  async function hoppa() {
    if (window.ANDRA) { location.href = tillbaka(); return; }
    if (!kort.length) return;
    const k = kort[0];
    if (kort.length < 2) { api.status("Det är det enda kortet kvar. Det ligger kvar här till nästa gång."); return; }
    kvittaSok = ""; kvittaAlla = false;
    await flyg("vanster");
    kort.push(kort.shift());
    rita();
    if (forst) history.replaceState(null, "", location.pathname);  // annars kommer kortet först igen vid omladdning
    try {
      await api.post("/api/hoppa", { id: k.id });
    } catch (e) {
      api.status(e.message, true);
    }
  }

  async function angraSenaste() {
    const a = angra.pop();
    if (!a) return;
    try {
      if (a.parkerad) {
        await api.post("/api/parkera", { id: a.id, ta_upp: true });
        totalt++;
      } else {
        await api.post("/api/angra", { id: a.id, tidigare: a.tidigare });
        api.status(`Ångrat: ${a.kort.mottagare}.`);
        klara--;
        if (a.kvittad && !window.ANDRA) {  // kan ha öppnat flera kort igen: läs in på nytt
          const forstId = a.kort.id;
          await ladda();
          kort.sort((x, y) => (y.id === forstId) - (x.id === forstId));
          return rita();
        }
      }
      kort.unshift(a.kort);
      rita();
    } catch (e) {
      api.status(e.message, true);
    }
  }

  async function godkannSakra() {
    const s = sakra();
    if (!s.length || !confirm(`Godkänn ${s.length} transaktioner med säkra förslag?`)) return;
    try {
      const j = await api.post("/api/godkann-alla", { ids: s.map((k) => k.id) });
      j.klara.forEach((x) => angra.push({ ...x, kort: s.find((k) => k.id === x.id) }));
      klara += j.klara.length;
      await uppdateraForslag();
      api.status(`${j.klara.length} transaktioner godkända.`);
    } catch (e) {
      api.status(e.message, true);
    }
  }

  // ---------------------------------------------------------------- swipe
  function swipe(kortEl) {
    let x0 = null;
    let dx = 0;
    kortEl.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button, input, select, summary, label")) return;
      x0 = e.clientX;
      kortEl.setPointerCapture(e.pointerId);
      kortEl.style.transition = "none";
    });
    kortEl.addEventListener("pointermove", (e) => {
      if (x0 === null) return;
      dx = e.clientX - x0;
      kortEl.style.transform = `translateX(${dx}px) rotate(${dx / 25}deg)`;
      kortEl.dataset.riktning = dx > 60 ? "hoger" : dx < -60 ? "vanster" : "";
    });
    const slut = () => {
      if (x0 === null) return;
      x0 = null;
      kortEl.style.transition = "";
      if (dx > 120) godkann();
      else if (dx < -120) hoppa();
      else { kortEl.style.transform = ""; kortEl.dataset.riktning = ""; }
      dx = 0;
    };
    kortEl.addEventListener("pointerup", slut);
    kortEl.addEventListener("pointercancel", slut);
  }

  function flyg(riktning) {
    const k = el("kort");
    if (!k) return Promise.resolve();
    k.style.transition = "transform .22s ease-in, opacity .22s";
    k.style.transform = `translateX(${riktning === "hoger" ? 600 : -600}px) rotate(${riktning === "hoger" ? 18 : -18}deg)`;
    k.style.opacity = "0";
    return new Promise((r) => setTimeout(r, 200));
  }

  // ---------------------------------------------------------------- tangenter
  document.addEventListener("keydown", (e) => {
    const iFalt = e.target.matches("input, textarea, select");
    if (iFalt) {
      if (e.key === "Enter" && e.target.id !== "kat-sok") { e.preventDefault(); godkann(); }
      if (e.key === "Escape") e.target.blur();
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    // På en fokuserad knapp eller länk ska Enter/pilar göra det knappen gör, inte godkänna kortet.
    if (e.target.closest("button, a, summary") && ["Enter", " ", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const k = kort[0];
    if (e.key === "ArrowRight" || e.key === "Enter") { e.preventDefault(); godkann(); }
    else if (e.key === "ArrowLeft") hoppa();
    else if (k && !k.delar && !valda(k).length && /^[1-9]$/.test(e.key) && window.DELNINGAR[+e.key - 1]) {
      const d = window.DELNINGAR[+e.key - 1][0];
      if (k.belopp < 0 && UTLAGG(d) !== (lage(k) === "utlagg")) bytLage(k, UTLAGG(d) ? "utlagg" : "utgift");
      else if (k.belopp > 0 && UTLAGG(d) !== (lage(k) === "kvitta")) bytLage(k, UTLAGG(d) ? "kvitta" : "utgift");
      valjDelning(k, d);
    }
    else if (e.key === "/") { e.preventDefault(); el("kat-sok")?.focus(); }
    else if (e.key.toLowerCase() === "k") { e.preventDefault(); if (k && lage(k) !== "kvitta") bytLage(k, "kvitta"); el("kvitta-sok")?.focus(); }
    else if (e.key.toLowerCase() === "f") { e.preventDefault(); if (el("fler")) el("fler").open = true; el("folj")?.focus(); }
    else if (e.key.toLowerCase() === "z") angraSenaste();
    else if (e.key.toLowerCase() === "p") parkera();
  });

  el("angra").onclick = angraSenaste;
  el("alla-sakra").onclick = godkannSakra;

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v) => v.toLocaleString("sv-SE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const kortDatum = (d) => new Date(d).toLocaleDateString("sv-SE", { day: "numeric", month: "short" });
  const datum = (d) => new Date(d).toLocaleDateString("sv-SE", { weekday: "short", day: "numeric", month: "short" });

  ladda().catch((e) => api.status(e.message, true));
})();
