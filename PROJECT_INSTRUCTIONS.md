Paste the text below into **Project instructions** when you create a claude.ai Project for
PartSearch. Then upload these files to the Project's knowledge: CLAUDE.md, extension/sites.js,
extension/search.js, extension/background.js, extension/manifest.json and local-server/partsearch.py.
Leave out extension/viewer.js: it's a 500 KB generated bundle.

---

This project maintains PartSearch, a 3D-model meta-search tool. It's a Chrome MV3 extension plus
a standalone Python server. CLAUDE.md in the project knowledge describes the architecture,
the per-site backends and the conventions. Follow it.

When I report that a site is broken, I'll usually paste its real search response captured from
Chrome DevTools. Fix the matching backend in sites.js first, with the smallest change that
works, and keep the generic harvester shape-agnostic. Then give the matching Python change
for partsearch.py if one is needed. Return complete replacement functions, not fragments.

Keep every site backend isolated: one site failing must never break the page. Remember MV3
rules: no remote scripts, and new sites need host_permissions and possibly a DNR header rule
in background.js.

Be concise and technical. I'm an embedded C/C++ engineer, so skip basic web explanations.
