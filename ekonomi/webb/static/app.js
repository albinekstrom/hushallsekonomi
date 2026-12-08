// Gemensamt för alla sidor.
const api = {
  async get(url) {
    const r = await fetch(url);
    const j = await r.json();
    if (!j.ok) throw new Error(j.meddelande || "Fel");
    return j;
  },
  async post(url, data) {
    const opts = { method: "POST" };
    if (data instanceof FormData) opts.body = data;
    else {
      opts.headers = { "Content-Type": "application/json" };
      opts.body = JSON.stringify(data);
    }
    const r = await fetch(url, opts);
    const j = await r.json().catch(() => ({ ok: false, meddelande: `Serverfel (${r.status})` }));
    if (!j.ok) throw new Error(j.meddelande || "Fel");
    return j;
  },
  status(text, fel = false) {
    const el = document.getElementById("status");
    el.textContent = text;
    el.className = "status" + (fel ? " fel" : "");
    el.hidden = false;
    clearTimeout(api._t);
    if (!fel) api._t = setTimeout(() => (el.hidden = true), 5000);
  },
};

// ---------------------------------------------------------------- import
const slapp = document.getElementById("slapp");
if (slapp) {
  const importera = async (filer) => {
    if (!filer.length) return;
    const fd = new FormData();
    for (const f of filer) fd.append("filer", f);
    fd.append("konto", document.getElementById("konto-val").value);
    api.status("Importerar …");
    try {
      const j = await api.post("/api/importera", fd);
      const auto = j.resultat[0]?.auto;
      const rader = j.resultat.map((r) => r.fel ? `✗ ${r.fil}: ${r.fel}`
        : `✓ ${r.bank}: ${r.nya} nya, ${r.dubbletter} redan inlästa, ${r.fore_start} före startdatum`);
      const fel = j.resultat.some((r) => r.fel);
      if (auto) rader.push(`${auto} bokfördes automatiskt enligt fasta regler.`);
      api.status(rader.join("\n"), fel);
      if (!fel) setTimeout(() => location.reload(), 1800);
    } catch (e) {
      api.status(e.message, true);
    }
  };
  document.getElementById("filer").onchange = (e) => importera(e.target.files);
  slapp.ondragover = (e) => { e.preventDefault(); slapp.classList.add("over"); };
  slapp.ondragleave = () => slapp.classList.remove("over");
  slapp.ondrop = (e) => { e.preventDefault(); slapp.classList.remove("over"); importera(e.dataTransfer.files); };
}

// ---------------------------------------------------------------- git
document.querySelectorAll("[data-git]").forEach((b) => (b.onclick = async () => {
  b.disabled = true;
  api.status("Sparar …");
  try {
    await api.post("/api/git", { meddelande: b.dataset.meddelande, push: b.dataset.git === "1" });
    location.reload();
  } catch (e) {
    api.status(e.message, true);
    b.disabled = false;
  }
}));

// ---------------------------------------------------------------- uppföljning
const nyFolj = document.getElementById("ny-folj");
if (nyFolj) {
  nyFolj.onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api.post("/api/uppfoljning", { text: nyFolj.text.value });
      location.reload();
    } catch (err) {
      api.status(err.message, true);
    }
  };
}
document.querySelectorAll("[data-stang]").forEach((b) => (b.onclick = async () => {
  const rad = b.closest("li, tr");
  try {
    if (b.dataset.klar) {
      await api.post("/api/uppfoljning", { oppna: b.dataset.stang });
      delete b.dataset.klar;
      rad.classList.remove("klar");
      b.textContent = "Markera klar";
    } else {
      await api.post("/api/uppfoljning", { stang: b.dataset.stang });
      b.dataset.klar = "1";
      rad.classList.add("klar");
      b.textContent = "Ångra";
    }
  } catch (e) {
    api.status(e.message, true);
  }
}));

document.querySelectorAll("[data-vanta]").forEach((b) => (b.onclick = () => {
  // Fråga efter anledningen i raden i stället för en dialogruta.
  const td = b.closest("td");
  td.innerHTML = `<form class="rad vanta-form"><input name="a" placeholder="Väntar på …" aria-label="Vad väntar du på" autofocus>
    <button class="dampad">Spara</button></form>`;
  const f = td.querySelector("form");
  f.a.focus();
  f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api.post("/api/uppfoljning", { vanta: b.dataset.vanta, anledning: f.a.value });
      location.reload();
    } catch (err) {
      api.status(err.message, true);
    }
  };
}));
document.querySelectorAll("[data-sluta-vanta]").forEach((b) => (b.onclick = async () => {
  try {
    await api.post("/api/uppfoljning", { sluta_vanta: b.dataset.slutaVanta });
    location.reload();
  } catch (e) {
    api.status(e.message, true);
  }
}));

