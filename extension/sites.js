// Site backends. Each: search(q, page, cfg) -> [result]; optional detail(id, cfg) -> {images, files};
// optional file(modelId, fileId, cfg) -> ArrayBuffer.
// Most sites have no official public search API — these use the endpoints their own pages use,
// which can change. Every backend is isolated; one breaking doesn't affect the others.

export const PAGE_SIZE = 24;
export class NeedsConfig extends Error {}

const enc = encodeURIComponent;

async function req(url, opts = {}) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 20000);
  try {
    const r = await fetch(url, { credentials: "include", signal: ctl.signal, ...opts });
    if (!r.ok) throw new Error(`HTTP ${r.status}${r.status === 401 || r.status === 403 ? " (blocked or bad credentials)" : ""}`);
    return r;
  } catch (e) {
    if (e.name === "AbortError") throw new Error("timed out");
    throw e;
  } finally { clearTimeout(t); }
}
async function getText(url, opts) { return (await req(url, opts)).text(); }
async function getJSON(url, opts) {
  const t = await getText(url, opts);
  try { return JSON.parse(t); }
  catch { throw new Error("expected JSON, got: " + t.slice(0, 160).replace(/\s+/g, " ")); }
}
async function gql(url, query, variables, headers = {}) {
  const d = await getJSON(url, {
    method: "POST", headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify({ query, variables }),
  });
  const data = d.data || {};
  if (d.errors && !Object.values(data).some(v => v != null))
    throw new Error("GraphQL: " + (d.errors[0]?.message || JSON.stringify(d.errors[0])));
  return data;
}
function nextData(html) {
  const m = html.match(/<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)<\/script>/);
  return m ? JSON.parse(m[1]) : null;
}
const absUrl = (v, base) => typeof v === "string" && v ? (v.startsWith("http") ? v : new URL(v, base).href) : null;

// ───────── generic harvesting from unknown JSON shapes ─────────
const TITLE_KEYS = ["title", "name", "modelTitle", "modelName", "design_name"];
const IMG_KEYS = ["cover", "coverUrl", "thumbnail", "thumbnailUrl", "thumbnail_url", "preview_image", "previewImage",
  "previewUrl", "illustrationImageUrl", "image", "imageUrl", "image_url", "featuredImage", "images", "media",
  "previews", "pictures"];
const AUTHOR_KEYS = ["designCreator", "creator", "author", "designer", "owner", "user"];
const AUTHOR_NAME_KEYS = ["name", "nick", "username", "publicUsername", "displayName", "handle", "login"];
const LIKE_KEYS = ["likeCount", "likesCount", "like_count", "likes_count", "likes", "collectionCount"];
const DL_KEYS = ["downloadCount", "downloadsCount", "download_count", "downloads_count", "downloads"];
const ID_KEYS = ["id", "modelId", "designId", "identifier", "uuid"];

const empty = v => v == null || v === "" || (Array.isArray(v) && !v.length) ||
  (typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length);
function first(d, keys) { for (const k of keys) if (!empty(d[k])) return d[k]; return null; }
function asImg(v, depth = 0) {
  if (depth > 4 || v == null) return null;
  if (typeof v === "string") {
    if (v.startsWith("//")) return "https:" + v;
    if (v.startsWith("http") && !/\.(stl|3mf|obj|step|zip)$/i.test(v)) return v;
    return null;
  }
  if (Array.isArray(v)) return v.length ? asImg(v[0], depth + 1) : null;
  if (typeof v === "object") {
    for (const k of ["url", "src", "large", "medium", "original", "thumbnail", "small", "href", "path"]) {
      const r = asImg(v[k], depth + 1); if (r) return r;
    }
  }
  return null;
}
function imgOf(d) { for (const k of IMG_KEYS) { const r = asImg(d[k]); if (r) return r; } return null; }
function authorOf(d) {
  for (const k of ["ownerUsername", "username", "creatorName", "authorName", "designerName"])
    if (typeof d[k] === "string") return d[k];
  const a = first(d, AUTHOR_KEYS);
  if (a && typeof a === "object") { const n = first(a, AUTHOR_NAME_KEYS); return typeof n === "string" ? n : null; }
  return typeof a === "string" ? a : null;
}
const num = v => typeof v === "number" ? Math.trunc(v) : (typeof v === "string" && /^\d+$/.test(v) ? +v : null);

