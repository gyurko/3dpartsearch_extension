#!/usr/bin/env python3
"""
PartSearch — search many 3D-model sites at once, with thumbnail, gallery and 3D previews.

Usage:
    python3 partsearch.py            # starts on http://127.0.0.1:8765 and opens your browser
    PARTSEARCH_PORT=9000 python3 partsearch.py

No third-party packages required (Python 3.8+). The browser UI loads three.js from a CDN
for the 3D viewer.

Sites:
    Printables, MakerWorld, Thangs, GrabCAD   – no key needed (unofficial endpoints)
    Thingiverse                               – free App Token  (thingiverse.com/apps/create)
    Cults3D                                   – username + API key (cults3d.com/en/api/keys)
    MyMiniFactory                             – API key (myminifactory.com/settings/developer)
Keys are entered in the UI (⚙ Settings) and stored in partsearch_config.json next to this file.

Most of these sites have no official public search API; the unofficial endpoints used here can
change without notice. Every backend is isolated: if one breaks, the others still work, and the
UI shows that site's error plus a link to run the search on the site itself.
"""
import gzip
import json
import os
import re
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PORT = int(os.environ.get("PARTSEARCH_PORT", "8765"))
HOST = "127.0.0.1"
CONFIG_PATH = Path(__file__).resolve().with_name("partsearch_config.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TIMEOUT = 15
PAGE_SIZE = 24
MAX_IMG = 15 * 1024 * 1024
MAX_MODEL = 200 * 1024 * 1024
DEBUG = bool(os.environ.get("PARTSEARCH_DEBUG"))

_cfg_lock = threading.Lock()


# ───────────────────────────── config ─────────────────────────────
def load_config():
    try:
        return json.loads(CONFIG_PATH.read_text())
    except Exception:
        return {}


def save_config(cfg):
    with _cfg_lock:
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except Exception:
            pass


# ───────────────────────────── HTTP helpers ─────────────────────────────
class NeedsConfig(Exception):
    pass


def http(url, data=None, headers=None, method=None, raw=False, limit=None):
    h = {
        "User-Agent": UA,
        "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip",
    }
    if headers:
        h.update(headers)
    if isinstance(data, (dict, list)):
        data = json.dumps(data).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        body = r.read(limit + 1) if limit else r.read()
        if limit and len(body) > limit:
            raise RuntimeError("response too large")
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        ctype = r.headers.get("Content-Type", "")
    if raw:
        return body, ctype
    return body.decode("utf-8", "replace")


def get_json(url, **kw):
    text = http(url, **kw)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        snippet = re.sub(r"\s+", " ", text[:160])
        raise RuntimeError(f"expected JSON, got: {snippet}")


def gql(url, query, variables, headers=None):
    resp = get_json(url, data={"query": query, "variables": variables}, headers=headers)
    data = resp.get("data") or {}
    if resp.get("errors") and not any(v is not None for v in data.values()):
        raise RuntimeError("GraphQL: " + str(resp["errors"][0].get("message", resp["errors"][0])))
    return data


def next_data(page_html):
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_html, re.S)
    return json.loads(m.group(1)) if m else None


# ───────────────────── generic result harvesting ─────────────────────
TITLE_KEYS = ("title", "name", "modelTitle", "modelName", "design_name")
IMG_KEYS = ("cover", "coverUrl", "thumbnail", "thumbnailUrl", "thumbnail_url", "preview_image",
            "previewImage", "previewUrl", "illustrationImageUrl", "image", "imageUrl", "image_url",
            "featuredImage", "images", "media", "previews", "pictures")
AUTHOR_KEYS = ("designCreator", "creator", "author", "designer", "owner", "user")
AUTHOR_NAME_KEYS = ("name", "nick", "username", "publicUsername", "displayName", "handle", "login")
LIKE_KEYS = ("likeCount", "likesCount", "like_count", "likes_count", "likes", "collectionCount")
DL_KEYS = ("downloadCount", "downloadsCount", "download_count", "downloads_count", "downloads")
ID_KEYS = ("id", "modelId", "designId", "identifier", "uuid")


def first(d, keys):
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def as_img(v, depth=0):
    if depth > 4 or v is None:
        return None
    if isinstance(v, str):
        if v.startswith("//"):
            return "https:" + v
        if v.startswith("http") and not v.lower().endswith((".stl", ".3mf", ".obj", ".step", ".zip")):
            return v
        return None
    if isinstance(v, dict):
        for k in ("url", "src", "large", "medium", "original", "thumbnail", "small", "href", "path"):
            r = as_img(v.get(k), depth + 1)
            if r:
                return r
        return None
    if isinstance(v, list) and v:
        return as_img(v[0], depth + 1)
    return None


def img_of(d):
    for k in IMG_KEYS:
        r = as_img(d.get(k))
        if r:
            return r
    return None


def author_of(d):
    for k in ("ownerUsername", "username", "creatorName", "authorName", "designerName"):
        if isinstance(d.get(k), str):
            return d[k]
    a = first(d, AUTHOR_KEYS)
    if isinstance(a, dict):
        n = first(a, AUTHOR_NAME_KEYS)
        return n if isinstance(n, str) else None
    return a if isinstance(a, str) else None


def num(v):
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str) and v.isdigit():
        return int(v)
    return None


def find_item_list(obj, max_nodes=200000):
    """Find the list of dicts that most looks like a page of model results."""
    best, best_score = [], 0
    stack, seen = [obj], 0
    while stack and seen < max_nodes:
        o = stack.pop()
        seen += 1
        if isinstance(o, list):
            dicts = [x for x in o if isinstance(x, dict)]
            if len(dicts) >= 2 and len(dicts) >= 0.8 * len(o):
                score = sum(1 for x in dicts if isinstance(first(x, TITLE_KEYS), str) and img_of(x))
                if score >= len(dicts) // 2 and score > best_score:
                    best, best_score = dicts, score
            stack.extend(o)
        elif isinstance(o, dict):
            stack.extend(o.values())
    return best


