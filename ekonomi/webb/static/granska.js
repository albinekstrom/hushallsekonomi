// Granska transaktioner ett kort i taget (Tinder-stil).
(() => {
  const FOLJ = ["Undersök", "Återbetalning"];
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
    const pers = k.personer || 1, hus = Math.min(k.hushall || 1, pers - 1 || 1);
    const minDel = pers > 1 ? avrunda(Math.abs(k.belopp) * hus / pers) : Math.abs(k.belopp);
    const P = window.PARTNER;
    const partnerDel = !P ? 0 : k.delning === "delat" ? minDel * P.andel / 100
      : k.delning === "partner" ? minDel : 0;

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
        ${kvittaFalt(k)}
        ${valda(k).length ? "" : `
        ${k.delar ? uppdelning(k) : `
        <div class="falt">
          <label>Kategori${k.konto || !["privat", "delat"].includes(k.delning) ? "" : ' <span class="krav">välj en</span>'}</label>
          <button class="lank dela-upp" id="dela-upp">Dela upp på flera kategorier</button>
          <div class="chips" id="kat-chips">${kategoriChips(k)}</div>
          <div class="rad">
            <input type="search" id="kat-sok" placeholder="Sök (/)" value="${esc(sok)}">
            <button class="lank" id="visa-alla">${visaAlla ? "Färre" : "Alla kategorier"}</button>
          </div>
        </div>

        <div class="falt">
          <label>Delning</label>
          <div class="segment" id="delning" style="grid-template-columns: repeat(${window.DELNINGAR.length}, 1fr)">
            ${window.DELNINGAR.map(([v, t], i) => `<button data-delning="${v}" class="${v === k.delning ? "vald" : ""}"><kbd>${i + 1}</kbd>${t}</button>`).join("")}
          </div>
          ${UTLAGG(k.delning) && ut ? `<div class="dampat liten">${k.delning === "andra"
            ? "Räknas inte som din utgift. Kvitta när vännen eller butiken betalat tillbaka."
            : `Utlägg: räknas inte som din utgift. Kvitta när ${esc(delningsnamn(k.delning))} betalat.`}</div>` : ""}
          ${partnerDel ? `<div class="dampat liten">${esc(P.namn)}: ${fmt(partnerDel)} kr</div>` : ""}
          <div class="personer">
            <span>Delas av</span>
            <button class="steg-knapp" data-pers="-1" aria-label="Färre personer" ${pers < 2 ? "disabled" : ""}>−</button>
            <b>${pers}</b>
            <button class="steg-knapp" data-pers="1" aria-label="Fler personer">+</button>
            <span>${pers === 1 ? "person" : "personer"}</span>
            ${pers > 1 ? `<span class="dampat">varav</span>
              <button class="steg-knapp" data-hus="-1" aria-label="Färre i hushållet" ${hus < 2 ? "disabled" : ""}>−</button>
              <b>${hus}</b>
              <button class="steg-knapp" data-hus="1" aria-label="Fler i hushållet" ${hus >= pers - 1 ? "disabled" : ""}>+</button>
              <span class="dampat">i hushållet</span>` : ""}
          </div>
          ${pers > 1 ? `<div class="liten">Din del <b>${fmt(minDel)} kr</b> · Andra är skyldiga <b>${fmt(Math.abs(k.belopp) - minDel)} kr</b>
            (${fmt(avrunda(Math.abs(k.belopp) / pers))} kr/person)</div>` : ""}
        </div>

`}
`}
        <div class="falt" ${!ut || !valda(k).length ? "" : "hidden"}>
          <label for="manad-val">Bokförs i</label>
          <select id="manad-val">${manadsval(k)}</select>
        </div>

        <div class="falt" ${valda(k).length ? "hidden" : ""}>
          <label>Följ upp</label>
          <div class="chips">${FOLJ.map((f) => `<button class="chip ${k.folj === f ? "vald" : ""}" data-folj="${f}">${f}</button>`).join("")}</div>
          <input type="text" id="folj" placeholder="Anteckning" value="${esc(k.folj || "")}">
        </div>

        <div class="knappar">
          <button class="hoppa" id="hoppa"><kbd>←</kbd> ${k.andras ? "Avbryt" : "Hoppa över"}</button>
          <button class="hoppa" id="parkera" title="Lägg åt sidan och bestäm senare. Anteckningen sparas som anledning.">Parkera <kbd>P</kbd></button>
          <button class="primar godkann" id="godkann" ${klar ? "" : "disabled"}>${valda(k).length ? "Kvitta" : k.andras ? "Spara" : "Godkänn"} <kbd>→</kbd></button>
        </div>
      </article>`;
    koppla(k);
  }

  // ---------------------------------------------------------------- kvittning
  const UTLAGG = (d) => !["privat", "delat", "partner"].includes(d);
  const delningsnamn = (d) => window.DELNINGAR.find(([v]) => v === d)?.[1] || d;
  const valda = (k) => (k.kandidater || []).filter((c) => (k.kvitta || []).includes(c.nyckel));
  const summa = (lista) => avrunda(lista.reduce((s, c) => s + c.oppet, 0));
  let kvittaSok = "", kvittaAlla = false;

  function kvittaRader(k) {
    const q = kvittaSok.trim().toLowerCase();
    const val = valda(k);
    const ovriga = k.kandidater.filter((c) => !val.includes(c));
    const traff = (c) => `${c.mottagare} ${c.etikett} ${c.datum} ${fmt(c.oppet)} ${c.oppet}`.toLowerCase().includes(q);
    // Bara det troliga visas från början. Resten finns under "Visa alla" och sökningen.
    const visas = q ? ovriga.filter(traff).slice(0, 12)
      : kvittaAlla ? ovriga.slice(0, 40) : ovriga.filter((c) => c.poang > 0).slice(0, Math.max(0, 4 - val.length));
    return [...val, ...visas].map((c) => `<button class="kvitta-rad ${val.includes(c) ? "vald" : ""}" data-kvitta="${esc(c.nyckel)}" aria-pressed="${val.includes(c)}">
        <span class="kvitta-vad"><b>${esc(c.mottagare)}</b><small>${datum(c.datum)} · ${esc(c.etikett)}${c.skal && c.skal !== c.etikett ? ` · <em>${esc(c.skal)}</em>` : ""}</small></span>
        <span class="kvitta-kr">${fmt(c.oppet)} kr</span></button>`).join("") || `<span class="dampat liten">${q ? "Inget matchar" : "Hittar inget självklart. Sök, eller välj en kategori nedan."}</span>`;
  }

  function kvittaLage(k) {
    const val = valda(k);
    if (!val.length) return "";
    const belopp = Math.abs(k.belopp), s = summa(val);
    if (k.belopp < 0) return s < belopp ? `${fmt(belopp - s)} kr av köpet är kvar att bokföra efteråt.` : "Hela köpet är tillbaka och syns inte som utgift.";
    if (s === belopp) return "Går jämnt upp.";
    if (s > belopp) return `${fmt(s - belopp)} kr är kvar av ${val.length > 1 ? "köpen" : "köpet"} efteråt.`;
    return forskott(val) ? `${fmt(belopp - s)} kr mer än utläggen. Det räknas av mot nästa utlägg.`
      : `<span class="neg">${fmt(belopp - s)} kr blir över. Välj ett köp till.</span>`;
  }

  // Alla valda är utlägg för samma part: då får pengarna vara fler än utläggen.
  const forskott = (val) => val.length && val.every((c) => c.slag === val[0].slag) && !["kategori", "ogranskat", "in"].includes(val[0].slag);
  const kvittaOk = (k) => k.belopp < 0 || summa(valda(k)) >= Math.abs(k.belopp) || forskott(valda(k));

  function kvittaFalt(k) {
    if (!k.kandidater?.length) return "";
    const val = valda(k), ut = k.belopp < 0;
    const troliga = k.kandidater.some((c) => c.poang > 0);
    if (ut && !troliga && !kvittaAlla && !val.length) {
      return `<div class="falt"><button class="lank dela-upp" id="kvitta-alla">Har pengarna redan kommit tillbaka?</button></div>`;
    }
    return `<div class="falt">
          <label>${ut ? "Har pengarna kommit tillbaka?" : "Vad gäller pengarna?"}</label>
          <div class="kvitta-lista" id="kvitta-lista">${kvittaRader(k)}</div>
          ${val.length ? `<div class="liten" id="kvitta-lage">${kvittaLage(k)}</div>` : ""}
          ${!ut && !val.length && inlast.length ? `<div class="dampat liten">Saknas köpet? Det kanske inte är inläst än. Senast inläst: ${
            inlast.map((i) => `${esc(i.namn)} ${kortDatum(i.datum)}`).join(", ")} Hoppa över så länge.</div>` : ""}
          <div class="rad">
            <input type="search" id="kvitta-sok" placeholder="${ut ? "Sök inbetalning" : "Sök köp eller utlägg"} (K)" value="${esc(kvittaSok)}" aria-label="Sök att kvitta mot">
            <button class="lank" id="kvitta-alla">${kvittaAlla ? "Färre" : "Visa alla"}</button>
            ${val.length ? `<button class="lank" id="kvitta-inget">Inget av dem, välj kategori</button>` : ""}
          </div>
        </div>`;
  }

  function valjKvitta(k, nyckel) {
    const val = valda(k);
    if (val.some((c) => c.nyckel === nyckel)) k.kvitta = k.kvitta.filter((n) => n !== nyckel);
    // Täcker valet redan beloppet byter klicket köp. Annars läggs det till.
    else if (k.belopp < 0 || summa(val) >= Math.abs(k.belopp)) k.kvitta = [nyckel];
    else k.kvitta = [...val.map((c) => c.nyckel), nyckel];
    k.rord = true;
    kvittaSok = "";
    rita();
  }

  function kopplaKvitta(k) {
    const rader = () => kortlek.querySelectorAll("[data-kvitta]").forEach((b) => b.onclick = () => valjKvitta(k, b.dataset.kvitta));
    rader();
    if (el("kvitta-alla")) el("kvitta-alla").onclick = () => { kvittaAlla = !kvittaAlla; rita(); };
    if (el("kvitta-inget")) el("kvitta-inget").onclick = () => { k.kvitta = []; k.rord = true; rita(); };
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

  function koppla(k) {
    kortlek.querySelectorAll("[data-konto]").forEach((b) => b.onclick = () => { k.konto = b.dataset.konto; k.rord = true; sok = ""; rita(); });
    kortlek.querySelectorAll("[data-delning]").forEach((b) => b.onclick = () => { k.delning = b.dataset.delning; k.rord = true; rita(); });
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
    if (valda(k).length) { /* kategorifälten visas inte */ }
    else if (k.delar) kopplaDelar(k);
    else kopplaKategori(k);
    el("hoppa").onclick = hoppa;
    el("parkera").onclick = parkera;
    el("godkann").onclick = godkann;
    swipe(el("kort"));
  }

  function kopplaKategori(k) {
    el("dela-upp").onclick = () => delaUpp(k);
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
    if (!kanGodkannas(k)) return api.status(valda(k).length ? "Välj köp som täcker hela beloppet." : "Välj en kategori först (tryck /).", true);
    const val = valda(k);
    await flyg("hoger");
    try {
      if (val.length) {
        const ut = k.belopp < 0;  // från köpet: inbetalningen kvittas mot det
        const inId = ut ? val[0].nyckel.split("|")[0] : k.id;
        const j = await api.post("/api/kvitta-mot", { id: inId, mot: ut ? [k.id + "|ogranskat"] : k.kvitta.filter((n) => val.some((c) => c.nyckel === n)),
          mottagare: ut ? "" : k.mottagare, manad: !ut && k.manad && k.manad !== k.datum.slice(0, 7) ? k.manad : "" });
        angra.push({ id: inId, tidigare: j.tidigare, kort: k, kvittad: true });
        kvittaSok = ""; kvittaAlla = false;
        klara++;
        if (window.ANDRA) kort.shift();
        else await uppdateraForslag();
        api.status(`Kvittat: ${ut ? k.mottagare : val.map((c) => c.mottagare).join(", ")}. Ångra med Z.`);
        return;
      }
      const j = await api.post("/api/godkann", { id: k.id, konto: k.konto, delning: k.delning, folj: k.folj || "", mottagare: k.mottagare,
        manad: k.manad && k.manad !== k.datum.slice(0, 7) ? k.manad : "",
        personer: (k.personer || 1) > 1 ? { antal: k.personer, hushall: k.hushall || 1 } : null,
        delar: k.delar ? k.delar.map((d) => ({ konto: d.konto, delning: d.delning, belopp: tal(d.belopp) })) : null });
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
  async function uppdateraForslag() {
    const j = await api.get("/api/granska" + (window.MANAD ? "?manad=" + window.MANAD : ""));
    const nya = Object.fromEntries(j.kort.map((x) => [x.id, x]));
    kategorier = j.kategorier;
    kort = kort.filter((k) => nya[k.id]).map((k) => {
      const ny = nya[k.id];
      // Beloppet ändras när en del av köpet kvittats, och kandidaterna när något annat kvittats.
      return k.rord && k.belopp === ny.belopp ? { ...k, kandidater: ny.kandidater } : { ...ny, folj: k.folj };
    });
    rita();
  }

  function kanGodkannas(k) {
    if (valda(k).length) return kvittaOk(k);
    const ok = (d) => Boolean(d.konto) || !["privat", "delat"].includes(d.delning);
    if (k.delar) return k.delar.every((d) => ok(d) && tal(d.belopp) > 0) && rakna(k) > 0;
    // Delat med fler personer: hushållets del måste ha en kategori.
    if ((k.personer || 1) > 1) return Boolean(k.konto) && k.delning !== "andra";
    return ok(k);
  }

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
      if (e.target.closest("button, input, select")) return;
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
    if (e.target.closest("button, a") && ["Enter", " ", "ArrowLeft", "ArrowRight"].includes(e.key)) return;
    const k = kort[0];
    if (e.key === "ArrowRight" || e.key === "Enter") { e.preventDefault(); godkann(); }
    else if (e.key === "ArrowLeft") hoppa();
    else if (k && !k.delar && !valda(k).length && /^[1-9]$/.test(e.key) && window.DELNINGAR[+e.key - 1]) { k.delning = window.DELNINGAR[+e.key - 1][0]; k.rord = true; rita(); }
    else if (e.key === "/") { e.preventDefault(); el("kat-sok")?.focus(); }
    else if (e.key.toLowerCase() === "k") { e.preventDefault(); if (!el("kvitta-sok")) el("kvitta-alla")?.click(); el("kvitta-sok")?.focus(); }
    else if (e.key.toLowerCase() === "f") { e.preventDefault(); el("folj")?.focus(); }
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