function findItemList(obj, maxNodes = 200000) {
  let best = [], bestScore = 0, seen = 0;
  const stack = [obj];
  while (stack.length && seen++ < maxNodes) {
    const o = stack.pop();
    if (Array.isArray(o)) {
      const dicts = o.filter(x => x && typeof x === "object" && !Array.isArray(x));
      if (dicts.length >= 2 && dicts.length >= 0.8 * o.length) {
        const score = dicts.filter(x => typeof first(x, TITLE_KEYS) === "string" && imgOf(x)).length;
        if (score >= Math.floor(dicts.length / 2) && score > bestScore) { best = dicts; bestScore = score; }
      }
      stack.push(...o);
    } else if (o && typeof o === "object") stack.push(...Object.values(o));
  }
  return best;
}
function harvest(obj, site, urlFn) {
  const out = [];
  for (const d of findItemList(obj)) {
    const title = first(d, TITLE_KEYS), thumb = imgOf(d), url = urlFn(d);
    if (typeof title !== "string" || !thumb || !url) continue;
    out.push({ site, id: String(first(d, ID_KEYS) ?? url), title: title.trim(), url, thumb,
      author: authorOf(d), likes: num(first(d, LIKE_KEYS)), downloads: num(first(d, DL_KEYS)) });
  }
  return out;
}

// ───────── Printables ─────────
const P_GQL = "https://api.printables.com/graphql/";
const P_MEDIA = "https://media.printables.com/";
const P_FULL = "id name slug likesCount downloadCount image { filePath } user { publicUsername }";
const P_MIN = "id name slug image { filePath } user { publicUsername }";
const P_QUERIES = [
  `query S($q: String!, $limit: Int, $offset: Int) { result: searchPrints2(query: $q, limit: $limit, offset: $offset) { items { ${P_FULL} } } }`,
  `query S($q: String!, $limit: Int, $offset: Int) { result: searchPrints2(query: $q, limit: $limit, offset: $offset) { items { ${P_MIN} } } }`,
  `query S($q: String!, $limit: Int, $offset: Int) { result: searchPrints(query: $q, limit: $limit, offset: $offset) { items { ${P_MIN} } } }`,
];
async function printablesSearch(q, page) {
  let last;
  for (const query of P_QUERIES) {
    try {
      const data = await gql(P_GQL, query, { q, limit: PAGE_SIZE, offset: page * PAGE_SIZE });
      const res = data.result;
      const items = Array.isArray(res) ? res : res?.items;
      if (!items) throw new Error("no items in response");
      return items.map(it => ({
        site: "printables", id: String(it.id), title: it.name || "",
        url: `https://www.printables.com/model/${it.id}-${it.slug || ""}`,
        thumb: it.image?.filePath ? P_MEDIA + it.image.filePath : null,
        author: it.user?.publicUsername, likes: it.likesCount ?? null, downloads: it.downloadCount ?? null,
        has_detail: true,
      }));
    } catch (e) { last = e; }
  }
  throw last;
}
async function printablesDetail(id) {
  const q = "query D($id: ID!) { print(id: $id) { id images { filePath } stls { id name fileSize } } }";
  const p = (await gql(P_GQL, q, { id })).print || {};
  return {
    images: (p.images || []).filter(i => i.filePath).map(i => P_MEDIA + i.filePath),
    files: (p.stls || []).map(s => ({ id: String(s.id), name: s.name || "model.stl", size: s.fileSize })),
  };
}
async function printablesFile(modelId, fileId) {
  const m = `mutation L($id: ID!, $printId: ID!) { getDownloadLink(id: $id, printId: $printId, fileType: stl, source: model_detail) { ok output { link } } }`;
  const d = (await gql(P_GQL, m, { id: fileId, printId: modelId })).getDownloadLink || {};
  const link = d.output?.link;
  if (!link) throw new Error("Printables didn't return a download link — try signing in to printables.com in this browser");
  return (await req(link)).arrayBuffer();
}

