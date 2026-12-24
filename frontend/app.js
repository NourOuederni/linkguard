const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const f2 = n => Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 });
const pct = x => (x * 100).toFixed(1) + "%";
async function api(path, opts) {
  const r = await fetch("/api" + path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : j.detail ? j.detail.map(d => (d.loc || []).slice(-1) + ": " + d.msg).join("; ") : r.statusText);
  return j;
}
let toastT; function toast(m) { const t = $("#toast"); t.textContent = m; t.classList.add("show"); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove("show"), 2600); }
const ago = ts => { const s = Date.now() / 1000 - ts; return s < 60 ? "just now" : s < 3600 ? Math.floor(s / 60) + " min ago" : s < 86400 ? Math.floor(s / 3600) + " h ago" : new Date(ts * 1000).toLocaleDateString(); };
const tagFor = l => `<span class="tag ${l === "LOS" ? "los" : "nlos"}">${l === "LOS" ? "clear" : "blocked"}</span>`;

/* ---------- starry background ---------- */
(function stars() {
  const c = $("#stars"), x = c.getContext("2d"); let S = [];
  const size = () => { c.width = innerWidth; c.height = innerHeight; S = Array.from({ length: Math.floor(innerWidth * innerHeight / 5500) }, () => ({ x: Math.random() * c.width, y: Math.random() * c.height * .85, r: Math.random() * 1.1 + .2, a: Math.random() * .7 + .2 })); draw(); };
  const draw = () => { x.clearRect(0, 0, c.width, c.height); S.forEach(s => { x.globalAlpha = s.a; x.fillStyle = "#dfe8ff"; x.beginPath(); x.arc(s.x, s.y, s.r, 0, 7); x.fill(); }); };
  addEventListener("resize", size); size();
})();

/* ---------- navigation ---------- */
function show(v) {
  $$(".view").forEach(e => e.classList.toggle("on", e.id === "v-" + v));
  $$(".nav[data-view]").forEach(e => e.classList.toggle("on", e.dataset.view === v));
  if (v === "history") loadHistory(); if (v === "model") loadModel(); $(".main").scrollTo(0, 0);
}
$$(".nav[data-view]").forEach(b => b.onclick = () => { location.hash = b.dataset.view; });
addEventListener("hashchange", () => show(location.hash.slice(1) || "check"));

/* ---------- form ---------- */
const GROUPS = [
  ["Distance and timing", [["RANGE", "Range (m)", 3.2, "any"], ["FP_IDX", "First-path index", 746, 1]]],
  ["Signal strength", [["FP_AMP1", "First-path amp 1", 5000, 1], ["FP_AMP2", "First-path amp 2", 9000, 1], ["FP_AMP3", "First-path amp 3", 8000, 1], ["CIR_PWR", "CIR power", 9000, 1]]],
  ["Noise and radio setup", [["STDEV_NOISE", "Noise std-dev", 70, 1], ["MAX_NOISE", "Max noise", 1100, 1], ["RXPACC", "Preamble accumulation", 400, 1], ["FRAME_LEN", "Frame length", 39, 1], ["PREAM_LEN", "Preamble length", 1024, 1]]]];
const FIELDS = GROUPS.flatMap(g => g[1]);
let state = { cir: null, truth: null, ex: [] };
$("#fgroups").innerHTML = GROUPS.map(([t, fs]) => `<div class="fgroup"><span class="sub">${t}</span><div class="fields">${fs.map(([k, l, d, st]) =>
  `<div class="fld"><label for="f-${k}">${l}</label><input id="f-${k}" name="${k}" type="number" step="${st === "any" ? "any" : st}" value="${d}" required inputmode="decimal"></div>`).join("")}</div></div>`).join("");

function setCir(arr) {
  state.cir = arr; $("#cirstate").textContent = arr ? `Pulse attached (${arr.length} samples)` : "No pulse attached";
  $("#circlear").hidden = !arr; $("#cirpaste").hidden = !!arr;
}
function fill(e) {
  FIELDS.forEach(([k]) => $("#f-" + k).value = e[k]); setCir(e.cir || null); state.truth = e.truth || null;
}
$("#reset").onclick = () => { GROUPS.forEach(g => g[1].forEach(([k, , d]) => $("#f-" + k).value = d)); setCir(null); state.truth = null; $$("#examples .pill").forEach(p => p.classList.remove("on")); };
$("#circlear").onclick = () => setCir(null);
$("#cirpaste").onclick = () => {
  if ($("#cirta")) return;
  const w = document.createElement("div"); w.id = "cirta"; w.style.marginTop = "10px";
  w.innerHTML = `<textarea rows="4" style="width:100%;border-radius:12px;padding:10px;background:rgba(6,10,28,.6);border:1px solid var(--line)" placeholder="1016 numbers separated by commas, spaces or new lines"></textarea><div class="row" style="margin-top:8px"><button type="button" class="pill on" id="cirok">Use these values</button><button type="button" class="pill" id="circancel">Cancel</button></div>`;
  $(".cirbox").after(w);
  $("#circancel").onclick = () => w.remove();
  $("#cirok").onclick = () => {
    const a = $("textarea", w).value.split(/[\s,;]+/).filter(Boolean).map(Number);
    if (a.length !== 1016 || a.some(isNaN)) return toast(`Need exactly 1016 numbers (got ${a.length})`);
    setCir(a); w.remove();
  };
};

