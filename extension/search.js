import { SITES, EXTRA, runSearch } from "./sites.js";
import { analyze, variants, score, aiRewrite } from "./smart.js";

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtN = n => n == null ? "" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "k" : String(n);
const fmtB = n => !n ? "" : n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.round(n / 1024) + " KB";
const MODEL_EXT = /\.(stl|3mf|obj)$/i;
const CFG_KEYS = ["thingiverse_token", "cults_username", "cults_api_key", "mmf_api_key", "anthropic_api_key"];

let cfg = {}, enabled = {}, prefs = { smart: true, sort: "relevance" };
let state = { q: "", gen: 0, per: {}, queries: [], analysis: null };

const getCfg = async () => (await chrome.storage.local.get("cfg")).cfg || {};
const configured = s => (s.needs || []).every(k => cfg[k]);
const siteOf = k => SITES.find(s => s.key === k) || { name: k, color: "#666" };

// Images load directly; if a CDN refuses the hotlink, retry once through fetch() (host permission + header rules).
document.addEventListener("error", async e => {
  const el = e.target;
  if (el.tagName !== "IMG" || el.dataset.retried || !el.dataset.src) return;
  el.dataset.retried = "1";
  try {
    const r = await fetch(el.dataset.src, { credentials: "omit" });
    if (!r.ok) throw 0;
    el.src = URL.createObjectURL(await r.blob());
  } catch { el.classList.add("broken"); }
}, true);
const imgTag = (u, extra = "") => u ? `<img ${extra} src="${esc(u)}" data-src="${esc(u)}" referrerpolicy="no-referrer" alt="">` : "";

async function init() {
  cfg = await getCfg();
  enabled = (await chrome.storage.local.get("enabled")).enabled || {};
  SITES.forEach(s => { if (!(s.key in enabled)) enabled[s.key] = true; });
  prefs = { ...prefs, ...((await chrome.storage.local.get("prefs")).prefs || {}) };
  $("#smart").checked = prefs.smart; $("#sort").value = prefs.sort;
  $("#smart").onchange = () => { prefs.smart = $("#smart").checked; chrome.storage.local.set({ prefs }); if (state.q) search(); };
  $("#sort").onchange = () => { prefs.sort = $("#sort").value; chrome.storage.local.set({ prefs }); renderGrid(); };
  renderChips(); renderLinks();
  const q0 = new URLSearchParams(location.search).get("q");
  if (q0) { $("#q").value = q0; search(); }
}

function renderChips() {
  $("#chips").innerHTML = SITES.map(s => {
    const p = state.per[s.key];
    let st = "";
    if (p) {
      if (p.status === "loading") st = '<span class="spin"></span>';
      else if (p.error) st = `<span class="st err" title="${esc(p.error)}">${p.needs_config ? "key" : "error"}</span>`;
      else st = `<span class="st">${p.results.length}</span>`;
    } else if (!configured(s)) st = '<span class="st" title="Needs API key">key</span>';
    return `<span class="chip ${enabled[s.key] ? "" : "off"}" data-k="${s.key}" title="Click to toggle">
      <span class="dot" style="background:${s.color}"></span>${esc(s.name)} ${st}</span>`;
  }).join("");
  document.querySelectorAll(".chip").forEach(c => c.onclick = () => {
    const k = c.dataset.k; enabled[k] = !enabled[k];
    chrome.storage.local.set({ enabled });
    if (enabled[k] && state.q && !state.per[k]) runSite(k, 0, state.gen);
    renderChips(); renderGrid();
  });
}

function renderLinks() {
  const q = encodeURIComponent($("#q").value.trim());
  $("#links").innerHTML = "Open on site: " + [...SITES, ...EXTRA].map(l =>
    `<a href="${esc(l.web.replace("{q}", q))}" target="_blank" rel="noopener">${esc(l.name)}</a>`).join("");
}

