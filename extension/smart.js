// Smart search: turns loose/natural-language queries into a few keyword variants for the sites,
// and scores every returned title against the query's *concepts* (synonym groups), so results
// match on meaning rather than exact words. Pure functions — no DOM, no chrome.* (unit-testable in node).

// ───────── vocabulary ─────────
const STOPWORDS = new Set((
  "a an the for of to and or with without my me i im i'm ive i've we our you your need needs want wants wanted " +
  "looking look find finding search searching some something thing things stuff that which who can could would should " +
  "will please on in at by from into onto is are be been being it its it's this these those use used using make making " +
  "made help get got have has having like just really very good nice best simple small little one two any kind type sort " +
  "print printable printed 3d model models stl file files design designs part parts"
).split(/\s+/));
// Words kept even though they look generic, because they change what part you get.
const KEEP = new Set(["on", "off", "in", "out", "up", "down", "top", "bottom", "left", "right", "mini", "micro", "nano", "max", "pro"]);
const KEEP_AS_STOP_IN_LONG = new Set(["on", "in", "up", "down", "out", "off"]); // dropped only in long, sentence-like input

// Synonym groups. First entry is the "canonical" form used when generating a variant.
// Multi-word entries are matched as phrases. Keep these lower-case.
const GROUPS = [
  ["case", "enclosure", "housing", "box", "shell"],
  ["mount", "holder", "bracket", "stand", "cradle", "dock", "hold"],
  ["clip", "clamp", "clasp"],
  ["raspberry pi", "rpi", "raspi", "rasp pi"],
  ["raspberry pi 5", "rpi5", "pi5", "rpi 5", "pi 5"],
  ["raspberry pi 4", "rpi4", "pi4", "rpi 4", "pi 4"],
  ["raspberry pi zero", "pi zero", "rpi zero", "pizero"],
  ["arduino uno", "uno"],
  ["arduino nano", "nano"],
  ["esp32", "esp-32", "esp 32", "esp32 devkit"],
  ["esp8266", "nodemcu", "wemos d1", "d1 mini"],
  ["stm32", "nucleo", "blue pill", "bluepill"],
  ["cover", "lid", "cap"],
  ["organizer", "organiser", "storage", "tray", "bin", "caddy"],
  ["drawer", "drawers"],
  ["hook", "hanger"],
  ["knob", "dial", "handle", "grip"],
  ["spacer", "standoff", "stand-off"],
  ["adapter", "adaptor", "coupler", "converter"],
  ["gear", "cog", "sprocket"],
  ["hinge", "pivot"],
  ["cable management", "cable clip", "wire clip", "cable holder", "cable organizer", "cord organizer"],
  ["wall mount", "wall mounted", "wall holder", "wall bracket"],
  ["desk mount", "under desk", "desk clamp"],
  ["vesa", "vesa mount", "monitor mount"],
  ["phone stand", "phone holder", "phone mount", "phone dock", "smartphone stand"],
  ["headphone stand", "headphone holder", "headset stand", "headset holder"],
  ["bike", "bicycle", "cycling"],
  ["handlebar", "bar mount", "handle bar"],
  ["gopro", "action camera", "go pro"],
  ["tripod", "camera mount"],
  ["light switch", "switch plate", "switch cover", "wall plate"],
  ["spool holder", "filament holder", "spool mount"],
  ["filament guide", "filament runout", "runout sensor"],
  ["fan duct", "part cooling", "fan shroud", "cooling duct"],
  ["fan mount", "fan holder", "fan bracket", "fan grill", "fan guard"],
  ["hotend", "hot end"],
  ["extruder", "toolhead", "tool head"],
  ["voron", "voron 2.4", "voron trident"],
  ["ender 3", "ender3", "ender-3"],
  ["bambu", "bambu lab", "x1c", "p1s", "p1p", "a1"],
  ["2020 extrusion", "2020", "v-slot", "aluminum extrusion", "aluminium extrusion", "t-slot"],
  ["t-nut", "tnut", "t nut", "slot nut"],
  ["din rail", "din-rail", "35mm rail"],
  ["18650", "18650 battery", "18650 holder", "li-ion cell"],
  ["battery holder", "battery box", "battery case", "battery storage"],
  ["usb-c", "usb c", "type-c", "type c"],
  ["pcb", "circuit board", "board"],
  ["oled", "oled display", "ssd1306"],
  ["lcd", "display", "screen"],
  ["sensor", "probe"],
  ["vase", "planter", "pot"],
  ["planter", "flower pot", "plant pot"],
  ["toolholder", "tool holder", "tool rack", "tool organizer"],
  ["screwdriver holder", "screwdriver rack", "bit holder"],
  ["sd card", "sdcard", "micro sd", "microsd"],
  ["remote", "remote control", "controller"],
  ["controller stand", "controller holder", "gamepad holder"],
  ["keychain", "key chain", "keyring", "key ring", "fob"],
  ["miniature", "figurine", "figure", "mini figure"],
  ["replacement", "spare", "repair"],
  ["thread", "threaded", "screw"],
  ["nut", "bolt", "fastener"],
  ["washer", "shim"],
  ["funnel", "chute"],
  ["shelf", "shelves", "rack"],
  ["lamp", "light", "lampshade", "lamp shade"],
  ["car", "auto", "vehicle", "automotive"],
  ["audi", "vw", "volkswagen"],
  ["drone", "quadcopter", "fpv"],
];