async function loadExamples() {
  try {
    state.ex = await api("/examples?n=8");
    const box = $("#examples");
    state.ex.forEach((e, i) => { const b = document.createElement("button"); b.type = "button"; b.className = "pill"; b.textContent = "Reading " + (i + 1); b.onclick = () => { $$("#examples .pill").forEach(p => p.classList.remove("on")); b.classList.add("on"); fill(e); }; box.append(b); });
  } catch (e) { }
}

$("#form").onsubmit = async ev => {
  ev.preventDefault(); $("#ferr").textContent = "";
  const body = {}; let bad = false;
  FIELDS.forEach(([k]) => { const i = $("#f-" + k), v = parseFloat(i.value); i.classList.toggle("bad", isNaN(v)); if (isNaN(v)) bad = true; body[k] = v; });
  if (bad) return $("#ferr").textContent = "Please fill every field with a number.";
  if (state.cir) body.cir = state.cir;
  const btn = $("#go"); btn.disabled = true; btn.textContent = "Checking…";
  try { renderResult(await api("/predict", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })); refreshSide(); }
  catch (e) { $("#ferr").textContent = e.message; }
  btn.disabled = false; btn.textContent = "Check this link";
};

function ring(p, label) {
  const R = 60, C = 2 * Math.PI * R, col = label === "LOS" ? "var(--los)" : "var(--nlos)";
  return `<svg class="ring" viewBox="0 0 150 150" role="img" aria-label="${pct(p)} probability of a blocked path"><circle cx="75" cy="75" r="${R}" fill="none" stroke="rgba(255,255,255,.1)" stroke-width="12"/>
  <circle cx="75" cy="75" r="${R}" fill="none" stroke="${col}" stroke-width="12" stroke-linecap="round" stroke-dasharray="${C * p} ${C}" transform="rotate(-90 75 75)"/>
  <text class="t" x="75" y="77" text-anchor="middle">${Math.round(p * 100)}%</text><text class="s" x="75" y="96" text-anchor="middle">chance blocked</text></svg>`;
}
function pulseSvg(w) {
  const mx = Math.max(...w) || 1, W = 400, H = 150, px = i => i / (w.length - 1) * W, py = v => H - 14 - v / mx * (H - 34);
  const pts = w.map((v, i) => `${px(i).toFixed(1)},${py(v).toFixed(1)}`).join(" "), fx = px(10);
  return `<svg class="pulse" viewBox="0 0 ${W} ${H}" role="img" aria-label="Received pulse aligned on the first path">
  <defs><linearGradient id="pg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#7fa0ff" stop-opacity=".5"/><stop offset="1" stop-color="#7fa0ff" stop-opacity="0"/></linearGradient></defs>
  <polygon points="0,${H - 14} ${pts} ${W},${H - 14}" fill="url(#pg)"/><polyline points="${pts}" fill="none" stroke="#b9caff" stroke-width="2" vector-effect="non-scaling-stroke"/>
  <line x1="${fx}" x2="${fx}" y1="6" y2="${H - 14}" stroke="#ffc65c" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/>
  <text x="${fx + 6}" y="16" fill="#ffc65c" font-size="11" font-family="Manrope">first path</text><text x="2" y="${H - 1}" fill="#8e9bc4" font-size="10" font-family="Manrope">-10 ns</text><text x="${W - 2}" y="${H - 1}" text-anchor="end" fill="#8e9bc4" font-size="10" font-family="Manrope">+90 ns</text></svg>`;
}
function renderResult(r) {
  const los = r.label === "LOS", truth = state.truth && state.truth !== "" ? `<span class="tag neutral" title="Recorded label for this example reading">recorded: ${state.truth === "LOS" ? "clear" : "blocked"} ${state.truth === r.label ? "✓" : "✗"}</span>` : "";
  $("#result").innerHTML = `<div class="card-h"><h2>Verdict</h2><div class="row"><span class="tag neutral">${r.model === "full" ? "pulse model" : "quick model"}</span>${truth}</div></div>
  <div class="verdict">${ring(r.p_nlos, r.label)}<div><div class="vword ${los ? "los" : "nlos"}">${los ? "Clear path" : "Blocked path"}.<br><b>${r.certainty} certainty</b></div>
  <p style="margin-top:10px;color:#cdd6f6;max-width:460px">${r.advice}</p></div></div>
  <div style="margin-top:22px"><span class="sub">What tipped the decision</span><div class="sigs">${r.signals.map(s => `<div class="sig"><div>${s.name}<div class="sub">${f2(s.value)} (typical clear ${f2(s.typical_los)}, blocked ${f2(s.typical_nlos)})</div></div>
  <div class="bar"><i class="${s.leans.toLowerCase()}" style="width:${Math.max(8, s.strength * 100)}%"></i></div><div class="tt">${tagFor(s.leans)}</div></div>`).join("")}</div></div>
  ${r.pulse ? `<div style="margin-top:22px"><span class="sub">Received pulse, aligned on the first path</span>${pulseSvg(r.pulse)}</div>` : ""}`;
  $("#result").scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion:reduce)").matches ? "auto" : "smooth", block: "start" });
}