// ---------------------------------------------------------------- månad
document.querySelectorAll("[data-marke]").forEach((b) => (b.onclick = async (e) => {
  e.preventDefault();
  const ym = location.pathname.split("/").pop();
  try {
    await api.post("/api/manad", { ym, marke: b.dataset.marke, pa: b.dataset.pa === "1" });
    location.reload();
  } catch (err) {
    api.status(err.message, true);
  }
}));
document.querySelectorAll("[data-ta-upp]").forEach((b) => (b.onclick = async () => {
  try {
    await api.post("/api/parkera", { id: b.dataset.taUpp, ta_upp: true });
    location.href = "/granska?id=" + encodeURIComponent(b.dataset.taUpp);
  } catch (e) {
    api.status(e.message, true);
  }
}));
document.querySelectorAll(".manuell-form").forEach((f) => (f.onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api.post("/api/manuell", { konto: f.dataset.konto, datum: f.datum.value, mottagare: f.mottagare.value, belopp: f.belopp.value });
    location.reload();
  } catch (err) {
    api.status(err.message, true);
  }
}));
document.querySelectorAll("[data-ta-bort]").forEach((b) => (b.onclick = async () => {
  try {
    await api.post("/api/manuell", { ta_bort: b.dataset.taBort });
    location.reload();
  } catch (e) {
    api.status(e.message, true);
  }
}));
document.querySelectorAll(".kvitta-form").forEach((f) => (f.onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api.post("/api/kvitta", { fordran: f.dataset.fordran, datum: f.datum.value, beskrivning: f.beskrivning.value,
      belopp: f.belopp.value, konto: f.konto.value, delning: f.delning.value });
    location.reload();
  } catch (err) {
    api.status(err.message, true);
  }
}));
const stangKnapp = document.getElementById("stang-manad");
if (stangKnapp) stangKnapp.onclick = async () => {
  stangKnapp.disabled = true;
  api.status("Stänger månaden och sparar i git …");
  try {
    const j = await api.post("/api/manad", { ym: stangKnapp.dataset.ym, stang: true });
    api.status(j.meddelande.split("\n").slice(-1)[0] || "Stängd.");
    setTimeout(() => location.reload(), 1500);
  } catch (err) {
    api.status(err.message, true);
    stangKnapp.disabled = false;
  }
};

// ---------------------------------------------------------------- sparande
const sparForm = document.getElementById("spar-form");
if (sparForm) {
  sparForm.onsubmit = async (e) => {
    e.preventDefault();
    const varden = {};
    sparForm.querySelectorAll("[data-post]").forEach((i) => (varden[i.dataset.post] = i.value));
    try {
      await api.post("/api/sparande", { datum: sparForm.datum.value, varden, notering: sparForm.notering.value });
      location.reload();
    } catch (err) {
      api.status(err.message, true);
    }
  };
}

const graf = document.getElementById("graf");
if (graf && window.SPARGRAF) {
  const d = window.SPARGRAF;
  const B = 800, H = 220, M = 44;
  const t0 = Date.parse(d[0].datum), t1 = Date.parse(d[d.length - 1].datum);
  const vals = d.flatMap((p) => [p.netto, p.tillg]);
  const lo = Math.min(0, ...vals), hi = Math.max(...vals);
  const x = (p) => M + ((Date.parse(p.datum) - t0) / Math.max(t1 - t0, 1)) * (B - 2 * M);
  const y = (v) => H - M - ((v - lo) / Math.max(hi - lo, 1)) * (H - 2 * M);
  const linje = (k) => d.map((p) => `${x(p).toFixed(1)},${y(p[k]).toFixed(1)}`).join(" ");
  const kr = (v) => Math.round(v).toLocaleString("sv-SE") + " kr";
  graf.innerHTML = `
    <polyline points="${linje("tillg")}" fill="none" stroke="#999" stroke-width="2" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>
    <polyline points="${linje("netto")}" fill="none" stroke="#0065a3" stroke-width="2.5" vector-effect="non-scaling-stroke"/>
    ${d.map((p) => `<circle cx="${x(p)}" cy="${y(p.netto)}" r="4" fill="#0065a3"><title>${p.datum}: ${kr(p.netto)}</title></circle>`).join("")}
    <text x="${M - 6}" y="${y(hi) + 4}" text-anchor="end" class="axel">${Math.round(hi / 1000)}k</text>
    <text x="${M - 6}" y="${y(lo) + 4}" text-anchor="end" class="axel">${Math.round(lo / 1000)}k</text>
    <text x="${M}" y="${H - 6}" class="axel">${d[0].datum.slice(0, 7)}</text>
    <text x="${B - M}" y="${H - 6}" text-anchor="end" class="axel">${d[d.length - 1].datum.slice(0, 7)}</text>`;
  document.getElementById("graf-netto").textContent = kr(d[d.length - 1].netto);
}

// ---------------------------------------------------------------- inställningar
const instForm = document.getElementById("installningar-form");
if (instForm) {
  const falt = document.getElementById("partner-falt");
  const visa = () => (falt.hidden = !instForm.har_partner.checked);
  instForm.har_partner.onchange = visa;
  visa();
  instForm.konto.oninput = () => {
    const u = instForm.konto.dataset.ursprung;
    document.getElementById("konto-varning").hidden = !u || instForm.konto.value.trim() === u;
  };
  instForm.onsubmit = async (e) => {
    e.preventDefault();
    const har = instForm.har_partner.checked;
    if (har && !instForm.namn.value.trim()) return api.status("Skriv namnet på den du delar med", true);
    try {
      await api.post("/api/installningar", {
        har_partner: har, namn: instForm.namn.value, andel: instForm.andel.value, konto: instForm.konto.value,
      });
      location.href = "/";
    } catch (err) {
      api.status(err.message, true);
    }
  };
}