def harvest(obj, site, url_fn):
    out = []
    for d in find_item_list(obj):
        title = first(d, TITLE_KEYS)
        thumb = img_of(d)
        if not isinstance(title, str) or not thumb:
            continue
        url = url_fn(d)
        if not url:
            continue
        out.append({
            "site": site,
            "id": str(first(d, ID_KEYS) or url),
            "title": title.strip(),
            "url": url,
            "thumb": thumb,
            "author": author_of(d),
            "likes": num(first(d, LIKE_KEYS)),
            "downloads": num(first(d, DL_KEYS)),
        })
    return out


def abs_url(v, base):
    if not isinstance(v, str) or not v:
        return None
    return v if v.startswith("http") else urllib.parse.urljoin(base, v)


# ───────────────────────────── backends ─────────────────────────────
# Each backend: search(q, page, cfg) -> list[result]; optional detail(id, cfg) -> {images, files}
# and optional file(model_id, file_id, cfg) -> (bytes, filename).

# Printables ------------------------------------------------------------
PRINTABLES_GQL = "https://api.printables.com/graphql/"
PRINTABLES_HDR = {"Origin": "https://www.printables.com", "Referer": "https://www.printables.com/"}
PRINTABLES_MEDIA = "https://media.printables.com/"
_P_FIELDS_FULL = "id name slug likesCount downloadCount image { filePath } user { publicUsername }"
_P_FIELDS_MIN = "id name slug image { filePath } user { publicUsername }"
PRINTABLES_QUERIES = [
    "query S($q: String!, $limit: Int, $offset: Int) { result: searchPrints2(query: $q, limit: $limit, offset: $offset) { items { %s } } }" % _P_FIELDS_FULL,
    "query S($q: String!, $limit: Int, $offset: Int) { result: searchPrints2(query: $q, limit: $limit, offset: $offset) { items { %s } } }" % _P_FIELDS_MIN,
    "query S($q: String!, $limit: Int, $offset: Int) { result: searchPrints(query: $q, limit: $limit, offset: $offset) { items { %s } } }" % _P_FIELDS_MIN,
]


def printables_search(q, page, cfg):
    last_err = None
    for query in PRINTABLES_QUERIES:
        try:
            data = gql(PRINTABLES_GQL, query, {"q": q, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE},
                       PRINTABLES_HDR)
            res = data.get("result")
            items = res.get("items") if isinstance(res, dict) else res
            if items is None:
                raise RuntimeError("no items in response")
            out = []
            for it in items:
                fp = (it.get("image") or {}).get("filePath")
                out.append({
                    "site": "printables", "id": str(it["id"]), "title": it.get("name", ""),
                    "url": f"https://www.printables.com/model/{it['id']}-{it.get('slug', '')}",
                    "thumb": PRINTABLES_MEDIA + fp if fp else None,
                    "author": (it.get("user") or {}).get("publicUsername"),
                    "likes": it.get("likesCount"), "downloads": it.get("downloadCount"),
                    "has_detail": True,
                })
            return out
        except Exception as e:  # try next query shape
            last_err = e
    raise last_err


def printables_detail(model_id, cfg):
    q = "query D($id: ID!) { print(id: $id) { id images { filePath } stls { id name fileSize } } }"
    p = gql(PRINTABLES_GQL, q, {"id": model_id}, PRINTABLES_HDR).get("print") or {}
    images = [PRINTABLES_MEDIA + i["filePath"] for i in p.get("images") or [] if i.get("filePath")]
    files = [{"id": str(s["id"]), "name": s.get("name", "model.stl"), "size": s.get("fileSize")}
             for s in p.get("stls") or []]
    return {"images": images, "files": files}


def printables_file(model_id, file_id, cfg):
    m = ("mutation L($id: ID!, $printId: ID!) { getDownloadLink(id: $id, printId: $printId, "
         "fileType: stl, source: model_detail) { ok output { link } } }")
    d = gql(PRINTABLES_GQL, m, {"id": file_id, "printId": model_id}, PRINTABLES_HDR).get("getDownloadLink") or {}
    link = (d.get("output") or {}).get("link")
    if not link:
        raise RuntimeError("Printables did not return a download link (it may require sign-in)")
    body, _ = http(link, raw=True, limit=MAX_MODEL)
    return body


# Thingiverse -----------------------------------------------------------
TV_API = "https://api.thingiverse.com"


def _tv_hdr(cfg):
    tok = cfg.get("thingiverse_token")
    if not tok:
        raise NeedsConfig("Thingiverse needs a free App Token — add it in ⚙ Settings.")
    return {"Authorization": f"Bearer {tok}"}


def thingiverse_search(q, page, cfg):
    hdr = _tv_hdr(cfg)
    url = (f"{TV_API}/search/{urllib.parse.quote(q)}/?type=things&sort=relevant"
           f"&per_page={PAGE_SIZE}&page={page + 1}")
    data = get_json(url, headers=hdr)
    hits = data.get("hits", data) if isinstance(data, dict) else data
    out = []
    for t in hits or []:
        out.append({
            "site": "thingiverse", "id": str(t["id"]), "title": t.get("name", ""),
            "url": t.get("public_url") or f"https://www.thingiverse.com/thing:{t['id']}",
            "thumb": t.get("preview_image") or t.get("thumbnail"),
            "author": (t.get("creator") or {}).get("name"),
            "likes": t.get("like_count"), "downloads": t.get("download_count"),
            "has_detail": True,
        })
    return out


def thingiverse_detail(model_id, cfg):
    hdr = _tv_hdr(cfg)
    images = []
    for im in get_json(f"{TV_API}/things/{model_id}/images", headers=hdr) or []:
        sizes = im.get("sizes") or []
        pick = (next((s for s in sizes if s.get("type") == "display" and s.get("size") == "large"), None)
                or next((s for s in sizes if s.get("type") == "display"), None)
                or (sizes[0] if sizes else None))
        if pick and pick.get("url"):
            images.append(pick["url"])
    files = [{"id": str(f["id"]), "name": f.get("name", ""), "size": f.get("size")}
             for f in get_json(f"{TV_API}/things/{model_id}/files", headers=hdr) or []]
    return {"images": images, "files": files}