/* ---------- side widgets ---------- */
async function refreshSide() {
  try {
    const h = await api("/history?limit=6"), t = h.total || 1;
    $("#a-l").textContent = h.los; $("#a-n").textContent = h.nlos; $("#a-total").textContent = h.total + " checks";
    $("#a-los").style.width = h.los / t * 100 + "%"; $("#a-nlos").style.width = h.nlos / t * 100 + "%";
    $("#recent").innerHTML = h.recent.length ? h.recent.map(r => `<div class="li"><span>${tagFor(r.label)} <b>${r.range.toFixed(2)} m</b></span><span class="sub">${ago(r.ts)}</span><span class="sub">${esc(r.tag || r.source)}</span><span class="sub">${pct(Math.max(r.p_nlos, 1 - r.p_nlos))}</span></div>`).join("") : `<span class="sub">Nothing yet. Run your first check.</span>`;
  } catch (e) { }
}
async function boot() {
  try {
    const [h, m] = await Promise.all([api("/health"), api("/model")]);
    $("#apidot").classList.add("ok"); $("#apitxt").textContent = "API online";
    $("#modelchip").textContent = "trained " + m.trained_at; $("#m-algo").textContent = m.algorithm.replace(" (300 trees)", "");
    $("#k-acc").textContent = pct(m.metrics.full.accuracy); $("#k-auc").textContent = m.metrics.full.roc_auc.toFixed(3);
    $("#k-acc2").textContent = pct(m.metrics.scalar.accuracy); $("#k-rows").textContent = m.rows.toLocaleString();
  } catch (e) { $("#apitxt").textContent = "API offline"; }
  loadExamples(); refreshSide(); show(location.hash.slice(1) || "check");
}

/* ---------- batch ---------- */
const drop = $("#drop"), fileIn = $("#file");
["dragover", "dragenter"].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", ev => { if (ev.dataTransfer.files[0]) upload(ev.dataTransfer.files[0]); });
drop.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileIn.click(); } });
fileIn.onchange = () => fileIn.files[0] && upload(fileIn.files[0]);
async function upload(f) {
  $("#berr").textContent = ""; $("#bres").innerHTML = `<div class="card placeholder">Scoring ${esc(f.name)}…</div>`;
  const fd = new FormData(); fd.append("file", f);
  try { renderBatch(await api("/predict/batch", { method: "POST", body: fd }), f.name); refreshSide(); }
  catch (e) { $("#bres").innerHTML = ""; $("#berr").textContent = e.message; }
}
function renderBatch(r, name) {
  const tot = r.n || 1;
  $("#bres").innerHTML = `<div class="grid" style="grid-template-columns:minmax(0,1fr) 320px"><div class="card"><div class="card-h"><h2>${esc(name)}</h2><button class="btn ghost" id="dl">Download results (CSV)</button></div>
  <div class="scroll"><table class="tbl"><thead><tr><th>Row</th><th>Range (m)</th><th>Verdict</th><th>P(blocked)</th></tr></thead><tbody>${r.results.slice(0, 300).map(x => `<tr><td>${x.row}</td><td>${x.range.toFixed(2)}</td><td>${tagFor(x.label)}</td><td>${pct(x.p_nlos)}</td></tr>`).join("")}</tbody></table></div>
  ${r.n > 300 ? `<p class="sub" style="margin-top:8px">Showing the first 300 of ${r.n}. The download has every row.</p>` : ""}</div>
  <div class="card feature"><h2>Summary</h2><div class="kpis" style="margin-top:12px"><div class="kpi"><b>${r.n.toLocaleString()}</b><span>readings</span></div><div class="kpi"><b>${r.mean_range} m</b><span>mean range</span></div>
  <div class="kpi"><b style="color:var(--los)">${r.n_los}</b><span>clear</span></div><div class="kpi"><b style="color:var(--nlos)">${r.n_nlos}</b><span>blocked</span></div></div>
  <div class="split"><i class="a" style="width:${r.n_los / tot * 100}%"></i><i class="b" style="width:${r.n_nlos / tot * 100}%"></i></div>
  <p class="sub">${r.n_nlos / tot > .3 ? "A large share of this log looks blocked. Positions computed from it will be unreliable." : "Most readings look clear."}</p>
  <p class="sub" style="margin-top:8px">Model used: ${r.model === "full" ? "pulse model" : "quick model (no pulse columns found)"}</p>
  ${r.accuracy_vs_file_labels != null ? `<p class="sub" style="margin-top:8px">Agreement with the file's NLOS column: <b>${pct(r.accuracy_vs_file_labels)}</b><br>(inflated if these rows were used in training)</p>` : ""}</div></div>`;
  $("#dl").onclick = () => {
    const csv = "row,range_m,verdict,p_blocked,confidence\n" + r.results.map(x => [x.row, x.range, x.label, x.p_nlos, x.confidence].join(",")).join("\n");
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = "linkguard_results.csv"; a.click();
  };
}