async function search() {
  const q = $("#q").value.trim();
  if (!q) return;
  const gen = state.gen + 1;
  const queries = prefs.smart ? variants(q) : [q];
  state = { q, gen, per: {}, queries, analysis: analyze(q) };
  history.replaceState(null, "", "?q=" + encodeURIComponent(q));
  document.title = q + " — PartSearch";
  renderLinks(); renderSearched();
  $("#grid").innerHTML = "";
  SITES.filter(s => enabled[s.key]).forEach(s => runSite(s.key, 0, gen, queries));
  renderChips();
  // Optional: let Claude rewrite the description into better searches; extra queries are added as they arrive.
  if (prefs.smart && cfg.anthropic_api_key) {
    state.ai = "pending"; renderSearched();
    try {
      const ai = await aiRewrite(q, cfg.anthropic_api_key);
      if (gen !== state.gen || !ai) return;
      state.analysis = analyze(q, ai.synonyms);
      const extra = ai.queries.filter(x => !state.queries.some(y => y.toLowerCase() === x.toLowerCase())).slice(0, 2);
      state.queries.push(...extra); state.ai = "ok";
      if (extra.length) SITES.filter(s => enabled[s.key]).forEach(s => runSite(s.key, 0, gen, extra));
    } catch (e) {
      if (gen === state.gen) state.ai = "AI rewrite failed: " + (e.message || e);
    }
    if (gen === state.gen) { renderSearched(); renderGrid(); }
  }
}

function renderSearched() {
  const el = $("#searched");
  if (!state.q || !prefs.smart) { el.textContent = ""; return; }
  const ai = state.ai === "pending" ? ' <span class="spin"></span> asking Claude…'
    : state.ai && state.ai !== "ok" ? ` <span class="err">(${esc(state.ai)})</span>` : state.ai === "ok" ? " ✦" : "";
  el.innerHTML = "Searched: " + state.queries.map(x => `<span class="qv">${esc(x)}</span>`).join(" ") + ai;
}

// Runs one or more query strings against a site and merges into that site's result list.
async function runSite(key, page, gen, queries = state.queries) {
  const p = state.per[key] || (state.per[key] = { results: [], page: 0, inflight: 0, more: false, errors: [] });
  p.inflight++; p.status = "loading"; renderChips();
  const rs = await Promise.all(queries.map(q => runSearch(siteOf(key), q, page, cfg)));
  if (gen !== state.gen) return;
  const seen = new Map(p.results.map(x => [x.url, x]));
  rs.forEach((r, vi) => {
    p.web = p.web || r.web;
    if (r.error) { p.errors.push(r.error); p.needs_config = p.needs_config || !!r.needs_config; return; }
    r.results.forEach((x, rank) => {
      const old = seen.get(x.url);
      if (old) { old.rank = Math.min(old.rank, rank); return; }
      x.rank = rank; x.order = p.results.length; p.results.push(x); seen.set(x.url, x);
    });
    if (r.more) p.more = true;
  });
  p.page = Math.max(p.page, page);
  // Only report an error if nothing worked for this site.
  p.error = p.results.length ? null : (p.errors[0] || null);
  if (p.error) p.more = false;
  if (--p.inflight === 0) p.status = "done";
  renderChips(); renderGrid();
}

function merged() {
  const lists = SITES.filter(s => enabled[s.key] && state.per[s.key]).map(s => state.per[s.key].results);
  if (prefs.sort === "interleave" || (!prefs.smart && prefs.sort === "relevance")) {
    // round-robin by each site's own order
    const out = [], max = Math.max(0, ...lists.map(l => l.length));
    for (let i = 0; i < max; i++) for (const l of lists) if (l[i]) out.push(l[i]);
    return out;
  }
  const all = lists.flat();
  if (prefs.sort === "downloads") return all.sort((a, b) => ((b.downloads || 0) + 3 * (b.likes || 0)) - ((a.downloads || 0) + 3 * (a.likes || 0)));
  all.forEach(x => { x._score = score(state.analysis, x, x.rank); });
  return all.sort((a, b) => b._score - a._score);
}