def thingiverse_file(model_id, file_id, cfg):
    body, _ = http(f"{TV_API}/files/{file_id}/download", headers=_tv_hdr(cfg), raw=True, limit=MAX_MODEL)
    return body


# MakerWorld ------------------------------------------------------------
MW_BASE = "https://makerworld.com"


def _mw_url(d):
    i = first(d, ("id", "designId"))
    return f"{MW_BASE}/en/models/{i}" if i else None


def makerworld_search(q, page, cfg):
    hdr = {"Referer": f"{MW_BASE}/en/search/models", "Origin": MW_BASE}
    errs = []
    api = (f"{MW_BASE}/api/v1/search-service/select/design2?keyword={urllib.parse.quote(q)}"
           f"&limit={PAGE_SIZE}&offset={page * PAGE_SIZE}")
    try:
        out = harvest(get_json(api, headers=hdr), "makerworld", _mw_url)
        if out:
            return out
    except Exception as e:
        errs.append(f"api: {e}")
    try:
        page_url = f"{MW_BASE}/en/search/models?keyword={urllib.parse.quote(q)}&page={page + 1}"
        nd = next_data(http(page_url, headers={"Accept": "text/html"}))
        if nd:
            out = harvest(nd, "makerworld", _mw_url)
            if out:
                return out
        errs.append("page: no embedded results found")
    except Exception as e:
        errs.append(f"page: {e}")
    raise RuntimeError("; ".join(errs))


# Thangs ----------------------------------------------------------------
TH_BASE = "https://thangs.com"


def _th_url(d):
    u = first(d, ("modelUrl", "url", "publicUrl", "link"))
    if isinstance(u, str) and ("/" in u):
        return abs_url(u, TH_BASE)
    i = first(d, ("modelId", "id"))
    return f"{TH_BASE}/m/{i}" if i else None


def thangs_search(q, page, cfg):
    errs = []
    for api in (
        f"{TH_BASE}/api/models/v3/search-by-text?searchTerm={urllib.parse.quote(q)}&page={page}&pageSize={PAGE_SIZE}&scope=all",
        f"{TH_BASE}/api/models/v2/search-by-text?searchTerm={urllib.parse.quote(q)}&page={page}&pageSize={PAGE_SIZE}&scope=all",
    ):
        try:
            out = harvest(get_json(api, headers={"Referer": TH_BASE + "/"}), "thangs", _th_url)
            if out:
                return out
            errs.append("api: empty")
        except Exception as e:
            errs.append(f"api: {e}")
    try:
        nd = next_data(http(f"{TH_BASE}/search/{urllib.parse.quote(q)}?scope=all&page={page + 1}",
                            headers={"Accept": "text/html"}))
        if nd:
            out = harvest(nd, "thangs", _th_url)
            if out:
                return out
        errs.append("page: no embedded results found")
    except Exception as e:
        errs.append(f"page: {e}")
    raise RuntimeError("; ".join(errs))


# GrabCAD ---------------------------------------------------------------
GC_BASE = "https://grabcad.com"


def _gc_url(d):
    s = first(d, ("cached_slug", "slug"))
    if s:
        return f"{GC_BASE}/library/{s}"
    return abs_url(first(d, ("url", "public_url")), GC_BASE)


def grabcad_search(q, page, cfg):
    api = (f"{GC_BASE}/community/api/v1/models?page={page + 1}&per_page={PAGE_SIZE}"
           f"&query={urllib.parse.quote(q)}&sort=most_downloaded")
    out = harvest(get_json(api, headers={"Referer": f"{GC_BASE}/library"}), "grabcad", _gc_url)
    if not out:
        raise RuntimeError("no results parsed from GrabCAD response")
    return out


# Cults3D ---------------------------------------------------------------
CULTS_GQL = "https://cults3d.com/graphql"


def cults_search(q, page, cfg):
    user, key = cfg.get("cults_username"), cfg.get("cults_api_key")
    if not (user and key):
        raise NeedsConfig("Cults3D needs your username + API key — add them in ⚙ Settings.")
    import base64
    auth = base64.b64encode(f"{user}:{key}".encode()).decode()
    query = ("query S($q: String!, $limit: Int, $offset: Int) { creationsSearchBatch(query: $q, "
             "limit: $limit, offset: $offset) { results { identifier name(locale: EN) url(locale: EN) "
             "illustrationImageUrl creator { nick } } } }")
    data = gql(CULTS_GQL, query, {"q": q, "limit": PAGE_SIZE, "offset": page * PAGE_SIZE},
               {"Authorization": f"Basic {auth}"})
    res = (data.get("creationsSearchBatch") or {}).get("results") or []
    return [{
        "site": "cults", "id": r.get("identifier") or r.get("url"), "title": r.get("name", ""),
        "url": r.get("url"), "thumb": r.get("illustrationImageUrl"),
        "author": (r.get("creator") or {}).get("nick"), "likes": None, "downloads": None,
    } for r in res]


# MyMiniFactory ---------------------------------------------------------
def mmf_search(q, page, cfg):
    key = cfg.get("mmf_api_key")
    if not key:
        raise NeedsConfig("MyMiniFactory needs an API key — add it in ⚙ Settings.")
    api = (f"https://www.myminifactory.com/api/v2/search?q={urllib.parse.quote(q)}"
           f"&per_page={PAGE_SIZE}&page={page + 1}&key={urllib.parse.quote(key)}")
    return harvest(get_json(api), "mmf",
                   lambda d: abs_url(first(d, ("url",)), "https://www.myminifactory.com")
                   or (f"https://www.myminifactory.com/object/{d['id']}" if d.get("id") else None))