// ───────── Thingiverse ─────────
const TV = "https://api.thingiverse.com";
function tvHdr(cfg) {
  if (!cfg.thingiverse_token) throw new NeedsConfig("Thingiverse needs a free App Token — add it in ⚙ Settings.");
  return { Authorization: "Bearer " + cfg.thingiverse_token };
}
async function thingiverseSearch(q, page, cfg) {
  const data = await getJSON(`${TV}/search/${enc(q)}/?type=things&sort=relevant&per_page=${PAGE_SIZE}&page=${page + 1}`,
    { headers: tvHdr(cfg), credentials: "omit" });
  const hits = Array.isArray(data) ? data : data.hits || [];
  return hits.map(t => ({
    site: "thingiverse", id: String(t.id), title: t.name || "",
    url: t.public_url || `https://www.thingiverse.com/thing:${t.id}`,
    thumb: t.preview_image || t.thumbnail, author: t.creator?.name,
    likes: t.like_count ?? null, downloads: t.download_count ?? null, has_detail: true,
  }));
}
async function thingiverseDetail(id, cfg) {
  const h = { headers: tvHdr(cfg), credentials: "omit" };
  const [imgs, files] = await Promise.all([getJSON(`${TV}/things/${id}/images`, h), getJSON(`${TV}/things/${id}/files`, h)]);
  const images = (imgs || []).map(im => {
    const s = im.sizes || [];
    const pick = s.find(x => x.type === "display" && x.size === "large") || s.find(x => x.type === "display") || s[0];
    return pick?.url;
  }).filter(Boolean);
  return { images, files: (files || []).map(f => ({ id: String(f.id), name: f.name || "", size: f.size })) };
}
async function thingiverseFile(_m, fileId, cfg) {
  return (await req(`${TV}/files/${fileId}/download`, { headers: tvHdr(cfg), credentials: "omit" })).arrayBuffer();
}

// ───────── MakerWorld ─────────
const MW = "https://makerworld.com";
const mwUrl = d => { const i = first(d, ["id", "designId"]); return i ? `${MW}/en/models/${i}` : null; };
async function makerworldSearch(q, page) {
  const errs = [];
  try {
    const out = harvest(await getJSON(`${MW}/api/v1/search-service/select/design2?keyword=${enc(q)}&limit=${PAGE_SIZE}&offset=${page * PAGE_SIZE}`), "makerworld", mwUrl);
    if (out.length) return out;
    errs.push("api: empty");
  } catch (e) { errs.push("api: " + e.message); }
  try {
    const nd = nextData(await getText(`${MW}/en/search/models?keyword=${enc(q)}&page=${page + 1}`));
    const out = nd ? harvest(nd, "makerworld", mwUrl) : [];
    if (out.length) return out;
    errs.push("page: no embedded results found");
  } catch (e) { errs.push("page: " + e.message); }
  throw new Error(errs.join("; "));
}

// ───────── Thangs ─────────
const TH = "https://thangs.com";
const thUrl = d => {
  const u = first(d, ["modelUrl", "url", "publicUrl", "link"]);
  if (typeof u === "string" && u.includes("/")) return absUrl(u, TH);
  const i = first(d, ["modelId", "id"]); return i ? `${TH}/m/${i}` : null;
};
async function thangsSearch(q, page) {
  const errs = [];
  for (const v of ["v3", "v2"]) {
    try {
      const out = harvest(await getJSON(`${TH}/api/models/${v}/search-by-text?searchTerm=${enc(q)}&page=${page}&pageSize=${PAGE_SIZE}&scope=all`), "thangs", thUrl);
      if (out.length) return out;
      errs.push(`${v}: empty`);
    } catch (e) { errs.push(`${v}: ${e.message}`); }
  }
  try {
    const nd = nextData(await getText(`${TH}/search/${enc(q)}?scope=all&page=${page + 1}`));
    const out = nd ? harvest(nd, "thangs", thUrl) : [];
    if (out.length) return out;
    errs.push("page: no embedded results found");
  } catch (e) { errs.push("page: " + e.message); }
  throw new Error(errs.join("; "));
}

// ───────── GrabCAD ─────────
const GC = "https://grabcad.com";
const gcUrl = d => { const s = first(d, ["cached_slug", "slug"]); return s ? `${GC}/library/${s}` : absUrl(first(d, ["url", "public_url"]), GC); };
async function grabcadSearch(q, page) {
  const out = harvest(await getJSON(`${GC}/community/api/v1/models?page=${page + 1}&per_page=${PAGE_SIZE}&query=${enc(q)}&sort=most_downloaded`), "grabcad", gcUrl);
  if (!out.length) throw new Error("no results parsed from GrabCAD response");
  return out;
}