function renderGrid() {
  const items = merged();
  $("#notes").innerHTML = SITES.filter(s => enabled[s.key] && state.per[s.key]?.error).map(s => {
    const p = state.per[s.key];
    return `<div class="note ${p.needs_config ? "cfg" : ""}"><b>${esc(s.name)}:</b> ${esc(p.error)}
      ${p.web ? ` — <a href="${esc(p.web)}" target="_blank" rel="noopener">search on ${esc(s.name)}</a>` : ""}</div>`;
  }).join("");
  const loading = Object.values(state.per).some(p => p.status === "loading");
  if (!items.length) {
    $("#grid").innerHTML = `<div class="empty">${loading ? "Searching…" : state.q ? "No results." : ""}</div>`;
  } else {
    $("#grid").innerHTML = items.map((it, i) => {
      const s = siteOf(it.site);
      const stats = [it.likes != null ? "♥ " + fmtN(it.likes) : "", it.downloads != null ? "⬇ " + fmtN(it.downloads) : ""].filter(Boolean).join("  ");
      return `<div class="card" data-i="${i}">
        <div class="thumb">${imgTag(it.thumb, 'loading="lazy"')}
          <span class="badge" style="background:${s.color}">${esc(s.name)}</span></div>
        <div class="meta"><div class="title" title="${esc(it.title)}">${esc(it.title)}</div>
          <div class="sub"><span class="au">${esc(it.author || "")}</span><span>${stats}</span></div></div></div>`;
    }).join("");
    document.querySelectorAll(".card").forEach(c => c.onclick = e => {
      if (e.ctrlKey || e.metaKey) { window.open(items[+c.dataset.i].url, "_blank"); return; }
      openModal(items[+c.dataset.i]);
    });
  }
  const anyMore = SITES.some(s => enabled[s.key] && state.per[s.key]?.more);
  $("#more").style.display = anyMore && !loading ? "inline-block" : "none";
}

$("#more").onclick = () => SITES.forEach(s => {
  const p = state.per[s.key];
  if (enabled[s.key] && p?.more) { p.more = false; runSite(s.key, p.page + 1, state.gen); }
});

// ───────── modal ─────────
let cur = null;
function showImage(u) {
  window.Viewer?.dispose();
  $("#view").innerHTML = u ? imgTag(u) : '<div class="dim">No image</div>';
  document.querySelectorAll("#strip img").forEach(e => e.classList.toggle("sel", e.dataset.src === u));
}
function renderStrip(urls) {
  $("#strip").innerHTML = urls.map(u => imgTag(u, 'loading="lazy"')).join("");
  document.querySelectorAll("#strip img").forEach(e => e.onclick = () => showImage(e.dataset.src));
  document.querySelector("#strip img")?.classList.add("sel");
}

async function openModal(it) {
  cur = it;
  const s = siteOf(it.site);
  $("#modal").classList.add("open");
  showImage(it.thumb);
  renderStrip([it.thumb].filter(Boolean));
  $("#side").innerHTML = `
    <h2>${esc(it.title)}</h2>
    <div class="sub"><span><span class="badge" style="position:static;background:${s.color}">${esc(s.name)}</span>
      ${it.author ? " by " + esc(it.author) : ""}</span></div>
    <div class="dim">${it.likes != null ? "♥ " + fmtN(it.likes) + " &nbsp; " : ""}${it.downloads != null ? "⬇ " + fmtN(it.downloads) : ""}</div>
    <a href="${esc(it.url)}" target="_blank" rel="noopener"><button class="primary" style="width:100%">Open on ${esc(s.name)} ↗</button></a>
    <div><b>3D files</b><div class="files" id="files"><div class="dim">${it.has_detail ? '<span class="spin"></span> loading…' : "Not available from this site directly — download from the site, then drop the file below."}</div></div></div>
    <div class="drop" id="drop">Drop an STL / 3MF / OBJ here to preview it</div>`;
  wireDrop($("#drop"));
  const site = siteOf(it.site);
  if (!it.has_detail || !site.detail) return;
  try {
    const d = await site.detail(it.id, cfg);
    if (cur !== it) return;
    if (d.images?.length) renderStrip(d.images);
    const files = (d.files || []).filter(f => MODEL_EXT.test(f.name));
    $("#files").innerHTML = files.length
      ? files.map((f, i) => `<div class="file"><span class="fn" title="${esc(f.name)}">${esc(f.name)}</span>
          <span class="dim">${fmtB(f.size)}</span><button data-i="${i}">View 3D</button></div>`).join("")
      : '<div class="dim">No STL/3MF/OBJ files listed.</div>';
    document.querySelectorAll("#files button").forEach(b => b.onclick = () => loadRemote(it, files[+b.dataset.i], b));
  } catch (e) {
    if (cur === it) $("#files").innerHTML = `<div class="dim">Couldn't load files: ${esc(e.message || e)}</div>`;
  }
}