/* ---------- history ---------- */
async function loadHistory() {
  try {
    const h = await api("/history?limit=200");
    $("#htable").innerHTML = h.recent.length ? h.recent.map(r => `<tr><td>${ago(r.ts)}</td><td>${r.source}</td><td>${r.range.toFixed(2)} m</td><td>${tagFor(r.label)}</td><td>${pct(r.p_nlos)}</td><td>${r.model}</td><td>${esc(r.tag || "")}</td></tr>`).join("") : `<tr><td colspan="7" class="sub" style="padding:24px">No checks yet.</td></tr>`;
  } catch (e) { }
}
$("#clearhist").onclick = async () => { await api("/history", { method: "DELETE" }); loadHistory(); refreshSide(); toast("History cleared"); };

/* ---------- model page ---------- */
let modelDone = false;
async function loadModel() {
  if (modelDone) return; const m = await api("/model"), f = m.metrics.full; modelDone = true;
  $("#mdesc").textContent = `${m.algorithm} trained on ${m.rows.toLocaleString()} labelled readings (${m.dataset}). Shown: the pulse model; the quick model (no pulse) reaches ${pct(m.metrics.scalar.accuracy)}.`;
  $("#mkpis").innerHTML = [["accuracy", pct(f.accuracy)], ["ROC-AUC", f.roc_auc.toFixed(3)], ["blocked paths caught", pct(f.nlos_recall)], ["clear paths recognised", pct(f.los_recall)]].map(([l, v]) => `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("");
  const c = f.confusion; $("#mcm").innerHTML = `<div class="h"></div><div class="h">said clear</div><div class="h">said blocked</div><div class="h">truly clear</div><div class="ok"><b>${c.tn}</b></div><div class="no"><b>${c.fp}</b></div><div class="h">truly blocked</div><div class="no"><b>${c.fn}</b></div><div class="ok"><b>${c.tp}</b></div>`;
  const imp = m.importances.full, mx = Math.max(...Object.values(imp));
  $("#mimp").innerHTML = Object.entries(imp).map(([k, v]) => `<div class="bar-r"><span>${k}</span><div class="tr"><i style="width:${v / mx * 100}%"></i></div><span class="sub">${(v * 100).toFixed(1)}%</span></div>`).join("");
  const H = m.range_hist, n = H.bins.length, mxh = Math.max(...H["0"], ...H["1"]), W = 400, Ht = 160, bw = W / n;
  const path = a => a.map((v, i) => `${i ? "L" : "M"}${(i * bw + bw / 2).toFixed(1)},${(Ht - v / mxh * (Ht - 10)).toFixed(1)}`).join("");
  $("#mhist").innerHTML = `<path d="${path(H["0"])}" fill="none" stroke="var(--los)" stroke-width="2.4"/><path d="${path(H["1"])}" fill="none" stroke="var(--nlos)" stroke-width="2.4"/>
  ${[0, 4, 8, 12, 16].map(m => `<text x="${m / 16.5 * W}" y="180" fill="#8e9bc4" font-size="10" font-family="Manrope">${m} m</text>`).join("")}
  <text x="250" y="20" fill="var(--los)" font-size="11" font-family="Manrope">clear</text><text x="290" y="20" fill="var(--nlos)" font-size="11" font-family="Manrope">blocked</text>`;
}
boot();