# Registry ------------------------------------------------------------
SITES = {
    "printables":  {"name": "Printables",    "color": "#fa6831", "search": printables_search,
                    "detail": printables_detail, "file": printables_file,
                    "web": "https://www.printables.com/search/models?q={q}"},
    "makerworld":  {"name": "MakerWorld",    "color": "#00ae42", "search": makerworld_search,
                    "web": "https://makerworld.com/en/search/models?keyword={q}"},
    "thingiverse": {"name": "Thingiverse",   "color": "#248bfb", "search": thingiverse_search,
                    "detail": thingiverse_detail, "file": thingiverse_file, "needs": ["thingiverse_token"],
                    "web": "https://www.thingiverse.com/search?q={q}&type=things"},
    "thangs":      {"name": "Thangs",        "color": "#a855f7", "search": thangs_search,
                    "web": "https://thangs.com/search/{q}?scope=all"},
    "grabcad":     {"name": "GrabCAD",       "color": "#64748b", "search": grabcad_search,
                    "web": "https://grabcad.com/library?query={q}"},
    "cults":       {"name": "Cults3D",       "color": "#e11d74", "search": cults_search,
                    "needs": ["cults_username", "cults_api_key"],
                    "web": "https://cults3d.com/en/search?q={q}"},
    "mmf":         {"name": "MyMiniFactory", "color": "#0ea5b7", "search": mmf_search,
                    "needs": ["mmf_api_key"],
                    "web": "https://www.myminifactory.com/search/?query={q}"},
}
EXTRA_LINKS = [
    ("Yeggi", "https://www.yeggi.com/q/{q}/"),
    ("STLFinder", "https://www.stlfinder.com/3dmodels/{q}/"),
    ("McMaster-Carr CAD", "https://www.mcmaster.com/{q}"),
    ("TraceParts", "https://www.traceparts.com/en/search?Keywords={q}"),
]
CONFIG_KEYS = ["thingiverse_token", "cults_username", "cults_api_key", "mmf_api_key"]


def sites_payload():
    cfg = load_config()
    return {
        "sites": [{"key": k, "name": s["name"], "color": s["color"], "web": s["web"],
                   "configured": all(cfg.get(n) for n in s.get("needs", [])),
                   "has_detail": "detail" in s}
                  for k, s in SITES.items()],
        "extra": [{"name": n, "web": u} for n, u in EXTRA_LINKS],
    }