// Spelling / shorthand normalisation applied before anything else.
const NORMALIZE = [
  [/\brasberry\b/g, "raspberry"], [/\brasbery\b/g, "raspberry"], [/\braspbery\b/g, "raspberry"],
  [/\benclousure\b/g, "enclosure"], [/\benclosue\b/g, "enclosure"], [/\bbraket\b/g, "bracket"],
  [/\bholdr\b/g, "holder"], [/\bmnt\b/g, "mount"], [/\bw\/o\b/g, "without"], [/\bw\//g, "with "],
  [/(\d+)\s*mm\b/g, "$1mm"], [/(\d+)\s*"/g, "$1in"],
];

// ───────── text utils ─────────
export function normText(s) {
  let t = String(s || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "");
  for (const [re, rep] of NORMALIZE) t = t.replace(re, rep);
  return t.replace(/[_/|,;:!?()[\]{}"“”'’+*#@&]+/g, " ").replace(/\s+/g, " ").trim();
}
export function stem(w) {
  if (w.length <= 3 || /\d/.test(w)) return w;
  if (w.endsWith("ies") && w.length > 4) return w.slice(0, -3) + "y";
  if (/(ches|shes|sses|xes|zes)$/.test(w)) return w.slice(0, -2);
  if (w.endsWith("ing") && w.length > 5) { const b = w.slice(0, -3); return /(.)\1$/.test(b) ? b.slice(0, -1) : b; }
  if (w.endsWith("ed") && w.length > 4) { const b = w.slice(0, -2); return /(.)\1$/.test(b) ? b.slice(0, -1) : b; }
  if (w.endsWith("ers") && w.length > 5) return w.slice(0, -1);
  if (w.endsWith("s") && !/(ss|us|is)$/.test(w)) return w.slice(0, -1);
  return w;
}
const tokens = s => normText(s).split(" ").filter(Boolean);
const stems = s => tokens(s).map(stem);

function editDistance1(a, b) {            // true if Damerau-Levenshtein distance ≤ 1
  if (a === b) return true;
  const la = a.length, lb = b.length;
  if (Math.abs(la - lb) > 1) return false;
  let i = 0; while (i < la && i < lb && a[i] === b[i]) i++;
  if (la === lb) {
    if (a.slice(i + 1) === b.slice(i + 1)) return true;                                   // substitution
    return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2);    // transposition
  }
  return la > lb ? a.slice(i + 1) === b.slice(i) : a.slice(i) === b.slice(i + 1);         // deletion/insertion
}

// Index groups by stemmed phrase for fast lookup.
const PHRASE_INDEX = new Map();            // "raspberri pi" (stemmed, space-joined) -> [groupIdx...]
let MAX_PHRASE = 1;
GROUPS.forEach((g, gi) => g.forEach(term => {
  const key = stems(term).join(" ");
  MAX_PHRASE = Math.max(MAX_PHRASE, key.split(" ").length);
  if (!PHRASE_INDEX.has(key)) PHRASE_INDEX.set(key, []);
  PHRASE_INDEX.get(key).push(gi);
}));

// ───────── query analysis ─────────
// Returns { raw, keywords: "core keyword string", concepts: [{label, alts:[stemmed phrases]}] }
export function analyze(query, extraGroups = []) {
  const raw = String(query || "").trim();
  const toks = tokens(raw);
  const long = toks.length >= 6;
  const kept = toks.filter(t => KEEP.has(t) ? !(long && KEEP_AS_STOP_IN_LONG.has(t)) : !STOPWORDS.has(t));
  const core = kept.length ? kept : toks;
  const st = core.map(stem);

  const concepts = [];
  for (let i = 0; i < st.length;) {
    let matched = null;
    for (let n = Math.min(MAX_PHRASE, st.length - i); n >= 1 && !matched; n--) {
      const key = st.slice(i, i + n).join(" ");
      if (PHRASE_INDEX.has(key)) matched = { n, key, groups: PHRASE_INDEX.get(key) };
    }
    if (matched) {
      const alts = new Set([matched.key]);
      matched.groups.forEach(gi => GROUPS[gi].forEach(t => alts.add(stems(t).join(" "))));
      concepts.push({ label: core.slice(i, i + matched.n).join(" "), alts: [...alts], groups: matched.groups });
      i += matched.n;
    } else {
      concepts.push({ label: core[i], alts: [st[i]], groups: [] });
      i++;
    }
  }
  // Extra synonym groups (e.g. from the AI rewrite) attach to any concept they overlap.
  for (const g of extraGroups) {
    const gs = g.map(t => stems(t).join(" ")).filter(Boolean);
    const c = concepts.find(c => gs.some(x => c.alts.includes(x)));
    if (c) gs.forEach(x => { if (!c.alts.includes(x)) c.alts.push(x); });
  }
  return { raw, keywords: core.join(" "), concepts };
}

// Up to `max` distinct query strings to send to the sites: original, keyword-only, synonym-swapped.
export function variants(query, max = 3, aiQueries = []) {
  const a = analyze(query);
  const out = [];
  const add = q => { q = q.trim().replace(/\s+/g, " "); if (q && !out.some(x => x.toLowerCase() === q.toLowerCase())) out.push(q); };
  add(a.raw.length <= 60 && a.raw.split(/\s+/).length <= 5 ? a.raw : a.keywords);   // long sentences → keywords first
  aiQueries.forEach(add);
  add(a.keywords);
  // Synonym swap: replace each grouped concept with its group's canonical term (or 2nd term if already canonical).
  const swapped = a.concepts.map(c => {
    if (!c.groups.length) return c.label;
    const g = GROUPS[c.groups[0]];
    const alnum = t => stems(t).join("").replace(/[^a-z0-9]/g, "");
    const cur = alnum(c.label);
    if (/\d/.test(c.label) && alnum(g[0]) === cur) return c.label;   // already-canonical model numbers stay put
    const canon = g.find(t => alnum(t) !== cur) || c.label;
    return canon;
  }).join(" ");
  add(swapped);
  return out.slice(0, max);
}

// ───────── relevance scoring ─────────
function matchConcept(titleStems, titleJoined, alts) {
  let best = 0;
  for (const alt of alts) {
    if (alt.includes(" ")) {
      if ((" " + titleJoined + " ").includes(" " + alt + " ")) return 1;
      const parts = alt.split(" ");
      if (parts.every(p => titleStems.includes(p))) best = Math.max(best, 0.85);
      continue;
    }
    for (const w of titleStems) {
      if (w === alt) return 1;
      if (alt.length >= 3 && w.startsWith(alt)) best = Math.max(best, 0.75);           // "enclos" ~ "enclosure"
      else if (w.length >= 3 && alt.startsWith(w) && w.length >= alt.length - 2) best = Math.max(best, 0.7);
      else if (alt.length >= 5 && editDistance1(w, alt)) best = Math.max(best, 0.6);     // typo tolerance
    }
    if (best < 0.5 && alt.length >= 4 && titleJoined.replace(/ /g, "").includes(alt)) best = Math.max(best, 0.5); // "pi5case"
  }
  return best;
}

// Returns 0..~1.2. Concepts with digits (model numbers, sizes) weigh more — "pi 5" vs "pi 4" matters.
export function score(analysis, item, rank = 0) {
  const ts = stems(item.title || "");
  const joined = ts.join(" ");
  let got = 0, total = 0;
  for (const c of analysis.concepts) {
    const w = /\d/.test(c.label) ? 1.6 : 1;
    total += w;
    got += w * matchConcept(ts, joined, c.alts);
  }
  const rel = total ? got / total : 0;
  const pop = Math.log10(1 + (item.downloads || 0) + 3 * (item.likes || 0)) / 6;       // 0..~1
  const site = Math.max(0, 1 - rank / 40);                                              // trust each site's own ranking a bit
  return rel + 0.08 * pop + 0.07 * site;
}

// ───────── optional AI rewrite (Anthropic API, user-supplied key) ─────────
const aiCache = new Map();
export async function aiRewrite(query, apiKey, { model = "claude-haiku-5-5", timeoutMs = 8000 } = {}) {
  if (!apiKey) return null;
  const k = query.trim().toLowerCase();
  if (aiCache.has(k)) return aiCache.get(k);
  const prompt = `You turn a person's description of a 3D-printable part or CAD model into searches for model sites (Printables, Thingiverse, MakerWorld, GrabCAD).
Description: ${JSON.stringify(query)}
Reply with JSON only, no prose:
{"queries": [up to 3 short keyword searches, 2-5 words each, most likely first, using the words model titles actually use],
 "synonyms": [arrays of interchangeable words/phrases for the key concepts, e.g. ["case","enclosure","housing"]]}`;
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const r = await fetch("https://api.anthropic.com/v1/messages", {
      method: "POST", signal: ctl.signal, credentials: "omit",
      headers: {
        "content-type": "application/json", "x-api-key": apiKey, "anthropic-version": "2023-06-01",
        "anthropic-dangerous-direct-browser-access": "true",
      },
      body: JSON.stringify({ model, max_tokens: 300, messages: [{ role: "user", content: prompt }] }),
    });
    if (!r.ok) throw new Error(`Anthropic API HTTP ${r.status}`);
    const d = await r.json();
    const text = (d.content || []).map(b => b.text || "").join("");
    const j = JSON.parse(text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1));
    const res = {
      queries: (j.queries || []).filter(q => typeof q === "string").slice(0, 3),
      synonyms: (j.synonyms || []).filter(Array.isArray).map(g => g.filter(x => typeof x === "string")),
    };
    aiCache.set(k, res);
    return res;
  } finally { clearTimeout(t); }
}