async function loadRemote(it, f, btn) {
  const old = btn.textContent; btn.innerHTML = '<span class="spin"></span>'; btn.disabled = true;
  try {
    showModel(await siteOf(it.site).file(it.id, f.id, cfg), f.name);
  } catch (e) {
    alertBox("Couldn't fetch the file: " + (e.message || e) + ". Download it from the site and drop it in the box instead.");
  } finally { btn.textContent = old; btn.disabled = false; }
}

function showModel(buf, name) {
  if (!window.Viewer) { alertBox("3D viewer failed to load."); return; }
  document.querySelectorAll("#strip img").forEach(e => e.classList.remove("sel"));
  window.Viewer.show($("#view"), buf, name);
}
function alertBox(msg) {
  const d = document.createElement("div"); d.className = "note"; d.textContent = msg;
  $("#side").prepend(d); setTimeout(() => d.remove(), 8000);
}
function wireDrop(el) {
  ["dragenter", "dragover"].forEach(ev => el.addEventListener(ev, e => { e.preventDefault(); el.classList.add("hot"); }));
  ["dragleave", "drop"].forEach(ev => el.addEventListener(ev, e => { e.preventDefault(); el.classList.remove("hot"); }));
  el.addEventListener("drop", e => { const f = e.dataTransfer.files[0]; if (f) readLocal(f); });
}
async function readLocal(f) {
  if (!MODEL_EXT.test(f.name)) { alertBox("Supported: .stl, .3mf, .obj"); return; }
  showModel(await f.arrayBuffer(), f.name);
}

function closeModal() { window.Viewer?.dispose(); $("#modal").classList.remove("open"); cur = null; }
$("#mclose").onclick = closeModal;
$("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };
document.addEventListener("keydown", e => { if (e.key === "Escape" && $("#modal").classList.contains("open")) closeModal(); });

$("#openLocal").onclick = () => $("#localFile").click();
$("#localFile").onchange = e => {
  const f = e.target.files[0]; if (!f) return;
  cur = null;
  $("#modal").classList.add("open"); $("#strip").innerHTML = "";
  $("#side").innerHTML = `<h2>${esc(f.name)}</h2><div class="dim">Local file · drag to rotate, scroll to zoom, right-drag to pan.</div>
    <div class="drop" id="drop">Drop another STL / 3MF / OBJ here</div>`;
  wireDrop($("#drop"));
  readLocal(f); e.target.value = "";
};

// ───────── settings ─────────
$("#settingsBtn").onclick = async () => {
  cfg = await getCfg();
  const f = $("#sform"); f.reset();
  f.cults_username.value = cfg.cults_username || "";
  $("#s_tv").textContent = cfg.thingiverse_token ? "✓ set" : "";
  $("#s_cu").textContent = cfg.cults_username ? "✓ set" : "";
  $("#s_ck").textContent = cfg.cults_api_key ? "✓ set" : "";
  $("#s_mm").textContent = cfg.mmf_api_key ? "✓ set" : "";
  $("#s_ai").textContent = cfg.anthropic_api_key ? "✓ set" : "";
  $("#settings").showModal();
};
$("#settings").addEventListener("close", async () => {
  if ($("#settings").returnValue !== "save") return;
  const fd = Object.fromEntries(new FormData($("#sform")));
  cfg = await getCfg();
  for (const k of CFG_KEYS) { const v = String(fd[k] || "").trim(); if (v) cfg[k] = v; }
  await chrome.storage.local.set({ cfg });
  renderChips();
  if (state.q) search();
});

$("#go").onclick = search;
$("#q").addEventListener("keydown", e => { if (e.key === "Enter") search(); });
$("#q").addEventListener("input", renderLinks);
init();