# ───────────────────────────── HTTP server ─────────────────────────────
class Handler(BaseHTTPRequestHandler):
    server_version = "PartSearch/1.0"

    def log_message(self, fmt, *args):
        if DEBUG:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        u = urllib.parse.urlparse(self.path)
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self._send(200, UI_HTML, "text/html; charset=utf-8")
            if u.path == "/api/sites":
                return self._send(200, sites_payload())
            if u.path == "/api/config":
                cfg = load_config()
                return self._send(200, {**{k: bool(cfg.get(k)) for k in CONFIG_KEYS},
                                        "cults_username_value": cfg.get("cults_username", "")})
            if u.path == "/api/search":
                return self._search(qs)
            if u.path == "/api/detail":
                return self._detail(qs)
            if u.path == "/api/file":
                return self._file(qs)
            if u.path == "/img":
                return self._img(qs)
            return self._send(404, {"error": "not found"})
        except BrokenPipeError:
            pass

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        if self.path != "/api/config":
            return self._send(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            incoming = json.loads(self.rfile.read(min(n, 65536)) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "bad json"})
        cfg = load_config()
        for k in CONFIG_KEYS:
            v = str(incoming.get(k, "")).strip()
            if v:
                cfg[k] = v
        save_config(cfg)
        return self._send(200, {"ok": True})

    def _search(self, qs):
        key, q = qs.get("site"), (qs.get("q") or "").strip()
        page = max(0, int(qs.get("page", "0") or 0))
        site = SITES.get(key)
        if not site or not q:
            return self._send(400, {"error": "missing site or q"})
        web = site["web"].format(q=urllib.parse.quote(q))
        try:
            results = site["search"](q, page, load_config())
            for r in results:
                r.setdefault("has_detail", False)
                if r.get("thumb", "") and r["thumb"].startswith("//"):
                    r["thumb"] = "https:" + r["thumb"]
            results = [r for r in results if r.get("url")]
            return self._send(200, {"results": results, "web": web,
                                    "more": len(results) >= PAGE_SIZE // 2})
        except NeedsConfig as e:
            return self._send(200, {"error": str(e), "needs_config": True, "web": web, "results": []})
        except urllib.error.HTTPError as e:
            msg = f"HTTP {e.code} from {site['name']}"
            if e.code in (401, 403):
                msg += " (blocked or bad credentials)"
            return self._send(200, {"error": msg, "web": web, "results": []})
        except Exception as e:
            return self._send(200, {"error": f"{type(e).__name__}: {e}", "web": web, "results": []})

    def _detail(self, qs):
        site = SITES.get(qs.get("site"))
        if not site or "detail" not in site:
            return self._send(200, {"images": [], "files": []})
        try:
            return self._send(200, site["detail"](qs.get("id", ""), load_config()))
        except Exception as e:
            return self._send(200, {"images": [], "files": [], "error": f"{type(e).__name__}: {e}"})

    def _file(self, qs):
        site = SITES.get(qs.get("site"))
        if not site or "file" not in site:
            return self._send(400, {"error": "3D preview not supported for this site"})
        try:
            body = site["file"](qs.get("model", ""), qs.get("file", ""), load_config())
            return self._send(200, body, "application/octet-stream")
        except Exception as e:
            return self._send(502, {"error": f"{type(e).__name__}: {e}"})

    def _img(self, qs):
        url = qs.get("u", "")
        p = urllib.parse.urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return self._send(400, {"error": "bad url"})
        referer = qs.get("r") or f"{p.scheme}://{p.hostname}/"
        try:
            body, ctype = http(url, raw=True, limit=MAX_IMG,
                               headers={"Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
                                        "Referer": referer})
            if not ctype.startswith("image/"):
                return self._send(415, {"error": "not an image"})
            return self._send(200, body, ctype, {"Cache-Control": "max-age=86400"})
        except Exception as e:
            return self._send(502, {"error": str(e)})


def main():
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"PartSearch running at {url}  (Ctrl+C to stop)")
    if not os.environ.get("PARTSEARCH_NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


# ───────────────────────────── UI ─────────────────────────────
UI_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PartSearch</title>
<style>
:root{--bg:#0f1115;--panel:#171a21;--panel2:#1f232c;--line:#2a2f3a;--text:#e6e8ec;--dim:#9aa3b2;--acc:#4f9cff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{position:sticky;top:0;z-index:5;background:rgba(15,17,21,.95);backdrop-filter:blur(6px);border-bottom:1px solid var(--line);padding:12px 18px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
h1{font-size:17px;margin:0 8px 0 0;letter-spacing:.3px}
h1 span{color:var(--acc)}
#q{flex:1;min-width:240px;padding:10px 12px;border-radius:8px;border:1px solid var(--line);background:var(--panel);color:var(--text);font-size:15px}
#q:focus{outline:2px solid var(--acc);border-color:transparent}
button{cursor:pointer;border:1px solid var(--line);background:var(--panel2);color:var(--text);border-radius:8px;padding:9px 14px;font:inherit}
button:hover{border-color:#3b4250}
button.primary{background:var(--acc);border-color:var(--acc);color:#fff;font-weight:600}
.chips{margin-top:10px;gap:6px}
.chip{display:inline-flex;align-items:center;gap:6px;padding:5px 10px;border-radius:999px;border:1px solid var(--line);background:var(--panel);font-size:12.5px;user-select:none;cursor:pointer}
.chip.off{opacity:.4}
.chip .dot{width:8px;height:8px;border-radius:50%}
.chip .st{color:var(--dim);font-variant-numeric:tabular-nums}
.chip .st.err{color:#ff7a7a}
.spin{width:10px;height:10px;border:2px solid var(--dim);border-top-color:transparent;border-radius:50%;animation:sp .8s linear infinite;display:inline-block}
@keyframes sp{to{transform:rotate(360deg)}}
.links{margin-top:8px;font-size:12px;color:var(--dim)}
.links a{color:var(--dim);margin-right:10px}
.links a:hover{color:var(--text)}
main{padding:18px}
#notes{margin-bottom:12px}
.note{background:#2a1d1d;border:1px solid #4a2a2a;color:#ffbcbc;border-radius:8px;padding:8px 12px;margin-bottom:6px;font-size:12.5px}
.note.cfg{background:#1d2433;border-color:#2b3a57;color:#bcd3ff}
.note a{color:inherit}
#grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden;cursor:pointer;display:flex;flex-direction:column;transition:transform .12s,border-color .12s}
.card:hover{transform:translateY(-2px);border-color:#3b4250}
.thumb{aspect-ratio:4/3;background:#0b0d10 center/cover no-repeat;position:relative}
.thumb img{width:100%;height:100%;object-fit:cover;display:block}
.badge{position:absolute;top:8px;left:8px;font-size:11px;font-weight:600;padding:2px 7px;border-radius:5px;color:#fff}
.meta{padding:9px 10px 10px}
.title{font-weight:600;font-size:13.5px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;min-height:2.8em}
.sub{color:var(--dim);font-size:12px;margin-top:4px;display:flex;justify-content:space-between;gap:6px}
.sub .au{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#more{display:none;margin:20px auto 0}
.empty{color:var(--dim);text-align:center;padding:60px 0}
/* modal */
#modal{position:fixed;inset:0;background:rgba(0,0,0,.7);display:none;z-index:20;align-items:center;justify-content:center;padding:20px}
#modal.open{display:flex}
.mbox{background:var(--panel);border:1px solid var(--line);border-radius:12px;width:min(1200px,100%);height:min(780px,100%);display:grid;grid-template-columns:1fr 340px;overflow:hidden}
.stage{position:relative;background:#0b0d10;display:flex;flex-direction:column;min-width:0}
.view{flex:1;position:relative;display:flex;align-items:center;justify-content:center;min-height:0}
.view img{max-width:100%;max-height:100%;object-fit:contain}
.view canvas{width:100%!important;height:100%!important;display:block}
.strip{display:flex;gap:6px;padding:8px;overflow-x:auto;background:#0d0f13;border-top:1px solid var(--line);min-height:72px}
.strip img{height:56px;border-radius:5px;cursor:pointer;opacity:.7;border:2px solid transparent}
.strip img.sel,.strip img:hover{opacity:1;border-color:var(--acc)}
.hud{position:absolute;left:10px;bottom:10px;background:rgba(0,0,0,.6);padding:6px 9px;border-radius:6px;font-size:12px;font-variant-numeric:tabular-nums;pointer-events:none}
.side{padding:16px;overflow-y:auto;display:flex;flex-direction:column;gap:12px;border-left:1px solid var(--line)}
.side h2{font-size:16px;margin:0}
.side .sub{font-size:12.5px}
.files{display:flex;flex-direction:column;gap:5px}
.file{display:flex;justify-content:space-between;align-items:center;gap:8px;background:var(--panel2);border:1px solid var(--line);border-radius:7px;padding:6px 8px;font-size:12.5px}
.file .fn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.file button{padding:4px 9px;font-size:12px}
.dim{color:var(--dim);font-size:12.5px}
.drop{border:1.5px dashed var(--line);border-radius:8px;padding:12px;text-align:center;color:var(--dim);font-size:12.5px}
.drop.hot{border-color:var(--acc);color:var(--text)}
.close{position:absolute;top:10px;right:10px;z-index:3;padding:4px 10px}
/* settings */
dialog{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:12px;width:min(520px,95vw);padding:18px}
dialog::backdrop{background:rgba(0,0,0,.6)}
dialog label{display:block;margin:12px 0 4px;font-weight:600;font-size:13px}
dialog input{width:100%;padding:8px 10px;border-radius:7px;border:1px solid var(--line);background:var(--bg);color:var(--text)}
dialog .hint{font-size:12px;color:var(--dim);margin-top:3px}
dialog .hint a{color:var(--acc)}
dialog .set{color:#7ddc8f;font-weight:400;font-size:12px;margin-left:6px}
@media (max-width:860px){.mbox{grid-template-columns:1fr;grid-template-rows:55% 45%}.side{border-left:0;border-top:1px solid var(--line)}}
</style>
<script type="importmap">
{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}
</script>
</head>
<body>
<header>
  <div class="row">
    <h1>Part<span>Search</span></h1>
    <input id="q" placeholder="Search Printables, MakerWorld, Thingiverse, Thangs, GrabCAD…" autofocus>
    <button class="primary" id="go">Search</button>
    <button id="openLocal" title="Preview a local STL / 3MF / OBJ">Open file…</button>
    <button id="settingsBtn" title="API keys">⚙ Settings</button>
    <input type="file" id="localFile" accept=".stl,.3mf,.obj" hidden>
  </div>
  <div class="row chips" id="chips"></div>
  <div class="links" id="links"></div>
</header>
<main>
  <div id="notes"></div>
  <div id="grid"><div class="empty">Type a search and press Enter. Click any result for images and a 3D preview (where available).</div></div>
  <div style="text-align:center"><button id="more">Load more</button></div>
</main>

<div id="modal">
  <div class="mbox">
    <div class="stage">
      <button class="close" id="mclose">✕</button>
      <div class="view" id="view"></div>
      <div class="strip" id="strip"></div>
    </div>
    <div class="side" id="side"></div>
  </div>
</div>

<dialog id="settings">
  <form method="dialog" id="sform">
    <h2 style="margin:0 0 4px;font-size:16px">API keys</h2>
    <div class="dim">Stored locally in partsearch_config.json. Leave a field blank to keep the current value.</div>
    <label>Thingiverse App Token <span class="set" id="s_tv"></span></label>
    <input name="thingiverse_token" type="password" autocomplete="off">
    <div class="hint">Free: <a href="https://www.thingiverse.com/apps/create" target="_blank">thingiverse.com/apps/create</a> → Web App → copy the App Token.</div>
    <label>Cults3D username <span class="set" id="s_cu"></span></label>
    <input name="cults_username" autocomplete="off">
    <label>Cults3D API key <span class="set" id="s_ck"></span></label>
    <input name="cults_api_key" type="password" autocomplete="off">
    <div class="hint"><a href="https://cults3d.com/en/api/keys" target="_blank">cults3d.com/en/api/keys</a></div>
    <label>MyMiniFactory API key <span class="set" id="s_mm"></span></label>
    <input name="mmf_api_key" type="password" autocomplete="off">
    <div class="hint"><a href="https://www.myminifactory.com/settings/developer" target="_blank">myminifactory.com/settings/developer</a></div>
    <div class="row" style="justify-content:flex-end;margin-top:16px">
      <button value="cancel" formnovalidate>Cancel</button>
      <button class="primary" value="save" id="ssave">Save</button>
    </div>
  </form>
</dialog>

<script>
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmtN = n => n == null ? "" : n >= 1e6 ? (n/1e6).toFixed(1)+"M" : n >= 1e3 ? (n/1e3).toFixed(1)+"k" : String(n);
const fmtB = n => !n ? "" : n > 1048576 ? (n/1048576).toFixed(1)+" MB" : Math.round(n/1024)+" KB";
const img = u => u ? "/img?u=" + encodeURIComponent(u) : "";
const MODEL_EXT = /\.(stl|3mf|obj)$/i;

let SITES = [], EXTRA = [], enabled = {};
let state = { q: "", gen: 0, per: {} };   // per[site] = {status, results, page, more, error, web}

try { enabled = JSON.parse(localStorage.getItem("ps_enabled") || "{}"); } catch {}

async function init() {
  const r = await fetch("/api/sites").then(r => r.json());
  SITES = r.sites; EXTRA = r.extra;
  SITES.forEach(s => { if (!(s.key in enabled)) enabled[s.key] = true; });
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
    } else if (!s.configured) st = '<span class="st" title="Needs API key">key</span>';
    return `<span class="chip ${enabled[s.key] ? "" : "off"}" data-k="${s.key}" title="Click to toggle">
      <span class="dot" style="background:${s.color}"></span>${esc(s.name)} ${st}</span>`;
  }).join("");
  document.querySelectorAll(".chip").forEach(c => c.onclick = () => {
    const k = c.dataset.k; enabled[k] = !enabled[k];
    localStorage.setItem("ps_enabled", JSON.stringify(enabled));
    if (enabled[k] && state.q && !state.per[k]) runSite(k, 0, state.gen);
    renderChips(); renderGrid();
  });
}

function renderLinks() {
  const q = encodeURIComponent($("#q").value.trim() || "");
  const all = [...SITES.map(s => ({name: s.name, web: s.web})), ...EXTRA];
  $("#links").innerHTML = "Open on site: " + all.map(l =>
    `<a href="${esc(l.web.replace("{q}", q))}" target="_blank" rel="noopener">${esc(l.name)}</a>`).join("");
}

function search() {
  const q = $("#q").value.trim();
  if (!q) return;
  state = { q, gen: state.gen + 1, per: {} };
  history.replaceState(null, "", "?q=" + encodeURIComponent(q));
  renderLinks();
  $("#grid").innerHTML = "";
  SITES.filter(s => enabled[s.key]).forEach(s => runSite(s.key, 0, state.gen));
  renderChips();
}

async function runSite(key, page, gen) {
  const p = state.per[key] || (state.per[key] = { results: [], page: 0 });
  p.status = "loading"; renderChips();
  try {
    const r = await fetch(`/api/search?site=${key}&q=${encodeURIComponent(state.q)}&page=${page}`).then(r => r.json());
    if (gen !== state.gen) return;
    p.web = r.web; p.error = r.error || null; p.needs_config = !!r.needs_config;
    const seen = new Set(p.results.map(x => x.url));
    p.results.push(...(r.results || []).filter(x => !seen.has(x.url)));
    p.page = page; p.more = !!r.more && !r.error;
  } catch (e) {
    if (gen !== state.gen) return;
    p.error = String(e);
  }
  p.status = "done";
  renderChips(); renderGrid();
}

function merged() {
  // round-robin by rank so every site's best matches surface first
  const lists = SITES.filter(s => enabled[s.key] && state.per[s.key]).map(s => state.per[s.key].results);
  const out = [], max = Math.max(0, ...lists.map(l => l.length));
  for (let i = 0; i < max; i++) for (const l of lists) if (l[i]) out.push(l[i]);
  return out;
}

const siteOf = k => SITES.find(s => s.key === k) || {name: k, color: "#666"};

function renderGrid() {
  const items = merged();
  const notes = SITES.filter(s => enabled[s.key] && state.per[s.key]?.error).map(s => {
    const p = state.per[s.key];
    return `<div class="note ${p.needs_config ? "cfg" : ""}"><b>${esc(s.name)}:</b> ${esc(p.error)}
      ${p.web ? ` — <a href="${esc(p.web)}" target="_blank" rel="noopener">search on ${esc(s.name)}</a>` : ""}</div>`;
  });
  $("#notes").innerHTML = notes.join("");
  const loading = Object.values(state.per).some(p => p.status === "loading");
  if (!items.length) {
    $("#grid").innerHTML = `<div class="empty">${loading ? "Searching…" : state.q ? "No results." : ""}</div>`;
  } else {
    $("#grid").innerHTML = items.map((it, i) => {
      const s = siteOf(it.site);
      const stats = [it.likes != null ? "♥ " + fmtN(it.likes) : "", it.downloads != null ? "⬇ " + fmtN(it.downloads) : ""].filter(Boolean).join("  ");
      return `<div class="card" data-i="${i}">
        <div class="thumb">${it.thumb ? `<img loading="lazy" src="${img(it.thumb)}" alt="">` : ""}
          <span class="badge" style="background:${s.color}">${esc(s.name)}</span></div>
        <div class="meta"><div class="title" title="${esc(it.title)}">${esc(it.title)}</div>
          <div class="sub"><span class="au">${esc(it.author || "")}</span><span>${stats}</span></div></div></div>`;
    }).join("");
    document.querySelectorAll(".card").forEach(c => c.onclick = () => openModal(items[+c.dataset.i]));
  }
  const anyMore = SITES.some(s => enabled[s.key] && state.per[s.key]?.more);
  $("#more").style.display = anyMore && !loading ? "inline-block" : "none";
}

$("#more").onclick = () => SITES.forEach(s => {
  const p = state.per[s.key];
  if (enabled[s.key] && p?.more) runSite(s.key, p.page + 1, state.gen);
});

// ───────── modal ─────────
let cur = null;
function showImage(u) {
  window.Viewer?.dispose();
  $("#view").innerHTML = u ? `<img src="${img(u)}" alt="">` : '<div class="dim">No image</div>';
  document.querySelectorAll("#strip img").forEach(e => e.classList.toggle("sel", e.dataset.u === u));
}

async function openModal(it) {
  cur = it;
  const s = siteOf(it.site);
  $("#modal").classList.add("open");
  $("#strip").innerHTML = "";
  showImage(it.thumb);
  $("#side").innerHTML = `
    <h2>${esc(it.title)}</h2>
    <div class="sub"><span><span class="badge" style="position:static;background:${s.color}">${esc(s.name)}</span>
      ${it.author ? " by " + esc(it.author) : ""}</span></div>
    <div class="dim">${it.likes != null ? "♥ " + fmtN(it.likes) + " &nbsp; " : ""}${it.downloads != null ? "⬇ " + fmtN(it.downloads) : ""}</div>
    <a href="${esc(it.url)}" target="_blank" rel="noopener"><button class="primary" style="width:100%">Open on ${esc(s.name)} ↗</button></a>
    <div><b>3D files</b><div class="files" id="files"><div class="dim">${it.has_detail ? '<span class="spin"></span> loading…' : "Not available from this site without signing in — download from the site, then drop the file below."}</div></div></div>
    <div class="drop" id="drop">Drop an STL / 3MF / OBJ here to preview it</div>`;
  wireDrop($("#drop"));
  const thumbs = [it.thumb].filter(Boolean);
  renderStrip(thumbs);
  if (!it.has_detail) return;
  try {
    const d = await fetch(`/api/detail?site=${it.site}&id=${encodeURIComponent(it.id)}`).then(r => r.json());
    if (cur !== it) return;
    if (d.images?.length) renderStrip(d.images);
    const files = (d.files || []).filter(f => MODEL_EXT.test(f.name));
    $("#files").innerHTML = d.error ? `<div class="dim">Couldn't load files: ${esc(d.error)}</div>`
      : files.length ? files.map((f, i) => `<div class="file"><span class="fn" title="${esc(f.name)}">${esc(f.name)}</span>
          <span class="dim">${fmtB(f.size)}</span><button data-i="${i}">View 3D</button></div>`).join("")
      : '<div class="dim">No STL/3MF/OBJ files listed.</div>';
    document.querySelectorAll("#files button").forEach(b => b.onclick = () => loadRemote(it, files[+b.dataset.i], b));
  } catch (e) {
    $("#files").innerHTML = `<div class="dim">${esc(e)}</div>`;
  }
}

function renderStrip(urls) {
  $("#strip").innerHTML = urls.map(u => `<img src="${img(u)}" data-u="${esc(u)}" loading="lazy">`).join("");
  document.querySelectorAll("#strip img").forEach(e => e.onclick = () => showImage(e.dataset.u));
  document.querySelectorAll("#strip img")[0]?.classList.add("sel");
}

async function loadRemote(it, f, btn) {
  const old = btn.textContent; btn.innerHTML = '<span class="spin"></span>'; btn.disabled = true;
  try {
    const r = await fetch(`/api/file?site=${it.site}&model=${encodeURIComponent(it.id)}&file=${encodeURIComponent(f.id)}`);
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
    showModel(await r.arrayBuffer(), f.name);
  } catch (e) {
    alertBox("Couldn't fetch the file: " + e.message + ". Download it from the site and drop it in the box instead.");
  } finally { btn.textContent = old; btn.disabled = false; }
}

function showModel(buf, name) {
  if (!window.Viewer) { alertBox("3D viewer failed to load (needs internet for three.js)."); return; }
  document.querySelectorAll("#strip img").forEach(e => e.classList.remove("sel"));
  window.Viewer.show($("#view"), buf, name);
}

function alertBox(msg) {
  const d = document.createElement("div"); d.className = "note"; d.textContent = msg;
  $("#side").prepend(d); setTimeout(() => d.remove(), 8000);
}

function wireDrop(el) {
  ["dragenter","dragover"].forEach(ev => el.addEventListener(ev, e => { e.preventDefault(); el.classList.add("hot"); }));
  ["dragleave","drop"].forEach(ev => el.addEventListener(ev, e => { e.preventDefault(); el.classList.remove("hot"); }));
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
  const c = await fetch("/api/config").then(r => r.json());
  const f = $("#sform"); f.reset();
  f.cults_username.value = c.cults_username_value || "";
  $("#s_tv").textContent = c.thingiverse_token ? "✓ set" : "";
  $("#s_cu").textContent = c.cults_username ? "✓ set" : "";
  $("#s_ck").textContent = c.cults_api_key ? "✓ set" : "";
  $("#s_mm").textContent = c.mmf_api_key ? "✓ set" : "";
  $("#settings").showModal();
};
$("#settings").addEventListener("close", async () => {
  if ($("#settings").returnValue !== "save") return;
  const fd = Object.fromEntries(new FormData($("#sform")));
  await fetch("/api/config", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(fd)});
  const r = await fetch("/api/sites").then(r => r.json()); SITES = r.sites;
  renderChips();
  if (state.q) search();
});

$("#go").onclick = search;
$("#q").addEventListener("keydown", e => { if (e.key === "Enter") search(); });
$("#q").addEventListener("input", renderLinks);
init();
</script>

<script type="module">
import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { STLLoader } from "three/addons/loaders/STLLoader.js";
import { ThreeMFLoader } from "three/addons/loaders/3MFLoader.js";
import { OBJLoader } from "three/addons/loaders/OBJLoader.js";

let ctx = null;

function dispose() {
  if (!ctx) return;
  cancelAnimationFrame(ctx.raf);
  ctx.ro.disconnect();
  ctx.controls.dispose();
  ctx.scene.traverse(o => { o.geometry?.dispose(); [].concat(o.material || []).forEach(m => m.dispose()); });
  ctx.renderer.dispose();
  ctx.renderer.domElement.remove();
  ctx.hud.remove();
  ctx = null;
}

function parse(buf, name) {
  const ext = name.split(".").pop().toLowerCase();
  const mat = new THREE.MeshStandardMaterial({ color: 0xb8c4d6, metalness: 0.1, roughness: 0.55, flatShading: false });
  if (ext === "stl") {
    const g = new STLLoader().parse(buf);
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, g.hasColors ? new THREE.MeshStandardMaterial({ vertexColors: true }) : mat);
    const grp = new THREE.Group(); grp.add(m); grp.rotation.x = -Math.PI / 2; return grp;   // Z-up → Y-up
  }
  if (ext === "3mf") {
    const grp = new ThreeMFLoader().parse(buf);
    grp.traverse(o => { if (o.isMesh && !o.material?.color) o.material = mat; });
    grp.rotation.x = -Math.PI / 2; return grp;
  }
  if (ext === "obj") {
    const grp = new OBJLoader().parse(new TextDecoder().decode(buf));
    grp.traverse(o => { if (o.isMesh) o.material = mat; });
    return grp;
  }
  throw new Error("Unsupported file type: " + ext);
}

function show(container, buf, name) {
  dispose();
  container.innerHTML = "";
  let obj;
  try { obj = parse(buf, name); }
  catch (e) { container.innerHTML = `<div class="dim">Couldn't parse ${name}: ${e.message}</div>`; return; }

  const renderer = new THREE.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  renderer.setClearColor(0x0b0d10);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x334455, 1.1));
  const d1 = new THREE.DirectionalLight(0xffffff, 1.4); d1.position.set(1, 2, 1.5); scene.add(d1);
  const d2 = new THREE.DirectionalLight(0xffffff, 0.5); d2.position.set(-1.5, 0.5, -1); scene.add(d2);

  scene.add(obj);
  obj.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(obj);
  const size = box.getSize(new THREE.Vector3()), center = box.getCenter(new THREE.Vector3());
  obj.position.sub(new THREE.Vector3(center.x, box.min.y, center.z));   // sit on the bed, centered
  const r = Math.max(size.x, size.y, size.z) || 1;

  const grid = new THREE.GridHelper(r * 3, 30, 0x3a4150, 0x22272f); scene.add(grid);

  const camera = new THREE.PerspectiveCamera(40, 1, r / 1000, r * 100);
  camera.position.set(r * 1.3, r * 1.0, r * 1.6);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.set(0, size.y / 2, 0); controls.enableDamping = true; controls.update();

  const hud = document.createElement("div"); hud.className = "hud";
  // Model units are assumed to be mm (true for virtually all STL/3MF from these sites). Y-up here = Z in slicer.
  hud.textContent = `${name} · ${size.x.toFixed(1)} × ${size.z.toFixed(1)} × ${size.y.toFixed(1)} mm (X×Y×Z)`;
  container.appendChild(hud);

  const fit = () => {
    const w = container.clientWidth, h = container.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h, false); camera.aspect = w / h; camera.updateProjectionMatrix();
  };
  const ro = new ResizeObserver(fit); ro.observe(container); fit();

  ctx = { renderer, scene, controls, ro, hud, raf: 0 };
  const loop = () => { ctx.raf = requestAnimationFrame(loop); controls.update(); renderer.render(scene, camera); };
  loop();
}

window.Viewer = { show, dispose };
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
