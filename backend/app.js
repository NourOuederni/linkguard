const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const f2 = n => Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 });
const pct = x => (x * 100).toFixed(1) + "%";
const SID = (() => { try { let s = sessionStorage.getItem("lg_sid"); if (!s) { s = "s-" + Math.random().toString(36).slice(2, 10); sessionStorage.setItem("lg_sid", s); } return s; } catch (e) { return "s-anon"; } })();
const track = (name, detail) => fetch("/api/events", { method: "POST", headers: { "Content-Type": "application/json", "X-Session-Id": SID }, body: JSON.stringify({ name, detail }), keepalive: true }).catch(() => { });
async function api(path, opts = {}) {
  opts.headers = { ...(opts.headers || {}), "X-Session-Id": SID };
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
  if (v === "history") loadHistory(); if (v === "model") { loadModel(); loadLearning(); }
  v === "live" ? startLive() : stopLive(); track("view_open", { view: v }); $(".main").scrollTo(0, 0);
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
$("#reset").onclick = () => { track("form_reset"); GROUPS.forEach(g => g[1].forEach(([k, , d]) => $("#f-" + k).value = d)); setCir(null); state.truth = null; $$("#examples .pill").forEach(p => p.classList.remove("on")); };
$("#circlear").onclick = () => { setCir(null); track("pulse_removed"); };
$("#cirpaste").onclick = () => {
  if ($("#cirta")) return;
  const w = document.createElement("div"); w.id = "cirta"; w.style.marginTop = "10px";
  w.innerHTML = `<textarea rows="4" style="width:100%;border-radius:12px;padding:10px;background:rgba(6,10,28,.6);border:1px solid var(--line)" placeholder="1016 numbers separated by commas, spaces or new lines"></textarea><div class="row" style="margin-top:8px"><button type="button" class="pill on" id="cirok">Use these values</button><button type="button" class="pill" id="circancel">Cancel</button></div>`;
  $(".cirbox").after(w);
  $("#circancel").onclick = () => w.remove();
  $("#cirok").onclick = () => {
    const a = $("textarea", w).value.split(/[\s,;]+/).filter(Boolean).map(Number);
    if (a.length !== 1016 || a.some(isNaN)) return toast(`Need exactly 1016 numbers (got ${a.length})`);
    setCir(a); w.remove(); track("pulse_pasted");
  };
};

async function loadExamples() {
  try {
    state.ex = await api("/examples?n=8");
    const box = $("#examples");
    state.ex.forEach((e, i) => { const b = document.createElement("button"); b.type = "button"; b.className = "pill"; b.textContent = "Reading " + (i + 1); b.onclick = () => { $$("#examples .pill").forEach(p => p.classList.remove("on")); b.classList.add("on"); fill(e); track("example_loaded", { n: i + 1 }); }; box.append(b); });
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
  <p style="margin-top:10px;color:#cdd6f6;max-width:460px">${r.advice}</p>
  <div class="fb" id="fb"><span class="sub">Was this right?</span><button class="pill" data-a="y">Yes</button><button class="pill" data-a="n">No, it was ${los ? "blocked" : "clear"}</button></div></div></div>
  <div style="margin-top:22px"><span class="sub">What tipped the decision</span><div class="sigs">${r.signals.map(s => `<div class="sig"><div>${s.name}<div class="sub">${f2(s.value)} (typical clear ${f2(s.typical_los)}, blocked ${f2(s.typical_nlos)})</div></div>
  <div class="bar"><i class="${s.leans.toLowerCase()}" style="width:${Math.max(8, s.strength * 100)}%"></i></div><div class="tt">${tagFor(s.leans)}</div></div>`).join("")}</div></div>
  ${r.pulse ? `<div style="margin-top:22px"><span class="sub">Received pulse, aligned on the first path</span>${pulseSvg(r.pulse)}</div>` : ""}`;
  $$("#fb .pill").forEach(b => b.onclick = async () => {
    const truth = b.dataset.a === "y" ? r.label : (r.label === "LOS" ? "NLOS" : "LOS");
    try { await api("/feedback", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ observation_id: r.observation_id, true_label: truth }) });
      $("#fb").innerHTML = `<span class="sub">Thanks. Saved as a training example.</span>`; refreshSide(); } catch (e) { toast(e.message); }
  });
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
  loadConfig(); loadExamples(); refreshSide(); show(location.hash.slice(1) || "check");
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
  $("#dl").onclick = () => { track("csv_downloaded");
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
$("#clearhist").onclick = async () => { const r = await api("/history", { method: "DELETE" }); loadHistory(); refreshSide(); toast(`Cleared ${r.deleted} checks` + (r.kept_labeled ? ` (kept ${r.kept_labeled} labelled training examples)` : "")); };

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

/* ---------- learning from users (model page) ---------- */
async function loadLearning() {
  try {
    const s = await api("/observations/stats"), m = await api("/model");
    $("#l-ver").textContent = "model " + m.version;
    $("#learn").innerHTML = [["labelled examples", s.labeled], ["new since last training", s.labeled_new], ["verdicts users corrected", s.model_was_wrong], ["labels with a pulse", s.labeled_with_pulse]]
      .map(([l, v]) => `<div class="kpi"><b>${v}</b><span>${l}</span></div>`).join("");
  } catch (e) { }
}

/* ---------- live dashboard ---------- */
let CFG = {}, liveT = null, livePaused = false, liveMin = 60, seenTs = 0;
async function loadConfig() { try { CFG = await api("/config"); const k = $("#kibana-link"); if (CFG.kibana_dashboard) { k.href = CFG.kibana_dashboard; k.hidden = false; k.onclick = () => track("kibana_opened"); } } catch (e) { } }
function startLive() { stopLive(); pullLive(); liveT = setInterval(() => { if (!livePaused && !document.hidden) pullLive(); }, 5000); }
function stopLive() { clearInterval(liveT); liveT = null; }
$("#live-pause").onclick = e => { livePaused = !livePaused; e.target.textContent = livePaused ? "Resume" : "Pause"; $("#live-dot").classList.toggle("off", livePaused); if (!livePaused) pullLive(); };
$$("#live-range .pill").forEach(b => b.onclick = () => { liveMin = +b.dataset.min; seenTs = 0; $$("#live-range .pill").forEach(p => p.classList.toggle("on", p === b)); pullLive(); });
async function pullLive() {
  try {
    const [a, h] = await Promise.all([api("/analytics?minutes=" + liveMin), api("/health")]);
    renderLive(a, h); $("#live-dot").classList.remove("off"); $("#live-upd").textContent = "live · updated " + new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch (e) { $("#live-dot").classList.add("off"); $("#live-upd").textContent = "connection lost, retrying…"; }
}
const VIEWS = { check: "Check a link", batch: "Batch upload", history: "History", live: "Live dashboard", model: "The model" };
const USE = { example_loaded: "Loaded an example reading", pulse_pasted: "Attached a pulse", pulse_removed: "Removed a pulse", csv_downloaded: "Downloaded batch results", batch_upload: "Uploaded a CSV", form_reset: "Reset the form", feedback_given: "Gave feedback on a verdict", kibana_opened: "Opened Kibana" };
function bars(el, rows, empty) {
  const mx = Math.max(1, ...rows.map(r => r[1]));
  el.innerHTML = rows.length ? rows.map(([k, v]) => `<div class="bar-r"><span>${esc(k)}</span><div class="tr"><i style="width:${v / mx * 100}%"></i></div><span class="sub">${v}</span></div>`).join("") : `<span class="sub">${empty}</span>`;
}
function stacked(tl, bucket) {
  const W = 640, H = 210, base = 182, n = tl.length, bw = W / n, mx = Math.max(1, ...tl.map(b => b.clear + b.blocked)), y = v => v / mx * (base - 22);
  const hm = t => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const total = tl.reduce((s, b) => s + b.clear + b.blocked, 0);
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;display:block" role="img" aria-label="${total} checks in the selected window, in ${bucket / 60} minute buckets">
  <line x1="0" x2="${W}" y1="${base}" y2="${base}" stroke="rgba(255,255,255,.18)"/>
  ${tl.map((b, i) => { const hc = y(b.clear), hb = y(b.blocked), x = i * bw + 2; return `<rect x="${x}" y="${base - hc}" width="${bw - 4}" height="${hc}" rx="2" fill="var(--los)"/><rect x="${x}" y="${base - hc - hb}" width="${bw - 4}" height="${hb}" rx="2" fill="var(--nlos)"/>`; }).join("")}
  <text x="0" y="${H - 6}" fill="#8e9bc4" font-size="11">${hm(tl[0].t)}</text><text x="${W / 2}" y="${H - 6}" text-anchor="middle" fill="#8e9bc4" font-size="11">${hm(tl[Math.floor(n / 2)].t)}</text><text x="${W}" y="${H - 6}" text-anchor="end" fill="#8e9bc4" font-size="11">${hm(tl[n - 1].t)}</text>
  <text x="0" y="12" fill="#8e9bc4" font-size="11">max ${mx} per ${bucket >= 3600 ? bucket / 3600 + " h" : bucket / 60 + " min"}</text></svg>`;
}
function renderLive(a, h) {
  const t = a.totals, l = a.latency;
  $("#lv-checks").textContent = t.checks.toLocaleString(); $("#lv-checks2").textContent = `${t.clear} clear, ${t.blocked} blocked`;
  $("#lv-share").textContent = t.blocked_share == null ? "–" : Math.round(t.blocked_share * 100) + "%"; $("#lv-share2").textContent = "of all readings checked";
  $("#lv-sess").textContent = t.sessions; $("#lv-sess2").textContent = `${t.uploads} CSV upload${t.uploads === 1 ? "" : "s"}`;
  $("#lv-lat").textContent = l.p95 == null ? "–" : l.p95 + " ms"; $("#lv-lat2").textContent = l.requests ? `${l.requests} requests, ${l.errors} errors` : "no requests yet";
  $("#lv-chart").innerHTML = stacked(a.timeline, a.bucket_seconds);
  const rows = [["Single link checks", a.sources.single || 0], ["Readings scored from CSVs", a.sources.batch || 0],
    ...Object.entries(a.usage).filter(([k]) => k !== "feedback_given" || true).map(([k, v]) => [USE[k] || k, v]), ...Object.entries(a.views).map(([k, v]) => ["Opened: " + (VIEWS[k] || k), v])]
    .filter(r => r[1] > 0).sort((x, y) => y[1] - x[1]);
  bars($("#lv-usage"), rows, "No activity in this window yet. Use the app and watch this fill up.");
  const fresh = seenTs; seenTs = Math.max(seenTs, ...a.activity.map(x => x.ts), 0);
  $("#lv-feed").innerHTML = a.activity.length ? a.activity.map(x => `<div class="li feed ${x.ts > fresh && fresh ? "new" : ""}"><span>${esc(x.text)}</span><span class="sub">${ago(x.ts)}</span></div>`).join("") : `<span class="sub">Waiting for activity…</span>`;
  bars($("#lv-models"), Object.entries(a.models).map(([k, v]) => [k === "full" ? "Pulse model" : "Quick model", v]), "No checks yet.");
  $("#lv-fb").innerHTML = t.feedback ? `<b style="font-size:22px;color:var(--text)">${Math.round(t.feedback_correct / t.feedback * 100)}%</b> of ${t.feedback} rated verdicts were correct` : "No feedback yet. Users can rate verdicts on the check page.";
  const es = h.elasticsearch || {};
  $("#lv-pipe").innerHTML = `<div class="li"><span>Model</span><span class="tag neutral">${esc(h.model_version)}</span></div>
   <div class="li"><span>Elasticsearch</span>${!es.enabled ? `<span class="tag neutral">not configured</span>` : es.connected ? `<span class="tag los">connected</span>` : `<span class="tag nlos">unreachable</span>`}</div>
   ${es.enabled ? `<div class="li"><span class="sub">events shipped / queued</span><span class="sub">${es.shipped} / ${es.queued}</span></div>` : `<div class="li"><span class="sub">Set ES_URL to ship events to Elasticsearch and Kibana.</span></div>`}`;
}