// ───────── Cults3D ─────────
async function cultsSearch(q, page, cfg) {
  if (!cfg.cults_username || !cfg.cults_api_key) throw new NeedsConfig("Cults3D needs your username + API key — add them in ⚙ Settings.");
  const query = `query S($q: String!, $limit: Int, $offset: Int) { creationsSearchBatch(query: $q, limit: $limit, offset: $offset) { results { identifier name(locale: EN) url(locale: EN) illustrationImageUrl creator { nick } } } }`;
  const data = await gql("https://cults3d.com/graphql", query, { q, limit: PAGE_SIZE, offset: page * PAGE_SIZE },
    { Authorization: "Basic " + btoa(`${cfg.cults_username}:${cfg.cults_api_key}`) });
  return (data.creationsSearchBatch?.results || []).map(r => ({
    site: "cults", id: r.identifier || r.url, title: r.name || "", url: r.url, thumb: r.illustrationImageUrl,
    author: r.creator?.nick, likes: null, downloads: null,
  }));
}

// ───────── MyMiniFactory ─────────
async function mmfSearch(q, page, cfg) {
  if (!cfg.mmf_api_key) throw new NeedsConfig("MyMiniFactory needs an API key — add it in ⚙ Settings.");
  const data = await getJSON(`https://www.myminifactory.com/api/v2/search?q=${enc(q)}&per_page=${PAGE_SIZE}&page=${page + 1}&key=${enc(cfg.mmf_api_key)}`);
  return harvest(data, "mmf", d => absUrl(first(d, ["url"]), "https://www.myminifactory.com")
    || (d.id ? `https://www.myminifactory.com/object/${d.id}` : null));
}

// ───────── registry ─────────
export const SITES = [
  { key: "printables", name: "Printables", color: "#fa6831", search: printablesSearch, detail: printablesDetail, file: printablesFile,
    web: "https://www.printables.com/search/models?q={q}" },
  { key: "makerworld", name: "MakerWorld", color: "#00ae42", search: makerworldSearch,
    web: "https://makerworld.com/en/search/models?keyword={q}" },
  { key: "thingiverse", name: "Thingiverse", color: "#248bfb", search: thingiverseSearch, detail: thingiverseDetail, file: thingiverseFile,
    needs: ["thingiverse_token"], web: "https://www.thingiverse.com/search?q={q}&type=things" },
  { key: "thangs", name: "Thangs", color: "#a855f7", search: thangsSearch, web: "https://thangs.com/search/{q}?scope=all" },
  { key: "grabcad", name: "GrabCAD", color: "#64748b", search: grabcadSearch, web: "https://grabcad.com/library?query={q}" },
  { key: "cults", name: "Cults3D", color: "#e11d74", search: cultsSearch, needs: ["cults_username", "cults_api_key"],
    web: "https://cults3d.com/en/search?q={q}" },
  { key: "mmf", name: "MyMiniFactory", color: "#0ea5b7", search: mmfSearch, needs: ["mmf_api_key"],
    web: "https://www.myminifactory.com/search/?query={q}" },
];
export const EXTRA = [
  { name: "Yeggi", web: "https://www.yeggi.com/q/{q}/" },
  { name: "STLFinder", web: "https://www.stlfinder.com/3dmodels/{q}/" },
  { name: "McMaster-Carr CAD", web: "https://www.mcmaster.com/{q}" },
  { name: "TraceParts", web: "https://www.traceparts.com/en/search?Keywords={q}" },
];

export async function runSearch(site, q, page, cfg) {
  const web = site.web.replace("{q}", enc(q));
  try {
    const results = (await site.search(q, page, cfg)).filter(r => r.url)
      .map(r => ({ has_detail: false, ...r, thumb: r.thumb?.startsWith("//") ? "https:" + r.thumb : r.thumb }));
    return { results, web, more: results.length >= PAGE_SIZE / 2 };
  } catch (e) {
    return { results: [], web, error: e instanceof NeedsConfig ? e.message : (e.message || String(e)), needs_config: e instanceof NeedsConfig };
  }
}
